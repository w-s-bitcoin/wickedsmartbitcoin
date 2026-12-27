import "./explorer_model.js?v=links";
import "./v3_transport.js?v=unified2";
const model = self.QuantumExplorer;
const wire = self.QuantumV3Transport;
let lastId = 0, generation = null, bookPromise = null;
const notCurrent = () => new DOMException("Replaced by a newer query", "AbortError");
function ensure(id) {
  if (lastId !== id) throw notCurrent();
}
let bookController = null;
function cancelBook() {
  if (!bookController) return;
  bookController.abort();
  bookPromise = bookController = null;
}
function getBook() {
  if (bookPromise) return bookPromise;
  const controller = new AbortController();
  bookController = controller;
  const read = (url,options) => fetch(url, {...options,signal:AbortSignal.any([controller.signal,options.signal])});
  bookPromise = Promise.all(["summary","detail"].map(t => wire.fetchDestinations(t,read)))
    .then(([a,b]) => model.directory(a,b))
    .catch(e => { if (controller === bookController) bookPromise = null; throw e; })
    .finally(() => { if (controller === bookController) bookController = null; });
  return bookPromise;
}
// An unpackaged source tree has the same features without generated files.
// Compile its verified snapshot in the worker. Published builds never fall
// back to a large download when a part is missing or fails verification.
async function fromSource(key,signal) {
  async function csv(name,spec) {
    const response=await wire.fetchArtifact(key.height+"/"+name+".csv",spec,
      path=>fetch(path,{signal,cache:"no-store"}));
    return model.parseCsv(await response.text());
  }
  const [raw,meta,book,labels]=await Promise.all([
    csv("dashboard_pubkeys_ge_1btc",key.source.spec),
    csv("dashboard_snapshot_meta",key.source.meta),getBook(),wire.fetchEntityLabels()
  ]);
  if (raw.length!==key.count || meta[0].grouping_version!==labels.version) throw new Error("Incomplete snapshot");
  const {records,grid,entities}=model.compile(raw,Number(meta[0].snapshot_time),book,labels);
  return {records,grid,entities,count:raw.length,rows:records.map(r=>r.row)};
}
async function readIndex(key, signal) {
  const {height,sha,block,count} = key;
  if (!/^\d+$/.test(height) || !/^[a-f0-9]{64}$/.test(sha)) throw new Error("Invalid snapshot");
  if (key.source) return fromSource(key,signal);
  const r = await fetch("explore/v2-"+height+"-"+sha+".json",{signal:AbortSignal.any([signal,AbortSignal.timeout(30000)]),cache:"no-store"});
  if (!r.ok) throw new Error("Missing snapshot index");
  const m = await r.json();
  if (m.version !== 2 || !Array.isArray(m.search) || String(m.height) !== String(height) || m.sha !== sha || m.block !== block
      || count !== m.count || m.catalogs !== wire.catalogVersion
      || m.pages.length !== Math.ceil(count/model.PAGE) || m.routes.length !== model.BUCKETS)
    throw new Error("Snapshot index does not match publication");
  return m;
}
function dataset(key) {
  if (generation?.key.sha === key.sha && generation.key.block === key.block
      && generation.key.height === key.height && generation.key.count === key.count) return generation;
  generation?.controller.abort();
  const controller = new AbortController();
  const data = {key,controller,objects:new Map()};
  data.index = readIndex(key,controller.signal).catch(e=>{
    if (generation === data) generation=null;
    throw e;
  });
  generation=data;
  return data;
}
function part(data, spec, binary = false) {
  const hash = (binary ? "bytes:" : "json:") + spec[0];
  const old=data.objects.get(hash);
  if (old) return old;
  const load=wire.loadPacked(spec,AbortSignal.any([data.controller.signal,AbortSignal.timeout(90000)]), binary).catch(e=>{data.objects.delete(hash);throw e;});
  if (data.objects.size>=32) data.objects.delete(data.objects.keys().next().value);
  data.objects.set(hash,load);
  return load;
}
function reclassify(row, f) {
  return model.activity(row[1], f.inactiveThresholdYears);
}
function matches(row, f, entities) {
  if (row[0]<f.balanceThresholdBtc || !(row[2]&model.selected(f.scriptTypes))) return false;
  if (!f.spendActivities.includes("all") && !f.spendActivities.includes(reclassify(row,f))) return false;
  return !entities || entities[row[3]];
}
function entityMask(m, f) {
  if (f.identityGroups.includes("All") && f.identityTags.includes("All")) return null;
  const groups = new Set(f.identityGroups), tags = new Set(f.identityTags);
  return m.entities.map(label=>{
    const name=model.names(label);
    const categories=f.categories[name] || [];
    return (tags.has("All") || tags.has(name || "__unidentified__")) &&
      (groups.has("All") || (categories.length ? categories.some(k=>groups.has(k)) : groups.has("__unidentified_group__")));
  });
}
function checkPage(page, m, p) {
  if (page.length!==Math.min(model.PAGE,m.count-p*model.PAGE)) throw new Error("Incomplete row page");
  return page;
}
async function page(data,m,p) {
  if (m.records) return m.records.slice(p*model.PAGE,(p+1)*model.PAGE).map(r=>[r.row,r.info]);
  return checkPage(await part(data,m.pages[p]),m,p);
}
async function addressSearch(data,m,query,f,entities,id) {
  const hash = model.routes(query).values().next().value;
  const hints = await part(data,m.routes[hash % model.BUCKETS]);
  const start = Math.floor(hash / model.BUCKETS) * m.pages.length;
  const results = [];
  let code = 0;
  for (const delta of hints) {
    code += delta;
    if (code < start) continue;
    if (code >= start + m.pages.length) break;
    ensure(id);
    for (const [row,info] of await page(data,m,code-start)) {
      if (!info[0].some(value=>value.replace(/^sha256:/,"").toLowerCase().includes(query))) continue;
      if (matches(row,f,entities)) results.push(model.display(row,info,m.entities,f));
    }
  }
  results.sort((a,b)=>b.filteredExposedSupplySats-a.filteredExposedSupplySats);
  return results;
}
// A small entity can be answered from a few ranked pages alone, including
// its exact KPI totals. For larger selections the numeric table is cheaper.
async function smallSelection(data,m,f,allowed,id,offset,limit,inactiveToActive) {
  if (!m.labelPages || !allowed || f.topExposureAddressQuery) return null;
  const pages = new Set();
  for (const [index,include] of allowed.entries()) {
    if (!include) continue;
    if (!m.labelPages[index]) return null;
    for (const p of m.labelPages[index]) pages.add(p);
    if (pages.size > 10) return null;
  }
  const acc = model.accumulator(f);
  const results = [];
  const chunks = await Promise.all([...pages].sort((a,b)=>a-b).map(p=>page(data,m,p)));
  ensure(id);
  for (const items of chunks) for (const [row,info] of items) {
    if (!allowed[row[3]]) continue;
    if (acc.add(row)) results.push(model.display(row,info,m.entities,f));
  }
  results.sort((a,b)=>b.filteredExposedSupplySats-a.filteredExposedSupplySats);
  return {id,offset,summary:{...acc.finish(),inactiveToActive},total:results.length,
    rows:results.slice(offset,offset+limit)};
}
// Only an unpackaged source tree uses the local scan. The staged site
// always uses verified fragments, even for labels and legacy search URLs.
async function sourceMatches(data, m, q, id) {
  if (!data.terms) {
    const book = await getBook();
    ensure(id);
    data.terms = m.records.map(({row, info}) =>
      model.searchFields(row, info, m.entities, book.tokens));
  }
  const found = [];
  data.terms.forEach((fields, rank) => {
    if (fields.some(field => field.includes(q))) found.push(rank);
  });
  return found;
}

async function indexedMatches(data, m, q, id) {
  const directory = await part(data, m.search);
  ensure(id);
  return model.searchRanks(q, m.count, directory, spec => part(data, spec, true), () => ensure(id));
}

async function displayRanks(data, m, f, id, visible, raw = false) {
  const visibleRows=new Array(visible.length);
  const pending=new Map();
  for (const [j,i] of visible.entries()) {
    const p=Math.floor(i/model.PAGE);
    if (!pending.has(p)) pending.set(p,[]);
    pending.get(p).push([j,i%model.PAGE]);
  }
  const queue=[...pending];
  await Promise.all(Array.from({length:Math.min(5,queue.length)},async()=>{
    while (queue.length) {
      ensure(id);
      const [p,slots]=queue.shift();
      const items=await page(data,m,p);
      for (const [j,k] of slots) visibleRows[j] = raw ? items[k] : model.display(...items[k],m.entities,f);
    }
  }));
  ensure(id);
  return visibleRows;
}

async function query({id,key,filters:f,offset,limit,needList,needSummary}) {
  lastId=id;
  const data=dataset(key);
  const m=await data.index;
  ensure(id);
  const q=f.topExposureAddressQuery.trim().toLowerCase();
  const allowed=entityMask(m,f);
  const mask=model.selected(f.scriptTypes);
  const result={id,offset};
  let inactiveToActive = 0;
  if (needSummary && (!allowed || f.inactiveThresholdYears > 1)) {
    const cells=m.records ? m.grid : await part(data,m.grid);
    ensure(id);
    const acc=model.accumulator(f);
    for (const cell of cells) {
      if (cell[1] >= 1 && cell[1] < f.inactiveThresholdYears) inactiveToActive += model.components(cell,model.ALL).sats;
      if (!allowed) acc.add(cell,true);
    }
    if (!allowed) {
      result.summary={...acc.finish(),inactiveToActive};
      if (needList) postMessage({...result,partial:true});
    }
  }
  if (!needList) return result;
  const small = await smallSelection(data,m,f,allowed,id,offset,limit,inactiveToActive);
  if (small) return small;
  const unfiltered = !allowed && mask === model.ALL && f.balanceThresholdBtc <= 1 &&
    f.spendActivities.includes("all");
  if (unfiltered && !q) {
    const visible = Array.from({length: Math.min(limit, Math.max(0, m.count - offset))}, (_, i) => offset + i);
    return {...result, rows: await displayRanks(data,m,f,id,visible), total:m.count};
  }
  // The long-address route is smaller for full pastes. All other terms
  // use exact positional matching, including overlapping groups and labels.
  const addressOnly = !m.records && q.length >= model.WINDOW && !(q.length <= 38 && /^(?:[a-z]*-)?[a-f0-9]+$/.test(q))
    && !m.entities.some(name => name.toLowerCase().includes(q));
  const fast = addressOnly ? await addressSearch(data,m,q,f,allowed,id) : null;
  if (fast && !allowed) return {...result,rows:fast.slice(offset,offset+limit),total:fast.length};
  ensure(id);
  let ranks = null;
  if (q && !fast) {
    ranks = m.records ? await sourceMatches(data,m,q,id) : await indexedMatches(data,m,q,id);
    ensure(id);
    if (unfiltered) {
      const rows = await displayRanks(data,m,f,id,ranks.slice(offset, offset+limit));
      return {...result, rows, total:ranks.length};
    }
    // A narrow address search under a custom balance, script or spend
    // filter can use the matching pages without the whole numeric table.
    if (!allowed && ranks.length <= 10) {
      const items = await displayRanks(data, m, f, id, ranks, true);
      const hits = items.filter(([row]) => matches(row, f, null))
        .map(([row, info]) => model.display(row, info, m.entities, f))
        .sort((a, b) => b.filteredExposedSupplySats - a.filteredExposedSupplySats);
      return {...result, rows: hits.slice(offset, offset + limit), total: hits.length};
    }
  }
  const rows=m.records ? m.rows : await part(data,m.rows);
  if (rows.length!==m.count) throw new Error("Incomplete numeric table");
  ensure(id);
  const matching = ranks && new Set(ranks);
  const acc=allowed ? model.accumulator(f) : null;
  const found=[];
  const selectedSpend=new Set(f.spendActivities);
  const allSpend=selectedSpend.has("all");
  for (let i=0;i<rows.length;i++) {
    if ((i & 32767)===32767) {
      await new Promise(resolve=>setTimeout(resolve,0));
      ensure(id);
    }
    const row=rows[i];
    if (allowed && !allowed[row[3]]) continue;
    if (acc) acc.add(row);
    if (fast || (matching && !matching.has(i)) || row[0]<f.balanceThresholdBtc || !(mask&row[2])) continue;
    if (!allSpend && !selectedSpend.has(reclassify(row,f))) continue;
    found.push(i);
  }
  if (acc) result.summary={...acc.finish(),inactiveToActive};
  if (fast) return {...result,rows:fast.slice(offset,offset+limit),total:fast.length};
  if (mask!==model.ALL) {
    const amounts=new Float64Array(rows.length);
    for (const i of found) amounts[i]=model.components(rows[i],mask).sats;
    found.sort((a,b)=>amounts[b]-amounts[a] || a-b);
  }
  const visibleRows = await displayRanks(data,m,f,id,found.slice(offset,offset+limit));
  return {...result,rows:visibleRows,total:found.length};
}
self.onmessage=({data})=>{
  if (data.cancel) {
    if (!generation?.key.source || data.release) cancelBook();
    lastId=data.id;
    if (data.release) { generation?.controller.abort(); generation=null; }
    return;
  }
  query(data).then(value=>{
    if (value.id===lastId) postMessage(value);
  }).catch(error=>{
    if (data.id===lastId) postMessage({id:data.id,error:error.message});
  });
};

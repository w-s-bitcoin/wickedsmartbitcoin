// Offline Pages packaging. Only verified public inputs, no publisher state or RPC.
import fs from "node:fs";
import path from "node:path";
import {pathToFileURL} from "node:url";
import {createHash, webcrypto} from "node:crypto";
import {gzipSync} from "node:zlib";
import assert from "node:assert/strict";
if (!globalThis.crypto) globalThis.crypto = webcrypto;
const root = path.resolve(process.argv[2]);
const read = name => fs.readFileSync(path.join(root,name));
const load = async name => new Response(read(name));
await import(pathToFileURL(path.join(root,"v3_transport.js")));
await import(pathToFileURL(path.join(root,"explorer_model.js")));
const model = globalThis.QuantumExplorer, wire = globalThis.QuantumV3Transport;
const manifest = JSON.parse(read("webapp_data/published_generation.json"));
const height = manifest.snapshot_blockheight;
async function readCsv(file) {
  const name = height + "/" + file + ".csv";
  const response = await wire.fetchArtifact(name,manifest.artifacts[name],load);
  const rows = model.parseCsv(await response.text());
  assert.equal(rows.length,manifest.artifacts[name].rows);
  return rows;
}
const [raw,meta,aggregates,labels,summary,detail] = await Promise.all([
  readCsv("dashboard_pubkeys_ge_1btc"),readCsv("dashboard_snapshot_meta"),readCsv("dashboard_pubkeys_aggregates"),
  wire.fetchEntityLabels(load),wire.fetchDestinations("summary",load),wire.fetchDestinations("detail",load)
]);
assert.equal(meta[0].grouping_version,labels.version);
const book = model.directory(summary, detail);
const {records,grid,entities} = model.compile(raw,Number(meta[0].snapshot_time),book,labels);
for (const r of aggregates) {
  if (!r.balance_filter.startsWith("ge")) continue;
  const filters = {balanceThresholdBtc:Number(r.balance_filter.slice(2)), inactiveThresholdYears:1,
    scriptTypes:[r.script_type_filter],spendActivities:[r.spend_activity_filter]};
  const acc = model.accumulator(filters);
  for (const cell of grid) acc.add(cell,true);
  const {kpi} = acc.finish();
  for (const key of ["exposed_utxo_count","exposed_supply_sats","exposed_pubkey_count"]) {
    assert.equal(kpi[key],Number(r[key]),key);
  }
  assert.equal(Math.round(kpi.estimated_migration_blocks * 4000000),Number(r.migration_weight_wu),"migration weight");
}
const output = path.join(root,"explore");
fs.mkdirSync(output,{recursive:true});
let total = 0;
function pack(value) {
  return packBytes(Buffer.from(JSON.stringify(value)));
}
function packBytes(json) {
  const buf = gzipSync(json,{level:5,mtime:0});
  const sha = createHash("sha256").update(buf).digest("hex");
  fs.writeFileSync(path.join(output,sha+".bin"),buf);
  total += buf.length;
  return [sha,buf.length,json.length];
}
// A small label catalog covers every top-100 view. The full membership
// map stays in the raw export and is already represented in the row pages.
const ids = new Set(Object.keys(summary.entries).map(token => "group-"+token));
for (const [name,spec] of Object.entries(manifest.artifacts)) {
  if (!name.endsWith("/dashboard_pubkeys_ge_1btc_top100.csv")) continue;
  const csv = await wire.fetchArtifact(name,spec,load);
  for (const row of model.parseCsv(await csv.text())) ids.add(row.display_group_ids);
}
const preview = pack({version: labels.version, catalogs: wire.catalogVersion, groups: labels.groups,
  categories:labels.categories, members:[...labels.byGroup].filter(([id])=>ids.has(id))});
const html = read("dashboard.html").toString();
fs.writeFileSync(path.join(root,"dashboard.html"), html.replace("<head>", "<head>\n  <meta name='exposure-labels' content='"+JSON.stringify(preview)+"'>"));
// Pack exact membership for common terms and delta-coded pair positions.
// The tables are never part of the initial page or the per-block Git data.
function buildSearchIndex(records, tokens) {
  const fields = records.map(({row, info}) => model.searchFields(row, info, entities, tokens));
  let stride = 1;
  for (const parts of fields) stride = Math.max(stride, parts.reduce((n, s) => n + s.length + 1, 0));
  assert.ok(stride * records.length < 2 ** 32);
  const bitmaps = new Map(), pairs = new Map();
  // These address formats and legacy ID prefix occur so often that a
  // bitmap is cheaper than reading their pair positions. Include matches
  // anywhere in a field, even if the text is not a prefix there.
  const common = ["bc", "bc1", "bc1q", "bc1p", "group-"];
  for (const term of common) bitmaps.set(term, Buffer.alloc(Math.ceil(fields.length / 8)));
  for (let rank = 0; rank < fields.length; rank++) {
    for (const term of common) {
      if (fields[rank].some(s => s.includes(term))) bitmaps.get(term)[rank >> 3] |= 1 << (rank & 7);
    }
    let base = rank * stride;
    for (const text of fields[rank]) {
      for (let i = 0; i < text.length; i++) {
        const ch = text[i];
        if (!bitmaps.has(ch)) bitmaps.set(ch, Buffer.alloc(Math.ceil(fields.length / 8)));
        bitmaps.get(ch)[rank >> 3] |= 1 << (rank & 7);
        if (i === 0) continue;
        const pair = text.slice(i - 1, i + 1);
        if (!pairs.has(pair)) pairs.set(pair, {last: 0, bytes: Buffer.alloc(256), length: 0});
        const list = pairs.get(pair);
        const position = base + i - 1;
        let delta = position - list.last;
        list.last = position;
        // Reserve five bytes for the longest possible 32-bit delta.
        if (list.length + 5 > list.bytes.length) {
          const expanded = Buffer.alloc(list.bytes.length * 2);
          list.bytes.copy(expanded);
          list.bytes = expanded;
        }
        while (delta >= 128) {
          list.bytes[list.length++] = (delta & 127) | 128;
          delta >>>= 7;
        }
        list.bytes[list.length++] = delta;
      }
      base += text.length + 1;
    }
  }
  const tables = {stride, bitmaps: {}, pairs: {}};
  for (const [key, bits] of bitmaps) tables.bitmaps[key] = packBytes(bits);
  for (const [key, list] of pairs) tables.pairs[key] = packBytes(list.bytes.subarray(0, list.length));
  return pack(tables);
}
const search = buildSearchIndex(records, book.tokens);
const labelSets = entities.map(()=>new Set());
const pages = [], buckets = Array.from({length:model.BUCKETS},()=>[]);
for(let i=0;i<records.length;i+=model.PAGE) {
  const page=records.slice(i,i+model.PAGE);
  for (const {row} of page) labelSets[row[3]].add(pages.length);
  for (const {info} of page) for (const id of info[0]) {
    for (const hash of model.routes(id.replace(/^sha256:/,""))) {
      const code = Math.floor(hash / model.BUCKETS) * Math.ceil(records.length / model.PAGE) + pages.length;
      buckets[hash % model.BUCKETS].push(code);
    }
  }
  pages.push(pack(page.map(({row,info})=>[row,info])));
}
const sha = manifest.artifacts[height+"/dashboard_pubkeys_ge_1btc.csv"].sha256;
const index={version:2, search, height, sha, block:manifest.metadata.block_hash, count:records.length,
  catalogs:wire.catalogVersion, grid:pack(grid), entities, pages,
  labelPages:labelSets.map(pages=>pages.size<=10 ? [...pages] : null),
  routes:buckets.map(bucket => {
    const keys=[...new Set(bucket)].sort((a,b)=>a-b);
    return pack(keys.map((key,i)=>i ? key-keys[i-1] : key));
  }),
  rows:pack(records.map(({row})=>row))};
const file=path.join(output,"v2-"+height+"-"+sha+".json");
fs.writeFileSync(file,JSON.stringify(index));
console.log("Built Quantum explorer",height,records.length,"rows",grid.length,"cells",index.grid[1],"grid bytes",index.rows[1],"numeric bytes",total,"object bytes");

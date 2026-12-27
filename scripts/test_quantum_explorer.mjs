// Offline parity check against the actual Pages artifact. No RPC or live site.
import fs from "node:fs";
import path from "node:path";
import assert from "node:assert/strict";
import {pathToFileURL} from "node:url";
import {webcrypto} from "node:crypto";
if (!globalThis.crypto) globalThis.crypto = webcrypto;
const root = path.resolve(process.argv[2] || "dist/webapps/quantum_exposure_v3");
const read = file => fs.readFileSync(path.join(root,file));
globalThis.fetch = async file => new Response(read(file));
await import(pathToFileURL(path.join(root,"v3_transport.js")));
await import(pathToFileURL(path.join(root,"explorer_model.js")));
const wire = globalThis.QuantumV3Transport;
const model = globalThis.QuantumExplorer;
const manifest = JSON.parse(read("webapp_data/published_generation.json"));
const height = manifest.snapshot_blockheight;
const detail = height+"/dashboard_pubkeys_ge_1btc.csv";
const spec = manifest.artifacts[detail];
const index = JSON.parse(read("explore/v2-"+height+"-"+spec.sha256+".json"));
assert.equal(index.version,2);
assert.equal(index.block,manifest.metadata.block_hash);
assert.equal(index.catalogs,wire.catalogVersion);
assert.equal(index.count,spec.rows);
async function csv(name) {
  const response = await wire.fetchArtifact(name,manifest.artifacts[name],fetch);
  const rows = model.parseCsv(await response.text());
  assert.equal(rows.length,manifest.artifacts[name].rows);
  return rows;
}
const [raw,meta,labels,small,large,rows,grid] = await Promise.all([
  csv(detail), csv(height+"/dashboard_snapshot_meta.csv"), wire.fetchEntityLabels(),
  wire.fetchDestinations("summary"),wire.fetchDestinations("detail"),
  wire.loadPacked(index.rows),wire.loadPacked(index.grid)
]);
const book = model.directory(small,large);
const labelSpec = JSON.parse(read("dashboard.html").toString().match(/name='exposure-labels' content='([^']+)'/)[1]);
const preview = await wire.loadPacked(labelSpec);
const previewLabels = new Map(preview.members);
assert.equal(preview.catalogs,index.catalogs);
assert.deepEqual(preview.groups,labels.groups);
let snapshots = 0;
for (const name of Object.keys(manifest.artifacts)) {
  if (!name.endsWith("_top100.csv")) continue;
  snapshots++;
  const compact = await csv(name);
  for (const record of compact) {
    assert.equal(previewLabels.get(record.display_group_ids),labels.byGroup.get(record.display_group_ids));
  }
}
const routes = [];
for (const shard of index.routes) {
  let code = 0;
  const keys = new Set();
  for (const delta of await wire.loadPacked(shard)) keys.add(code += delta);
  routes.push(keys);
}
// Verify every occurrence, not just the rows visible in a browser sample.
// Use a cursor through each pair's ordered positions and clear bitmap bits
// as they are matched. A leftover bit or position is a false positive.
const search = await wire.loadPacked(index.search);
const bytes = new Map();
const readPart = async spec => bytes.get(spec[0]);
const bitmaps = new Map(), occurrences = new Map(), fields = [];
for (const [term, spec] of Object.entries(search.bitmaps)) {
  const bits = await wire.loadPacked(spec, undefined, true);
  bytes.set(spec[0], bits);
  if (term.length === 1) bitmaps.set(term, bits.slice());
}
for (const [pair, spec] of Object.entries(search.pairs)) {
  const buffer = await wire.loadPacked(spec, undefined, true);
  bytes.set(spec[0], buffer);
  const positions = model.decodePositions(buffer, index.count * search.stride);
  occurrences.set(pair, {positions, cursor: 0});
}
const byId = new Map(raw.map(r=>[r.display_group_ids,r]));
assert.equal(byId.size,index.count);
assert.equal(rows.length,index.count);
const timestamp = Number(meta[0].snapshot_time);
const cuts = Array.from({length:10}, (_,i)=>{
  const t = new Date(timestamp*1000);
  const m = t.getUTCMonth();
  t.setUTCFullYear(t.getUTCFullYear()-1-i);
  if (m!==t.getUTCMonth()) t.setUTCDate(0);
  return t.getTime()/1000;
});
let offset = 0, previous = Infinity, addresses = 0;
for (const [page,spec] of index.pages.entries()) {
  const items = await wire.loadPacked(spec);
  assert.equal(items.length, Math.min(model.PAGE,index.count-offset));
  for (const [row,info] of items) {
    assert.deepEqual(row,rows[offset++]);
    const token = row[4] === -1 ? info[5] : book.tokens[row[4]];
    assert.match(token, /^[a-f0-9]{32}$/);
    assert.equal(info.length,row[4] === -1 ? 6 : 5);
    if (row[4] === -1) assert.ok(!book.entries[token]);
    const key = "group-"+token;
    const original = byId.get(key);
    assert.ok(original && byId.delete(key), "unexpected or duplicate record");
    const sats = Number(original.exposed_supply_sats);
    assert.ok(previous>=sats, "exposure order changed");
    previous = sats;
    assert.equal(index.entities[row[3]],labels.byGroup.get(key) || "");
    if (index.labelPages[row[3]]) assert.ok(index.labelPages[row[3]].includes(page));
    assert.equal(row[0],model.thresholds.findLast(t=>t*1e8<=Number(original.current_supply_sats)));
    assert.equal(row[1],original.spend_activity==="never_spent" ? -1 :
      cuts.filter(t=>Number(original.last_spend_unix_time)<=t).length);
    const supply = JSON.parse(original.exposed_supply_sats_by_script_type);
    const utxos = JSON.parse(original.exposed_utxo_count_by_script_type);
    const families = model.families.filter(k=>Number(supply[k])>0);
    assert.equal(row[2],model.selected(families));
    for (const k of families) {
      const part = model.components(row,model.selected([k]));
      assert.equal(part.sats,supply[k]);
      assert.equal(part.count,utxos[k]);
    }
    assert.deepEqual(info.slice(1,5), [Number(original.first_exposed_blockheight || -1),
      Number(original.first_exposed_unix_time),Number(original.last_spend_blockheight),Number(original.last_spend_unix_time)]);
    const additions = JSON.parse(original.explorer_destinations || "{}");
    for (const [type,value] of Object.entries(additions)) {
      assert.ok(families.includes(type));
      if (book.entries[token]?.[type]) assert.equal(book.entries[token][type],value);
    }
    const expected = families.map(k=>book.entries[token]?.[k] || additions[k]).sort();
    assert.ok(expected.length && expected.every(Boolean));
    assert.deepEqual(model.searchFields(row,info,index.entities,book.tokens)[0],key);
    assert.deepEqual([...info[0]].sort(),expected);
    const rank = offset - 1;
    const terms = [original.display_group_ids, ...info[0].map(t=>t.replace(/^sha256:/, "")),
      labels.byGroup.get(key) || ""].map(t=>t.toLowerCase());
    fields.push(terms);
    let base = rank * search.stride;
    const seen = new Set();
    for (const term of terms) {
      for (let i = 0; i < term.length; i++) {
        const ch = term[i];
        if (!seen.has(ch)) {
          seen.add(ch);
          const bits = bitmaps.get(ch);
          assert.ok(bits[rank >> 3] & (1 << (rank & 7)), "missing single character");
          bits[rank >> 3] &= ~(1 << (rank & 7));
        }
        if (i) {
          const pair = occurrences.get(term.slice(i - 1, i + 1));
          assert.equal(pair.positions[pair.cursor++], base + i - 1);
        }
      }
      base += term.length + 1;
    }
    assert.ok(base <= (rank + 1) * search.stride);
    for (const address of info[0]) {
      addresses++;
      const plain = address.replace(/^sha256:/,"");
      const hints = model.routes(plain);
      assert.ok(hints.size);
      for (const hash of hints) {
        const code = Math.floor(hash/model.BUCKETS)*index.pages.length + page;
        assert.ok(routes[hash%model.BUCKETS].has(code), "missing route");
      }
      const sample = plain.slice(2,2+model.WINDOW);
      assert.ok(hints.has([...model.routes(sample)][0]));
    }
  }
}
assert.equal(offset,index.count);
assert.equal(byId.size,0);
for (const bits of bitmaps.values()) assert.ok(!bits.some(Boolean));
for (const list of occurrences.values()) assert.equal(list.cursor, list.positions.length);
const pairCount = [...occurrences.values()].reduce((n, list)=>n + list.cursor, 0);

// Compare ranked results with a direct scan of all original fields. Include
// repeated pairs, fields that cannot be joined, and old shared-link tokens.
const queries = new Set([...Object.keys(search.bitmaps), "a", "z", "1K", "bc1", "BC1Q", "coin", "Bitfinex", "COINBASE",
  "oo", "000", "aaaa", "aaaaa", "ababab", "00000000", "group-", "oup-0", "0-1", "not-here",
  "vPCAReZr", "1KLy2ovPCAReZr7bzBoHULrx7uAnC1AaEV", "a".repeat(search.stride+1)]);
for (const rank of [0, 512, Math.floor(index.count / 2), index.count - 1]) {
  const [id, address] = fields[rank];
  queries.add(id);
  queries.add(id.slice(5, 17));
  queries.add(id.slice(-4)+address.slice(0, 5));
  for (let n = 1; n <= 11; n++) queries.add(address.slice(3, n + 3));
}
for (const value of queries) {
  const query = value.toLowerCase();
  const expected = [];
  fields.forEach((terms, i) => {
    if (terms.some(field => field.includes(query))) expected.push(i);
  });
  const actual = await model.searchRanks(query, index.count, search, readPart, ()=>{});
  assert.deepEqual(actual, expected, "search mismatch for "+value);
}
assert.throws(()=>model.decodePositions(Uint8Array.of(128), 10), /Incomplete/);
assert.throws(()=>model.decodePositions(Uint8Array.of(0,0), 10), /Unordered/);
assert.throws(()=>model.decodePositions(Uint8Array.of(10), 10), /Invalid/);
let combinations = 0;
for (const btc of model.thresholds) for (let years=1; years<=10; years++) {
  const filters = {balanceThresholdBtc:btc, inactiveThresholdYears:years,
    scriptTypes:["All"], spendActivities:["inactive"]};
  const cells = model.accumulator(filters);
  for (const cell of grid) cells.add(cell,true);
  const result = cells.finish();
  let count=0, sats=0, outputs=0;
  for (const row of rows) {
    if (row[0] < btc || row[1]<years) continue;
    count++;
    for (let j=5; j<row.length; j+=3) { sats+=row[j+1]; outputs+=row[j+2]; }
  }
  assert.equal(result.kpi.exposed_pubkey_count,count);
  assert.equal(result.kpi.exposed_supply_sats,sats);
  assert.equal(result.kpi.exposed_utxo_count,outputs);
  combinations++;
}
for (const scriptTypes of [["P2PK","P2PKH"],["P2TR","P2SH","P2WPKH"],["All"]]) {
  const filters = {balanceThresholdBtc:7,inactiveThresholdYears:3,scriptTypes,spendActivities:["active","never_spent"]};
  const cells = model.accumulator(filters), direct = model.accumulator(filters);
  for (const cell of grid) cells.add(cell,true);
  for (const row of rows) direct.add(row);
  assert.deepEqual(cells.finish(),direct.finish());
}
console.log(JSON.stringify({height,snapshots,rows:offset,addresses,combinations,pages:index.pages.length,pairCount,queries:queries.size}));

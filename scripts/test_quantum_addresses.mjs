// Offline release check. Exercise the actual browser loaders against every
// published row, with no requests to external explorers or the producer.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
import { webcrypto } from 'node:crypto';
if (!globalThis.crypto) globalThis.crypto = webcrypto;
await import('../webapps/quantum_exposure_v3/v3_transport.js');
const { fetchDestinations, fetchArtifact, fetchEntityLabels } = globalThis.QuantumV3Transport;
const dir = new URL('../webapps/quantum_exposure_v3/', import.meta.url);
const read = name => fs.readFileSync(new URL(name, dir));
const load = async name => new Response(read(name));
const manifest = JSON.parse(read('webapp_data/published_generation.json'));
const source = read('dashboard_app.js').toString();
const state = { destinationCatalogs: {}, entityCatalog: await fetchEntityLabels(load) };
const context = vm.createContext({ state });
function section(from, to) {
  const start = source.indexOf(from);
  const end = source.indexOf(to, start + 1);
  assert(start >= 0 && end > start, from);
  vm.runInContext(source.slice(start, end), context);
}
section('const SCRIPT_TYPES_ORDER', 'const SPEND_TYPES_ORDER');
section('function parseCsvLine(', 'function getRowScriptTypes(');
section('function mempoolAddressUrl(', 'function buildMiddleEllipsis(');
section('function entityCatalogFor(', 'async function loadData(');
section('function rowMatchesTopExposureAddressQuery(', 'function aggregateFilteredExposedSupplyBySpend(');
const { parseExposureRows, mempoolAddressUrl, explorerIdsFor, rowMatchesTopExposureAddressQuery } = context;
const catalogs = state.destinationCatalogs;
catalogs.summary = await fetchDestinations('summary', load);
await assert.rejects(fetchDestinations('summary', async name => {
  const bytes = read(name);
  bytes[0] ^= 1;
  return new Response(bytes);
}), /digest mismatch/);
assert.equal(mempoolAddressUrl('group-' + 'a'.repeat(32)), null);
assert.equal(mempoolAddressUrl('https://example.com/'), null);

let rowsChecked = 0, links = 0, mixed = 0;
async function verify(name) {
  const spec = manifest.artifacts[name];
  const provenance = manifest.metadata.methodology_by_snapshot[name.split('/')[0]];
  const text = await (await fetchArtifact(name, spec, load)).text();
  const rows = parseExposureRows(text, provenance);
  assert.equal(rows.length, spec.rows);
  for (const row of rows) {
    const amounts = JSON.parse(row.exposed_supply_sats_by_script_type);
    const ids = row.explorerIds;
    assert.equal(ids.length, Object.values(amounts).filter(n => n > 0).length);
    assert.equal(new Set(ids).size, ids.length);
    if (ids.length > 1) mixed++;
    for (const id of ids) {
      const url = new URL(mempoolAddressUrl(id));
      assert.equal(url.origin, 'https://mempool.space');
      assert.equal(url.pathname, id.startsWith('sha256:') ? '/scripthash/' + id.slice(7) : '/address/' + id);
      assert(rowMatchesTopExposureAddressQuery(row, id.replace(/^sha256:/, '')));
      links++;
    }
    assert(rowMatchesTopExposureAddressQuery(row, row.display_group_ids));
    assert.equal(row.identity, state.entityCatalog.byGroup.get(row.display_group_ids) || '');
    if (row.identity) assert(rowMatchesTopExposureAddressQuery(row, row.identity));
    rowsChecked++;
  }
  assert.equal(explorerIdsFor(rows[0], {}).length, 0);
  assert.equal(explorerIdsFor({...rows[0], display_group_ids: 'group-' + '0'.repeat(32)}, provenance).length, 0);
}

const summaries = Object.keys(manifest.artifacts).filter(name => name.endsWith('_top100.csv'));
for (const name of summaries) await verify(name);
catalogs.detail = await fetchDestinations('detail', load);
for (const token of Object.keys(catalogs.summary.entries)) assert(!catalogs.detail.entries[token]);
await verify(manifest.snapshot_blockheight + '/dashboard_pubkeys_ge_1btc.csv');
assert(mixed > 0 && summaries.length > 1);
console.log({ snapshots: summaries.length, rowsChecked, links, mixed });

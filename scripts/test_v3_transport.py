"""Exercise the immutable pilot format without any node, database or network."""
import gzip
import json
import shutil
import subprocess
import unittest

from scripts.automation import _v3_transport as wire


def spec(raw):
    sha = wire.digest(raw)
    return dict(sha256=sha, bytes=len(raw), path=wire.object_path(sha, ".csv"))


def history(latest):
    raw = b"snapshot,value\n" + b"".join(
        f"{n},12\n".encode() * wire.GRID_ROWS for n in wire.history_heights(latest))
    descriptor = dict(spec(raw), first_snapshot=10000, latest_snapshot=latest)
    obj, data = wire.encode(wire.HISTORY, descriptor, raw, None, None)
    return obj, data, raw


class TransportTest(unittest.TestCase):
    base = b"header\r\na\r\nb\r\nc\r\nunchanged\r\n"
    current = b"header\r\nnew\r\nb\r\nc\r\na\r\na\r\nend"

    def test_runs_reordering_duplicate_and_truncation(self):
        delta = wire.make_patch(self.base, self.current)
        descriptor = spec(self.current)
        self.assertEqual(wire.apply_patch(self.base, delta, descriptor), self.current)
        for payload in (delta[:68], delta[:-1], delta+b"c", delta[:69]+b"c"+b"\xff"*8,
                        delta[:69]+b"l"+b"\xff"*4, delta[:-1]+b"x"):
            with self.assertRaises(ValueError):
                wire.apply_patch(self.base, payload, descriptor)
        with self.assertRaises(ValueError):
            wire.apply_patch(self.current, delta, descriptor)

    def test_compressed_history(self):
        raw = b"snapshot,metric\n400,123\n"
        obj, data = wire.encode(wire.HISTORY, spec(raw), raw, None, None)
        self.assertEqual(wire.decode(wire.HISTORY, obj, data, None), raw)
        with self.assertRaises(ValueError):
            wire.decode(wire.HISTORY, obj, data[:-1], None)
        with self.assertRaises(ValueError):
            wire.unpack(data, 4)

    def test_milestone_boundaries(self):
        self.assertEqual(wire.history_heights(9999), [9999])
        self.assertEqual(wire.history_heights(10000), [10000])
        self.assertEqual(wire.history_heights(20000), [10000, 20000])
        self.assertEqual(wire.history_heights(20001), [10000, 20000, 20001])
        self.assertEqual(len(wire.history_heights(981753)), 99)
        old, prefix, raw = history(19999)
        boundary, same, _ = history(20000)
        next_tip, changed, _ = history(20001)
        self.assertEqual(prefix, same)
        self.assertNotEqual(prefix, changed)
        self.assertEqual(wire.decode(wire.HISTORY, old, prefix, None), raw)
        with self.assertRaises(ValueError):
            wire.decode(wire.HISTORY, dict(old, latest_grid=boundary["latest_grid"]), same, None)
        with self.assertRaises(ValueError):
            wrong = raw.replace(b"10000,", b"10001,", 1)
            wire.encode(wire.HISTORY, dict(spec(wrong), first_snapshot=10000, latest_snapshot=19999),
                        wrong, None, None)

    def test_cadence_and_forced_checkpoint(self):
        base = b"a"*24000000+b"\nb\n"
        raw = base+b"c\n"
        key = "100/"+wire.DETAIL
        checkpoint, packed = wire.encode(key, spec(base), base, None, None)
        parent = dict(snapshot_blockheight=100, artifacts={key: checkpoint})
        loader = lambda name: packed
        newest = "123/"+wire.DETAIL
        delta, data = wire.encode(newest, spec(raw), raw, parent, loader)
        self.assertEqual(delta["encoding"], "rows1")
        self.assertLess(len(data), 512)
        self.assertEqual(wire.decode(newest, delta, data, loader), raw)
        parent = dict(snapshot_blockheight=123, artifacts={newest: delta})
        self.assertEqual(wire.anchor(parent)["height"], 100)
        with self.assertRaises(ValueError):
            wire.decode("124/"+wire.DETAIL, delta, data, loader)
        for height, forced in [(124, False), (101, True)]:
            obj, data = wire.encode(str(height)+"/"+wire.DETAIL, spec(raw), raw, parent, loader, force_full=forced)
            self.assertNotIn("encoding", obj)
            self.assertEqual(gzip.decompress(data), raw)

    @unittest.skipUnless(shutil.which("node"), "Node required for browser decoder")
    def test_entity_catalog(self):
        script = """
const assert = require('node:assert/strict');
const fs = require('node:fs');
if (!globalThis.crypto) globalThis.crypto = require('node:crypto').webcrypto;
require('./webapps/quantum_exposure_v3/v3_transport.js');
const {fetchEntityLabels} = QuantumV3Transport;
(async () => {
  let bytes;
  const result = await fetchEntityLabels(async path => {
    bytes = fs.readFileSync('webapps/quantum_exposure_v3/' + path);
    return new Response(bytes);
  });
  assert.equal(result.byGroup.size, 40291);
  assert.equal(Object.keys(result.categories).length, 309);
  assert.equal(Object.keys(result.groups).length, 11);
  for (const [id, label] of result.byGroup) {
    assert.match(id, /^group-[0-9a-f]{32}$/);
    assert.ok(result.groups[result.categories[label][0]].includes(label));
  }
  await assert.rejects(fetchEntityLabels(async () => new Response(bytes.subarray(1))));
  bytes[0] ^= 1;
  await assert.rejects(fetchEntityLabels(async () => new Response(bytes)), /digest mismatch/);
})().catch(e => { console.error(e); process.exitCode=1; });
"""
        subprocess.run(["node", "-e", script], check=True, timeout=15)

    @unittest.skipUnless(shutil.which("node"), "Node required for browser decoder")
    def test_browser_interoperability(self):
        script = """
const assert = require('node:assert/strict');
const fs = require('node:fs');
if (!globalThis.crypto) globalThis.crypto = require('node:crypto').webcrypto;
require('./webapps/quantum_exposure_v3/v3_transport.js');
const {base, current, obj, bytes, path, grids} = JSON.parse(fs.readFileSync(0, 'utf8'));
const {fetchArtifact} = QuantumV3Transport;
let reads = 0;
let broken = false;
async function load(url) {
  if (url === 'webapp_data/' + path) {
    reads++;
    return new Response(Buffer.from(base,'hex'));
  }
  assert.equal(url,'webapp_data/' + obj.path);
  return new Response(Buffer.from(broken ? bytes.slice(2) : bytes, 'hex'));
}
(async () => {
  const key = '101/dashboard_pubkeys_ge_1btc.csv';
  for (let i=0;i<2;i++) assert.equal(await (await fetchArtifact(key,obj,load)).text(),current);
  assert.equal(reads,1);
  await assert.rejects(fetchArtifact(key,{...obj, path:'../x'},load));
  await assert.rejects(fetchArtifact(key,{...obj, bytes:obj.bytes-1},load));
  await assert.rejects(fetchArtifact(key.replace('101','124'),obj,load));
  broken=true;
  await assert.rejects(fetchArtifact(key,obj,load));
  let prefixReads = 0;
  const history = 'historical_eco.csv';
  for (const [spec, payload, raw] of grids) {
    const fetchPrefix = async url => {
      assert.equal(url,'webapp_data/' + spec.path);
      prefixReads++;
      return new Response(Buffer.from(payload,'hex'));
    };
    assert.equal(await (await fetchArtifact(history,spec,fetchPrefix)).text(),raw);
    await assert.rejects(fetchArtifact(history,{...spec,latest_grid:'bad!'},fetchPrefix));
  }
  assert.equal(prefixReads,2);
})().catch(e => { console.error(e); process.exitCode=1; });
"""
        base = dict(height=100, bytes=len(self.base), sha256=wire.digest(self.base))
        data = gzip.compress(wire.make_patch(self.base, self.current))
        sha = wire.digest(data)
        obj = dict(spec(self.current), checkpoint=base, wire_sha256=sha, encoding="rows1",
                   path=wire.object_path(sha, ".rows.bin"))
        fixture = dict(base=gzip.compress(self.base).hex(), current=self.current.decode(),
                       bytes=data.hex(), obj=obj, path=wire.checkpoint_path(base))
        fixture["grids"] = [[desc, payload.hex(), raw.decode()]
                            for desc, payload, raw in map(history, [19999, 20000, 20001])]
        subprocess.run(["node", "-e", script], input=json.dumps(fixture), check=True, text=True, timeout=15)

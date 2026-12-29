"""Check the optional stage using isolated, synthetic aggregate handoffs."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from scripts.automation import _bch as bch


def point(h):
    grid = [[t, 100, 2, 1, 1368, 50, 1, 1, 451, 150, 3, 1, 1645]
            for t in (bch.SLIDER if h > 980000 else bch.PRESETS)]
    return [h, f"{h:064x}", 1000, 200, 1502407559, 479000, f"{479000:064x}", 1502406877, grid]


class BchSupplement(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.repo = root / "repos/site"
        self.run = root / "run"
        self.run.mkdir()
        self.source = root / "onchain/quantum-bch-history/ready.json"
        self.source.parent.mkdir(mode=0o700, parents=True)
        self.rows = [point(h) for h in range(480000, 980001, 10000)] + [point(982050)]

    def stage(self, payload, block=None):
        self.source.write_bytes(payload)
        self.source.chmod(0o600)
        return bch.stage_bch(self.repo, self.run, 982050, block or self.rows[-1][1])

    def test_only_complete_and_matching(self):
        data = bch.encode(self.rows)
        self.assertFalse(self.stage(data, "0"*64))
        self.assertFalse(self.stage(data[:-4]))
        self.assertFalse(self.stage(data.replace(b"1368", b"1369")))
        self.assertFalse(self.stage(bch.encode(self.rows[1:])))
        self.assertFalse(self.stage(bch.encode([self.rows[0],*self.rows])))
        path = self.run / "preparing" / bch.DEST
        self.assertFalse(path.exists())
        self.assertTrue(self.stage(data))
        self.assertEqual(path.read_bytes(), data)
        self.rows[-1][-1][0][9] += 1
        self.assertFalse(self.stage(bch.encode(self.rows)))
        self.assertEqual(path.read_bytes(), data)

    def test_clock_and_shape(self):
        self.rows[-1][7] = self.rows[-1][4]+1
        self.assertFalse(self.stage(bch.encode(self.rows)))
        self.rows[-1] = point(982050)
        self.rows[-1].append("unexpected field")
        self.assertFalse(self.stage(bch.encode(self.rows)))

    def test_browser_contract(self):
        js = Path("webapps/quantum_exposure_v3/assets/bch.js").read_text()
        js += """
const assert = require("node:assert/strict");
const fixture = JSON.parse(require("node:fs").readFileSync(0));
(async () => {
  const index = await QuantumBch.validate(fixture);
  const totals = {supply_sats:1000, exposed_supply_sats:200};
  const match = (height, hash) => QuantumBch.match(index, height, hash, totals);
  const hash = fixture.rows.at(-1)[1];
  const row = match(982050, hash);
  assert.equal(match(982050, "0".repeat(64)), null);
  assert.equal(match(470000, hash), null);
  assert.equal(QuantumBch.match(index,982050,hash,{...totals,supply_sats:999}), null);
  assert.equal(QuantumBch.select(row,["P2PKH"])[0],100);
  assert.equal(QuantumBch.select(row,["P2WPKH"],7000)[0],50);
  assert.equal(QuantumBch.select(row,["P2TR"])[0],0);
  const both = QuantumBch.select(row,["P2PKH","P2WPKH"]);
  assert.deepEqual(both, [150,3,1,1645]);
  const kpi = QuantumBch.add({...totals,exposed_pubkey_count:2,
    exposed_utxo_count:2,estimated_migration_blocks:0}, both);
  assert.equal(kpi.exposed_supply_sats,350);
  assert.equal(kpi.exposed_pubkey_count,3);
  assert.equal(kpi.supply_sats,1000);
  assert.equal(totals.exposed_supply_sats,200);
  fixture.rows.at(-1)[2]++;
  await assert.rejects(QuantumBch.validate(fixture));
})().catch(err => {console.error(err);process.exitCode=1;});
"""
        subprocess.run(["node","-e",js],input=bch.encode(self.rows),check=True)


if __name__ == "__main__":
    unittest.main()

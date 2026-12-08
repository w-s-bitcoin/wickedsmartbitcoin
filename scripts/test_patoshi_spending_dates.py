"""Fixture coverage for Patoshi's spending header sources and label boundary."""

import csv
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from webapps.patoshi_pattern import patoshi_webapp_data_update as patoshi


def write_csv(path, fields, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(fields)
        writer.writerows(rows)


class PatoshiSpendingDatesTests(unittest.TestCase):
    def test_hourly_staging_and_header_fallback_preserve_original_labels(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            assets, stage, output = root / "assets", root / "stage", root / "out"
            recent = "block_data_900000_999999.csv"
            write_csv(assets / recent, ["block_height", "timestamp"], [(979181, 100)])
            write_csv(stage / recent, ["block_height", "timestamp"], [(979181, 200), (979184, 401)])
            write_csv(assets / "block_data_100000_199999.csv",
                      ["block_height", "timestamp"], [(120450, 300)])
            write_csv(root / "original.csv", ["Block Height"], [(30178,), (30250,)])
            write_csv(root / "updated.csv", ["Block Height"], [(30172,), (30250,), (30251,)])
            write_csv(root / "coinbase.csv", ["Height", "ExtraNonceDecimal", "isSpent"],
                      [(h, 195, 0) for h in (30172, 30178, 30250, 30251)])
            write_csv(root / "empty.csv", ["Height"], [])
            blocks = {h: {"timestamp": str(10 + h), "difficulty": "1", "target": "ff"}
                      for h in (0, 30172, 30178, 30250, 30251)}
            spend = {30172: (1, 979181), 30178: (1, 120450), 30250: (1, 979184), 30251: (1, 979185)}
            with patch.multiple(
                patoshi, REPO_ROOT=root, OUTPUT_DIR=output,
                OUTPUT_CSV=output / "patoshi_blocks.csv", OUTPUT_META=output / "patoshi_metadata.json",
                PATOSHI_ORIGINAL_BLOCKS_PATH=root / "original.csv",
                PATOSHI_UPDATED_BLOCKS_PATH=root / "updated.csv",
                COINBASE_2009_PATH=root / "coinbase.csv", COINBASE_2010_PATH=root / "empty.csv",
            ), patch.dict(patoshi.os.environ, {"PATOSHI_STAGED_ASSETS_DIR": str(stage)}), \
                    patch.object(patoshi, "read_block_data", return_value=blocks), \
                    patch.object(patoshi, "read_pattern_support", return_value={30250: ("0.2", "weak")}), \
                    patch.object(patoshi, "enrich_coinbase_spend_state", return_value=(spend, 979185, "fixture")), \
                    patch.object(patoshi, "run_psql_query", return_value=([["979185", "600"]], "fixture")) as query:
                patoshi.main()
                query.assert_called_once()
                self.assertIn("IN (979185)", query.call_args.args[0])
            with (output / "patoshi_blocks.csv").open(newline="") as data:
                rows = {int(row["height"]): row for row in csv.DictReader(data)}
            self.assertEqual([h for h, row in rows.items() if row["patoshi_original"] == "1"], [0, 30178, 30250])
            self.assertEqual([h for h, row in rows.items() if row["patoshi_updated"] == "1"], [0, 30251])
            self.assertEqual(rows[30250]["patoshi"], "0")
            self.assertEqual(rows[30250]["patoshi_pattern_support"], "")
            self.assertEqual(
                [rows[h]["spending_timestamp"] for h in (30172, 30178, 30250, 30251)],
                ["200", "300", "401", "600"],
            )
            self.assertEqual(rows[30250]["spending_datetime"], "1970-01-01T00:06:41Z")
            self.assertEqual(rows[0]["spending_datetime"], "")
            self.assertEqual(json.loads((output / "patoshi_metadata.json").read_text())["spent_without_spending_date_count"], 0)


if __name__ == "__main__":
    unittest.main()

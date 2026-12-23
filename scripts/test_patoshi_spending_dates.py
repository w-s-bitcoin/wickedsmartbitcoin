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




class PatoshiPublicationTests(unittest.TestCase):
    def setUp(self):
        from datetime import datetime, timezone
        import shutil
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.source = root / "published"
        self.source.mkdir()
        self.now = datetime(2026, 12, 1, 3, 5, tzinfo=timezone.utc)
        self.copy = shutil.copytree
        self.generation = 0
        self.rewards = {0: None, 1: None, 2: None}
        self.times = {}
        self.recent = []
        self.parent = "uninitialized"
        self.anchor = "a" * 64
        self.calls = []
        write_csv(root / "coinbases", ["Height", "ExtraNonceDecimal", "isSpent"],
                  [(1, 23, 0), (2, 42, 0)])
        write_csv(root / "empty", ["Height"], [])
        write_csv(root / "labels", ["Block Height"], [(1,)])
        write_csv(root / "blocks", ["block_height", "block_hash", "timestamp", "difficulty", "target"],
                  [(n, str(n), 10+n, 1, "ff") for n in range(3)])
        write_csv(root / "scores", ["height", "block_hash", "score", "band"], [(1, "1", "0.5", "weak")])
        config = patch.multiple(
            patoshi, ORIGINS=3, BLOCK_DATA_PATH=root / "blocks",
            PATTERN_SUPPORT_PATH=root / "scores", PATOSHI_ORIGINAL_BLOCKS_PATH=root / "labels",
            PATOSHI_UPDATED_BLOCKS_PATH=root / "labels", COINBASE_2009_PATH=root / "coinbases",
            COINBASE_2010_PATH=root / "empty",
        )
        config.start()
        self.addCleanup(config.stop)

    def publish(self, height, digest):
        self.generation += 1
        stage = self.source.parent / str(self.generation)

        def read_all(cur, tip):
            self.calls.append(tip)
            return self.rewards, self.times

        with patch.object(patoshi, "checked_header", return_value=self.parent), \
             patch.object(patoshi, "recent_spends", return_value=self.recent), \
             patch.object(patoshi, "all_rewards", side_effect=read_all):
            meta = patoshi.publish_snapshot(None, self.source, stage, height, digest, self.now)
        self.parent = digest
        self.copy(stage, self.source, dirs_exist_ok=True)
        self.assertEqual(meta["spending_height_last_queried_height"], height)
        self.assertEqual(meta["spending_height_last_queried_hash"], digest)
        self.assertEqual(meta["generated_at"], self.now.isoformat().replace("+00:00", "Z"))
        return meta, (stage / "patoshi_blocks.csv").exists()

    def test_ordinary_block_and_idle_hour_do_not_regenerate_unchanged_csv(self):
        from datetime import timedelta
        initial, rebuilt = self.publish(1000, self.anchor)
        self.assertTrue(rebuilt)
        self.now += timedelta(minutes=1)
        digest = "b" * 64
        meta, rebuilt = self.publish(1001, digest)
        self.assertFalse(rebuilt)
        self.assertEqual(meta["data_sha256"], initial["data_sha256"])
        self.assertEqual(meta["reconciled_height"], 1000)
        self.now += timedelta(hours=1)
        meta, rebuilt = self.publish(1001, digest)
        self.assertFalse(rebuilt)
        self.assertEqual(meta["reconciled_height"], 1001)
        self.assertEqual(self.calls, [1000, 1001])

    def test_spend_rebuild_and_same_height_reorg(self):
        self.publish(1000, self.anchor)
        self.rewards[1] = 1001
        self.times[1001] = patoshi.block_time(5000)
        self.recent = [[1, 1001, 5000]]
        meta, rebuilt = self.publish(1001, "b" * 64)
        self.assertTrue(rebuilt)
        self.assertEqual(meta["spent_count"], 1)
        self.rewards[1] = None
        self.recent = []
        self.times.clear()
        meta, rebuilt = self.publish(1001, "c" * 64)
        self.assertTrue(rebuilt)
        self.assertEqual(meta["spent_count"], 0)

    def test_week_gap_includes_spend_outside_recent_window_and_retry_is_cheap(self):
        self.publish(1000, self.anchor)
        self.rewards[2] = 1015
        self.times[1015] = patoshi.block_time(5100)
        meta, rebuilt = self.publish(2008, "b"*64)
        self.assertTrue(rebuilt)
        self.assertEqual(meta["spent_count"], 1)
        with (self.source / "patoshi_blocks.csv").open() as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(rows[2]["spending_height"], "1015")
        self.assertEqual(rows[2]["spending_timestamp"], "5100")
        self.assertEqual(rows[1]["patoshi_pattern_band"], "weak")
        self.assertEqual(rows[1]["patoshi_original"], "1")
        _, rebuilt = self.publish(2008, "b"*64)
        self.assertFalse(rebuilt)
        self.assertEqual(self.calls, [1000, 2008])

    def test_incomplete_spend_cannot_advance_marker(self):
        self.publish(1000, self.anchor)
        self.recent = [[1, 1001, 5000]]
        before = (self.source / "patoshi_metadata.json").read_bytes()
        with self.assertRaises(RuntimeError):
            self.publish(1001, "b"*64)
        self.assertEqual(before, (self.source / "patoshi_metadata.json").read_bytes())
        self.assertFalse((self.source.parent / "2/patoshi_metadata.json").exists())

    def test_missing_reward_or_timestamp_and_wrong_chain_are_fatal(self):
        from unittest.mock import MagicMock
        cur = MagicMock()
        cur.fetchone.return_value = (100, "orphan", self.anchor)
        with self.assertRaises(RuntimeError):
            patoshi.checked_header(cur, 100, "other")
        cur.__iter__.return_value = [(0, None, False)]
        with self.assertRaises(RuntimeError):
            patoshi.all_rewards(cur, 1000)
        cur.__iter__.side_effect = [iter([(0, None, False), (1, 900, False), (2, None, False)]), iter([])]
        with self.assertRaises(RuntimeError):
            patoshi.all_rewards(cur, 1000)


if __name__ == "__main__":
    unittest.main()

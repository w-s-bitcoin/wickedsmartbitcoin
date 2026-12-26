#!/usr/bin/env python3
"""Current-chain KPI publication remains independent of archived BIP-110."""

import importlib.util
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
RUNNER = ROOT / "scripts" / "automation" / "_run_onchain.py"


def load_runner():
    spec = importlib.util.spec_from_file_location("wsb_test_onchain_kpis", RUNNER)
    module = importlib.util.module_from_spec(spec)
    with tempfile.TemporaryDirectory(prefix="wsb-onchain-import-") as temporary:
        with patch.dict(sys.modules, {"dotenv": types.SimpleNamespace(load_dotenv=lambda **_: None)}), patch.dict(os.environ, {
            "ANIMATIONS_ENV_FILE": str(Path(temporary) / ".env"),
            "ANIMATIONS_REPO_DIR": str(ROOT),
        }):
            spec.loader.exec_module(module)
    return module


class OnchainKpiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.runner = load_runner()

    def test_current_tip_payload_does_not_use_archived_metadata(self):
        runner = self.runner
        snapshot = (968853, 1790522376, "17021ec5", 132757073449487.5, 2009013979155096, 1789801745)
        with patch.object(runner, "load_current_kpi_block", return_value=snapshot):
            payload = runner.build_top_kpis_payload()
        self.assertEqual(payload["block_height"], 968853)
        self.assertEqual(payload["block_time_utc"], "2026-09-27 15:19:36 UTC")
        self.assertEqual(payload["supply_btc"], 20090139.79155096)
        self.assertEqual(payload["subsidy_sats"], 312500000)
        self.assertEqual(payload["target_hex"], runner.target_hex_from_bits("17021ec5"))
        self.assertGreater(payload["target_hashrate_hps"], 0)
        self.assertEqual(payload["difficulty_display"], "132.76T")
        self.assertEqual(payload["difficulty_epoch_start_timestamp"], 1789801745)
        self.assertEqual(payload["projected_difficulty_adjustment_percent"], -2.29)

    def test_failed_git_preflight_leaves_no_empty_priority_stage(self):
        runner = self.runner
        with patch.object(runner, "mark_onchain_pending"), \
             patch.object(runner, "acquire_lock"), \
             patch.object(runner, "release_lock") as release, \
             patch.object(runner, "git_pull_rebase", return_value=False), \
             patch.object(runner, "create_stage_run_dir") as stage, \
             patch.object(runner, "trigger_git_deploy_if_safe") as deploy:
            self.assertEqual(runner.main(), 1)
        stage.assert_not_called()
        deploy.assert_not_called()
        release.assert_called_once()

    def test_difficulty_projection_follows_period_block_pace(self):
        project = self.runner.projected_difficulty_adjustment_percent
        start = 1_000_000_000
        self.assertIsNone(project(967680, start, start))
        self.assertIsNone(project(967681, start - 1, start))
        self.assertAlmostEqual(project(967680 + 1008, start + 1008 * 600, start), 0.05, places=2)
        self.assertGreater(project(967680 + 1008, start + 1008 * 580, start), 0)
        self.assertLess(project(967680 + 1008, start + 1008 * 620, start), 0)

    def test_idle_reconciliation_uses_same_lock_and_no_other_producers(self):
        r = self.runner
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp)
            (stage / "preparing").mkdir()
            with (
                patch.dict(os.environ, {"WSB_PATOSHI_ONLY": "123:"+"b"*64}),
                patch.object(r, "mark_onchain_pending"),
                patch.object(r, "acquire_lock") as acquire,
                patch.object(r, "release_lock") as release,
                patch.object(r, "git_pull_rebase", return_value=True),
                patch.object(r, "create_stage_run_dir", return_value=stage),
                patch.object(r, "stage_patoshi", return_value=True) as reconcile,
                patch.object(r, "build_top_kpis_payload") as kpis,
                patch.object(r, "run_script") as script,
                patch.object(r, "trigger_git_deploy_if_safe", return_value=True) as deploy,
            ):
                self.assertEqual(r.main(), 0)
            acquire.assert_called_once()
            release.assert_called_once()
            reconcile.assert_called_once_with(stage, 123, "b"*64)
            script.assert_not_called()
            kpis.assert_not_called()
            deploy.assert_called_once_with(allow_active_onchain_lock=True)
            self.assertTrue((stage / "files").exists())

    def test_failed_deploy_keeps_complete_phase_and_returns_failure(self):
        r = self.runner
        with tempfile.TemporaryDirectory() as folder:
            stage = Path(folder)
            with (
                patch.object(r, "mark_onchain_pending"),
                patch.object(r, "acquire_lock"),
                patch.object(r, "release_lock") as release,
                patch.object(r, "git_pull_rebase", return_value=True),
                patch.object(r, "create_stage_run_dir", return_value=stage),
                patch.object(r, "bip110_dashboard_finalized", return_value=True),
                patch.object(r, "build_top_kpis_payload", return_value={"block_height": 981220}),
                patch.object(r, "stage_patoshi", return_value=True),
                patch.object(r, "stage_target_hashes", return_value="a"*64),
                patch.object(r, "trigger_git_deploy_if_safe", return_value=False),
                patch.object(r, "run_script") as issuance,
            ):
                self.assertEqual(r.main(), 1)
                self.assertTrue((stage / "files/assets/top_kpis.json").exists())
                issuance.assert_not_called()
                release.assert_called_once()

    def test_archived_bip110_still_stages_kpis_and_runs_issuance(self):
        runner = self.runner
        with tempfile.TemporaryDirectory(prefix="wsb-onchain-stage-") as temporary:
            run_dir = Path(temporary) / "onchain-test"
            (run_dir / "files").mkdir(parents=True)
            cache_dir = Path(temporary) / "existing-issuance-cache"
            cache_dir.mkdir()
            (cache_dir / "issuance_rate_data.json").write_text("old payload")
            def stage_issuance(*args):
                (run_dir / "files").rename(run_dir / "published")
                (run_dir / "preparing").mkdir()
                return 3

            with (
                patch.object(runner, "mark_onchain_pending"),
                patch.object(runner, "acquire_lock"),
                patch.object(runner, "release_lock"),
                patch.object(runner, "create_stage_run_dir", return_value=run_dir),
                patch.object(runner, "git_pull_rebase", return_value=True),
                patch.object(runner, "bip110_dashboard_finalized", return_value=True),
                patch.object(runner, "build_top_kpis_payload", return_value={"block_height": 968853}) as build,
                patch.object(runner, "run_script", return_value=True) as run_script,
                patch.object(runner, "stage_patoshi", return_value=True) as patoshi,
                patch.object(runner, "ISSUANCE_RATE_WEBAPP_DATA_DIR", cache_dir),
                patch.object(runner, "stage_tree", side_effect=stage_issuance),
                patch.object(runner, "stage_target_hashes", return_value="a"*64) as target,
                patch.object(runner, "phase_casascius_data", return_value=True) as casascius,
                patch.object(runner, "stage_pilot", return_value=False) as pilot,
                patch.object(runner, "trigger_git_deploy_if_safe") as deploy,
            ):
                self.assertEqual(runner.main(), 0)
            target.assert_called_once_with(run_dir, 968853)
            casascius.assert_called_once_with(run_dir, 968853, "a"*64)
            pilot.assert_called_once_with(runner.REPO_DIR, run_dir, 968853, "a"*64)
            build.assert_called_once_with()
            run_script.assert_called_once()
            self.assertEqual(run_script.call_args.args[0], runner.ISSUANCE_RATE_SCRIPT)
            deploy.assert_called_with(allow_active_onchain_lock=True)
            self.assertEqual(deploy.call_count, 2)
            staged = run_dir / "published" / "assets" / "top_kpis.json"
            self.assertEqual(json.loads(staged.read_text()), {"block_height": 968853})
            patoshi.assert_called_once_with(run_dir, 968853, "a"*64)
            self.assertFalse((run_dir / "files" / "webapps" / "bip110_signaling").exists())
            self.assertFalse((run_dir / "tmp_issuance_rate_webapp_data").exists())


if __name__ == "__main__":
    unittest.main()

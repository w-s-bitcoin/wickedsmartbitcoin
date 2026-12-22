#!/usr/bin/env python3
"""Regression coverage for the Stage 4 hourly publication handoff."""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import sync_main_data_to_dev as syncer


AUTOMATION_DIR = Path(os.getenv("ANIMATIONS_AUTOMATION_DIR", str(ROOT / "scripts" / "automation"))).expanduser()


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load test module: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@unittest.skipUnless(AUTOMATION_DIR.is_dir(), "automation scripts are unavailable")
class HourlyPublicationPipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Import helpers without reading the operator's .env or inheriting a
        # production checkout override. Neither runner entry point is invoked.
        with tempfile.TemporaryDirectory(prefix="wsb-stage4-import-") as temporary:
            with patch.dict(os.environ, {
                "ANIMATIONS_ENV_FILE": str(Path(temporary) / ".env"),
                "ANIMATIONS_REPO_DIR": str(ROOT),
            }):
                cls.hourly = load_module("wsb_test_run_1h", AUTOMATION_DIR / "_run_1h.py")
                cls.deploy = load_module("wsb_test_git_deploy", AUTOMATION_DIR / "_git_deploy.py")

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="wsb-hourly-stage-test-")
        self.staging_root = Path(self.temporary.name)
        self.deploy.STAGING_ROOT = self.staging_root

    def test_automation_resolves_its_sibling_deployer_and_checkout(self):
        self.assertEqual(self.hourly.GIT_DEPLOY_SCRIPT, AUTOMATION_DIR / "_git_deploy.py")
        self.assertEqual(self.hourly.REPO_DIR, ROOT)
        self.assertEqual(self.deploy.REPO, ROOT)

    def tearDown(self):
        self.temporary.cleanup()

    def make_run(self, name: str, *, completed: bool = False) -> Path:
        run_dir = self.staging_root / name
        files_dir = run_dir / "files"
        files_dir.mkdir(parents=True)
        (files_dir / "payload.txt").write_text(name, encoding="utf-8")
        if completed:
            (run_dir / self.deploy.HOURLY_STAGE_COMPLETE_SENTINEL).write_text(
                "complete\n", encoding="utf-8"
            )
        return run_dir

    def test_partial_hourly_phases_cannot_complete_or_publish(self):
        for failure in ("webapps", "casascius"):
            run_dir = self.make_run("1h-" + failure)
            with (
                self.subTest(failure=failure),
                patch.object(self.hourly, "has_onchain_priority_work", return_value=False),
                patch.object(self.hourly, "acquire_lock"),
                patch.object(self.hourly, "release_lock") as release,
                patch.object(self.hourly, "create_stage_run_dir", return_value=run_dir),
                patch.object(self.hourly, "git_pull_rebase", return_value=True),
                patch.object(self.hourly, "phase_bitcoin_metrics"),
                patch.object(self.hourly, "phase_webapp_data", return_value=failure != "webapps"),
                patch.object(self.hourly, "phase_casascius_data", return_value=failure != "casascius"),
                patch.object(self.hourly, "trigger_git_deploy") as deploy,
            ):
                self.assertFalse(self.hourly.main())
                self.assertFalse((run_dir / ".complete").exists())
                deploy.assert_not_called()
                release.assert_called_once()

    def test_failed_notebook_stops_before_any_asset_copy(self):
        with patch.object(self.hourly, "run_notebook", return_value=False), \
             patch.object(self.hourly, "copy_if_changed") as copy:
            with self.assertRaises(RuntimeError):
                self.hourly.phase_bitcoin_metrics(self.staging_root)
            copy.assert_not_called()

    def test_source_less_deploy_never_lists_incomplete_hourly_runs(self):
        self.make_run("1h-20260101000000-1")
        partial = self.make_run("1h-20260101000001-2")
        (partial / ".complete.tmp-2").write_text("partial\n", encoding="utf-8")
        self.make_run("1h-20260101000002-3", completed=True)
        self.make_run("onchain-20260101000003-4")

        self.assertEqual(
            [path.name for path in self.deploy._list_stage_run_dirs_for_source(None)],
            ["1h-20260101000002-3", "onchain-20260101000003-4"],
        )
        self.assertEqual(
            [path.name for path in self.deploy._list_stage_run_dirs_for_source("1h")],
            ["1h-20260101000002-3"],
        )

    def test_atomic_completion_sentinel_exposes_run_only_after_success(self):
        run_dir = self.make_run("1h-20260101000000-1")
        self.assertEqual(self.deploy._list_stage_run_dirs(), [])

        self.hourly.mark_stage_run_complete(run_dir)

        self.assertEqual(self.deploy._list_stage_run_dirs(), [run_dir])
        self.assertEqual((run_dir / ".complete").read_text(encoding="utf-8"), "complete\n")
        self.assertEqual(list(run_dir.glob(".complete.tmp-*")), [])

    def test_empty_onchain_stages_do_not_block_hourly_work(self):
        run_dir = self.staging_root / "onchain-failed-preflight"
        (run_dir / "files" / "assets").mkdir(parents=True)
        for module in (self.hourly, self.deploy):
            with self.subTest(module=module.__name__), \
                 patch.object(module, "STAGING_ROOT", self.staging_root), \
                 patch.object(module, "ONCHAIN_PENDING", self.staging_root / "pending"), \
                 patch.object(module, "LOCK_ONCHAIN", self.staging_root / "onchain.lock"):
                check = (module.has_onchain_priority_work if module is self.hourly
                         else module._has_onchain_stage)
                self.assertFalse(check())
                payload = run_dir / "files" / "assets" / "top_kpis.json"
                payload.write_text('{"height":123}\n')
                self.assertTrue(check())
                payload.unlink()

    def test_live_onchain_lock_still_blocks_hourly_without_staged_payloads(self):
        lock = self.staging_root / "onchain.lock"
        lock.write_text(str(os.getpid()))
        with patch.object(self.hourly, "STAGING_ROOT", self.staging_root), \
             patch.object(self.hourly, "LOCK_ONCHAIN", lock):
            self.assertTrue(self.hourly.has_onchain_priority_work())

    def test_hourly_marker_builder_matches_transition_builder_exactly(self):
        data = (ROOT / syncer.DAILY_PRICE_PATH).read_bytes()
        hourly_marker = self.hourly.build_daily_price_metadata(data)
        transition_marker = json.loads(syncer.build_daily_price_publication_marker(data))
        self.assertEqual(hourly_marker, transition_marker)

    def test_hourly_marker_builder_rejects_invalid_series_semantics(self):
        valid = (
            "date,timestamp,price,daily_high,block_height\n"
            "1/3/09,2009-01-03 23:59:59,0.0,0.0,0\n"
            "1/4/09,2009-01-04 23:59:59,10.0,11.0,1\n"
            "1/5/09,2009-01-05 12:00:00,12.0,13.0,2\n"
        ).encode("utf-8")
        cases = (
            valid.replace(
                b"1/4/09,2009-01-04 23:59:59",
                b"1/6/09,2009-01-06 23:59:59",
            ),
            valid.replace(b",12.0,13.0,2\n", b",12.0,13.0,0\n"),
            valid.replace(b",10.0,11.0,1\n", b",not-a-price,11.0,1\n"),
            valid.replace(b",10.0,11.0,1\n", b",-10.0,11.0,1\n"),
            valid.replace(b",10.0,11.0,1\n", b",NaN,11.0,1\n"),
            valid.replace(b",10.0,11.0,1\n", b",10.0,-11.0,1\n"),
            valid.replace(b",10.0,11.0,1\n", b",10.0,Infinity,1\n"),
            valid.replace(b"2009-01-04 23:59:59", b"not-a-timestamp       "),
            valid.replace(b"1/4/09,2009-01-04", b"1/8/09,2009-01-04"),
        )
        for document in cases:
            with self.subTest(document=document):
                with self.assertRaises(RuntimeError):
                    self.hourly.build_daily_price_metadata(document)

    def test_dca_hourly_job_reads_new_staged_price_snapshot(self):
        run_dir = self.make_run("1h-dca-source")
        staged_price = run_dir / "files" / "assets" / "daily_price.csv"
        staged_price.parent.mkdir(parents=True, exist_ok=True)
        staged_price.write_text("new price snapshot\n", encoding="utf-8")
        dca_job = next(job for job in self.hourly.WEBAPP_SCRIPT_JOBS
                       if job["script"].name == "dca_cost_basis_webapp_data_update.py")
        observed = []

        def capture_run(_script, env):
            observed.append(env["DCA_COST_BASIS_PRICE_CSV"])
            return False

        with patch.object(self.hourly, "WEBAPP_SCRIPT_JOBS", [dca_job]), \
             patch.object(self.hourly, "run_script", side_effect=capture_run):
            self.hourly.phase_webapp_data(run_dir)
            staged_price.unlink()
            self.hourly.phase_webapp_data(run_dir)

        self.assertEqual(observed, [
            str(staged_price),
            str(ROOT / "assets" / "daily_price.csv"),
        ])

    def test_all_preview_publication_markers_apply_after_their_payloads(self):
        expected = {
            Path("assets/daily_price_metadata.json"),
            Path("webapps/bip110_signaling/webapp_data/bip110_metadata.json"),
            Path("webapps/bitcoin_dominance/webapp_data/published_generation.json"),
            Path("webapps/casascius_explorer/assets/right_panel_data.js"),
            Path("webapps/dca_comparison/webapp_data/published_generation.json"),
            Path("webapps/dca_cost_basis/webapp_data/dca_cost_basis_metadata.json"),
            Path("webapps/issuance_rate/webapp_data/published_generation.json"),
            Path("webapps/node_count/webapp_data/published_generation.json"),
            Path("webapps/quantum_exposure/webapp_data/published_generation.json"),
        }
        self.assertTrue(
            expected.issubset(self.deploy.STAGED_PUBLICATION_MARKERS),
            expected.difference(self.deploy.STAGED_PUBLICATION_MARKERS),
        )

    def test_comparison_preview_uses_same_run_price_and_fx_inputs(self):
        jobs = self.hourly.WEBAPP_SCRIPT_JOBS
        uoa_job = next(job for job in jobs if job["script"].name == "uoa_webapp_data_update.py")
        comparison_job = next(job for job in jobs if job["script"].name == "comparison_webapp_data_update.py")
        self.assertLess(jobs.index(uoa_job), jobs.index(comparison_job))
        producer = load_module("wsb_comparison_producer", comparison_job["script"])
        run_dir = self.make_run("1h-comparison-inputs")
        price = run_dir / "files/assets/daily_price.csv"
        price.parent.mkdir(parents=True)
        price.write_text("date,price\n10/17/26,100000\n")
        observed = []

        def generate(script, env):
            if script == uoa_job["script"]:
                output = Path(env["UOA_WEBAPP_DATA_DIR"])
                output.mkdir(parents=True)
                (output / "daily_fx_rates.csv").write_text("date,xauusd\n2026-10-17,4000\n")
            else:
                observed.append((env["DCA_COMPARISON_PRICE_CSV"], env["DCA_COMPARISON_FX_CSV"]))
                with patch.dict(os.environ, env):
                    _, rows, _ = producer.write_dca_preview_csv(Path(env["DCA_COMPARISON_WEBAPP_DATA_DIR"]))
                self.assertEqual(rows, [{"date": "2026-10-17", "BTC": "100000", "XAU": "4000"}])
            return True

        with patch.object(self.hourly, "WEBAPP_SCRIPT_JOBS", [uoa_job, comparison_job]), \
             patch.object(self.hourly, "run_script", side_effect=generate):
            self.hourly.phase_webapp_data(run_dir)
        self.assertEqual(observed, [(str(price), str(run_dir / "files/webapps/uoa/webapp_data/daily_fx_rates.csv"))])

    def test_comparison_falls_back_per_input_when_no_replacement_is_staged(self):
        job = next(job for job in self.hourly.WEBAPP_SCRIPT_JOBS
                   if job["script"].name == "comparison_webapp_data_update.py")
        run_dir = self.make_run("1h-comparison-fallback")
        fx = run_dir / "files/webapps/uoa/webapp_data/daily_fx_rates.csv"
        fx.parent.mkdir(parents=True)
        fx.write_text("date,xauusd\n2026-10-17,4000\n")
        with patch.object(self.hourly, "WEBAPP_SCRIPT_JOBS", [job]), \
             patch.object(self.hourly, "run_script", return_value=False) as generate:
            self.hourly.phase_webapp_data(run_dir)
        env = generate.call_args.kwargs["env"]
        self.assertEqual(env["DCA_COMPARISON_PRICE_CSV"], str(ROOT / "assets/daily_price.csv"))
        self.assertEqual(env["DCA_COMPARISON_FX_CSV"], str(fx))


if __name__ == "__main__":
    unittest.main()

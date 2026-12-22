#!/usr/bin/env python3
"""Exercise the onchain Casascius workspace without running its database updater."""

import csv
import hashlib
import importlib.util
import types
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "webapps/casascius_explorer"
sys.path.insert(0, str(ROOT))

from scripts import sync_main_data_to_dev as syncer


class CasasciusWorkspaceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Import helpers with an isolated environment path so no operator .env
        # is read. The runner's main() is never invoked.
        with tempfile.TemporaryDirectory(prefix="wsb-onchain-import-") as temporary:
            spec = importlib.util.spec_from_file_location(
                "onchain_workspace_test", ROOT / "scripts/automation/_run_onchain.py"
            )
            cls.onchain = importlib.util.module_from_spec(spec)
            with patch.dict(os.environ, {"ANIMATIONS_ENV_FILE": str(Path(temporary) / ".env")}):
                with patch.dict(sys.modules, {"dotenv": types.SimpleNamespace(load_dotenv=lambda **_: None)}):
                    spec.loader.exec_module(cls.onchain)

    def test_restart_spends_and_reorg_at_same_height(self):
        spec = importlib.util.spec_from_file_location(
            "casascius_fixture", APP / "scripts/casascius_explorer_webapp_data_update.py"
        )
        tracker = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tracker)
        with tempfile.TemporaryDirectory() as td:
            data = Path(td) / "data.csv"
            state = Path(td) / "state.json"
            data.write_text("Address,Status,Balance,Year,Create Block,Create Time,Redeem Block,Redeem Time\n"
                            "coin,Active,1.00000000,2013,1,123,,\n")
            state.write_text(json.dumps(dict(last_checked_height=100, last_checked_block_time=1000)))
            original = data.read_bytes()
            windows = []
            def addresses(env, rows, start, end, folder):
                windows.append((start, end))
                return (["coin"] if start < 260 <= end else []), []
            def updates(env, affected, *args):
                return {"coin": dict(current_balance_sats="0", redeem_block="260", redeem_time="2600")} if affected else {}
            args = ["updater", "--csv", str(data), "--state", str(state), "--skip-right-panel"]
            with (
                patch.object(sys, "argv", args),
                patch.dict(os.environ, {"CASASCIUS_EXPECTED_TIP": "1108:"+"b"*64}),
                patch.object(tracker, "read_env", return_value={}),
                patch.object(tracker, "read_graded_years", return_value={}),
                patch.object(tracker, "fetch_tip", return_value=1108),
                patch.object(tracker, "header", side_effect=lambda env,h: (("b" if h==1108 else "a")*64, h*10)) as header,
                patch.object(tracker, "fetch_affected_addresses", side_effect=addresses) as affected,
                patch.object(tracker, "fetch_recomputed_rows", side_effect=updates),
            ):
                with patch.object(tracker, "fetch_affected_addresses", return_value=([],["missing"])):
                    with self.assertRaises(RuntimeError):
                        tracker.main()
                self.assertEqual(json.loads(state.read_text())["last_checked_height"],100)
                self.assertEqual(data.read_bytes(), original)
                tracker.main()
                self.assertEqual(windows, [(n, n+144) for n in range(100, 1108, 144)])
                self.assertIn("Redeemed", data.read_text())
                saved = state.read_bytes()
                tracker.main()
                self.assertEqual(state.read_bytes(), saved)
                self.assertEqual(len(windows),7)
                header.side_effect = lambda env,h: (("c" if h==1108 else "a")*64, h*10)
                os.environ["CASASCIUS_EXPECTED_TIP"] = "1108:"+"c"*64
                affected.side_effect = None
                affected.return_value = ([], [])
                tracker.main()
                self.assertEqual(data.read_bytes(), original)
                self.assertEqual(json.loads(state.read_text())["last_checked_hash"],"c"*64)

    def test_unclassified_rows_contribute_to_overall_publication_totals(self):
        spec = importlib.util.spec_from_file_location(
            "casascius_panel_test", APP / "scripts/generate_right_panel_data.py"
        )
        generator = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(generator)
        coin = generator.read_coins()[0]
        tracker = (
            "Address,Type,Status,Value,Create Block,Create Time,Redeem Block,Redeem Time\n"
            "known,known-type,Active,1,100,1000,,\n"
            "unknown-redeemed,,Redeemed,1,101,1001,200,2000\n"
            "unknown-active,new-type,Active,1,102,1002,,\n"
            "unknown-unfunded,,Unfunded,0,,,,\n"
            "unknown-unloaded,,Unloaded,0,,,,\n"
        ).encode()
        with tempfile.TemporaryDirectory(prefix="wsb-panel-unclassified-") as temporary:
            root = Path(temporary)
            csv_path, output_path = root / "tracker.csv", root / "panel.js"
            csv_path.write_bytes(tracker)
            with (
                patch.object(generator, "ROOT", root),
                patch.object(generator, "TRACKER_CSV", csv_path),
                patch.object(generator, "OUT_JS", output_path),
                patch.object(generator, "read_coins", return_value=[coin]),
                patch.object(generator, "read_tracker_type_slugs", return_value={"known-type": coin["slug"]}),
            ):
                generator.main()
            output = output_path.read_bytes()
            payload = syncer.parse_casascius_right_panel_blob(output)
            overall = payload["items"][payload["allKey"]]
            self.assertEqual(
                {key: overall[key] for key in ("active", "redeemed", "unfunded", "minted", "lastBlock", "lastTime")},
                {"active": 2, "redeemed": 1, "unfunded": 2, "minted": 3, "lastBlock": 200, "lastTime": 2000},
            )
            self.assertEqual(payload["items"][coin["slug"]]["active"], 1)
            self.assertEqual(payload["items"][coin["slug"]]["redeemed"], 0)
            self.assertEqual(output, syncer.build_casascius_right_panel_marker(tracker, output))

    def test_minimal_workspace_generates_coherent_staged_right_panel(self):
        with tempfile.TemporaryDirectory(prefix="wsb-casascius-workspace-") as temporary:
            root = Path(temporary)
            source = root / "repo/webapps/casascius_explorer"
            source.mkdir(parents=True)
            for name in self.onchain.CASASCIUS_WORKSPACE_REQUIRED_FILES:
                destination = source / name
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(APP / name, destination)
            optional = {
                "data/casascius_graded.csv": "Address,Year\n",
                "data/casascius_explorer_update_state.json": '{"last_checked_height":0}\n',
            }
            for name, content in optional.items():
                (source / name).write_text(content)
            for name in (
                "gradings/large.png",
                "coins_and_bars/large.png",
                "preview_assets/large.png",
                "assets/items/legacy.js",
                "assets/all_front.png",
            ):
                path = source / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"static asset must not be copied")

            run_dir = root / "run"
            workspace = run_dir / "tmp_webapps/casascius_explorer_workspace"
            workspace.mkdir(parents=True)
            (workspace / "stale.txt").write_text("old workspace")

            def generate_only(script_path, env=None):
                self.assertEqual(script_path, workspace / "scripts/casascius_explorer_webapp_data_update.py")
                self.assertEqual(env["CASASCIUS_EXPLORER_ENV_FILE"], str(self.onchain.ENV_PATH))
                self.assertFalse((workspace / "stale.txt").exists())
                self.assertFalse((workspace / "gradings").exists())
                self.assertFalse((workspace / "coins_and_bars").exists())
                self.assertFalse((workspace / "preview_assets").exists())
                self.assertFalse((workspace / "assets/items").exists())
                self.assertFalse((workspace / "assets/all_front.png").exists())
                for name, content in optional.items():
                    self.assertEqual((workspace / name).read_text(), content)
                self.assertEqual(env["CASASCIUS_EXPECTED_TIP"], "10:"+"a"*64)
                (workspace / "data/casascius_explorer_update_state.json").write_text(
                    json.dumps(dict(last_checked_height=10, last_checked_hash="a"*64,
                                    tracker_sha256=hashlib.sha256((workspace / "data/casascius_explorer.csv").read_bytes()).hexdigest())))
                # This generator only reads local data. The actual updater is
                # deliberately replaced so the test cannot connect to Postgres.
                result = subprocess.run(
                    [sys.executable, str(workspace / "scripts/generate_right_panel_data.py")],
                    cwd=workspace,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                return True

            deploy_files = [
                source / "data/casascius_explorer.csv",
                source / "data/casascius_explorer_update_state.json",
                source / "assets/right_panel_data.js",
            ]
            with (
                patch.object(self.onchain, "REPO_DIR", root / "repo"),
                patch.object(self.onchain, "CASASCIUS_WEBAPP_DIR", source),
                patch.object(self.onchain, "CASASCIUS_DEPLOY_FILES", deploy_files),
                patch.object(self.onchain, "run_script", side_effect=generate_only) as updater,
            ):
                self.assertTrue(self.onchain.phase_casascius_data(run_dir, 10, "a"*64))
                updater.assert_called_once()

            staged = run_dir / "preparing/webapps/casascius_explorer/assets/right_panel_data.js"
            output = staged.read_text()
            self.assertEqual(output, (workspace / "assets/right_panel_data.js").read_text())
            self.assertFalse((source / "assets/right_panel_data.js").exists())
            prefix = "window.CASASCIUS_RIGHT_PANEL_DATA = "
            self.assertTrue(output.startswith(prefix))
            payload = json.loads(output[len(prefix):].strip().removesuffix(";"))
            tracker = (workspace / "data/casascius_explorer.csv").read_bytes()
            self.assertEqual(tracker, (APP / "data/casascius_explorer.csv").read_bytes())
            rows = list(csv.DictReader(io.StringIO(tracker.decode())))
            publication = payload["publication"]
            self.assertEqual(publication["tracker"]["sha256"], hashlib.sha256(tracker).hexdigest())
            self.assertEqual(publication["tracker"]["rows"], len(rows))
            self.assertEqual(publication["rightPanelItems"], len(payload["items"]))
            self.assertEqual(staged.read_bytes(), syncer.build_casascius_right_panel_marker(tracker, staged.read_bytes()))
            self.assertIn(payload["allKey"], payload["items"])
            self.assertGreater(len(payload["items"]), 1)

    def test_optional_inputs_can_be_absent_and_required_inputs_cannot(self):
        with tempfile.TemporaryDirectory(prefix="wsb-casascius-inputs-") as temporary:
            root = Path(temporary)
            source = root / "source"
            workspace = root / "workspace"
            for name in self.onchain.CASASCIUS_WORKSPACE_REQUIRED_FILES:
                path = source / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("required fixture")
            self.onchain.prepare_casascius_workspace(source, workspace)
            for name in self.onchain.CASASCIUS_WORKSPACE_OPTIONAL_FILES:
                self.assertFalse((workspace / name).exists())
            (source / "data/casascius_explorer.csv").unlink()
            with self.assertRaises(FileNotFoundError):
                self.onchain.prepare_casascius_workspace(source, workspace)


if __name__ == "__main__":
    unittest.main()

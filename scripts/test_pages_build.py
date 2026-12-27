#!/usr/bin/env python3
"""Check dashboard scaffolding and Pages packaging without production data."""

from pathlib import Path
import json
import hashlib
import shutil
import struct
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class PagesBuildTest(unittest.TestCase):
    def test_default_build_captures_posters_and_propagates_capture_failure(self):
        with tempfile.TemporaryDirectory(prefix="wsb-pages-capture-") as temporary:
            root = Path(temporary)
            (root / "scripts").mkdir()
            (root / "assets/card_fallbacks").mkdir(parents=True)
            source_poster = root / "assets/card_fallbacks/example.png"
            source_poster.write_text("old source image")
            shutil.copy2(ROOT / "scripts/build_pages_dist.sh", root / "scripts")
            capture = root / "scripts/capture_card_fallbacks.py"
            capture.write_text(
                "import pathlib, sys\n"
                "assert sys.argv[1] == '--dist'\n"
                "dist = pathlib.Path(sys.argv[2])\n"
                "assert (dist / 'assets/card_fallbacks/example.png').read_text() == 'old source image'\n"
                "(dist / 'assets/card_fallbacks/example.png').write_text('fresh capture')\n"
            )
            command = ["bash", str(root / "scripts/build_pages_dist.sh")]
            result = subprocess.run(command, cwd=root, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual((root / "dist/assets/card_fallbacks/example.png").read_text(), "fresh capture")
            self.assertEqual(source_poster.read_text(), "old source image")
            capture.write_text("raise SystemExit('Preview reported unavailable')\n")
            result = subprocess.run(command, cwd=root, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Preview reported unavailable", result.stderr)
            self.assertNotIn("Built ", result.stdout)

    def test_quantum_legacy_rollback_prunes_retained_v2_archives_without_changing_marker(self):
        if __package__:
            from .test_quantum_immutable_generation import publication, seed, seed_archive_summaries, publish_legacy_fixture
        else:
            from test_quantum_immutable_generation import publication, seed, seed_archive_summaries, publish_legacy_fixture
        with tempfile.TemporaryDirectory(prefix='wsb-pages-quantum-rollback-') as temporary:
            root = Path(temporary)
            (root / 'scripts').mkdir()
            shutil.copy2(ROOT / 'scripts/build_pages_dist.sh', root / 'scripts')
            pipeline = root / 'webapps/quantum_exposure/pipeline'
            pipeline.mkdir(parents=True)
            for filename in ('immutable_generation.py', 'publish_generation.py', 'quantum_archive_summaries.py'):
                shutil.copy2(ROOT / 'webapps/quantum_exposure/pipeline' / filename, pipeline / filename)
            data = pipeline.parent / 'webapp_data'
            data.mkdir()
            seed(data, 1000)
            seed_archive_summaries(data)
            legacy_marker = publish_legacy_fixture(data).encode()
            legacy_files = {name: (data / name).read_bytes() for name in
                            ('latest_snapshot.txt', 'snapshots_index.csv', 'historical_eco.csv',
                             '1000/dashboard_pubkeys_ge_1btc.csv')}
            metadata = seed(data, 2000)
            future = json.loads(publication.publish_immutable_generation(data, metadata=metadata,
                reason='later fixture', generation_id='later-run', include_archives=True))
            for name, payload in legacy_files.items():
                (data / name).write_bytes(payload)
            for marker_present in (True, False):
                with self.subTest(marker_present=marker_present):
                    pointer = data / 'published_generation.json'
                    if marker_present:
                        pointer.write_bytes(legacy_marker)
                    else:
                        pointer.unlink()
                    original = {path.relative_to(data): publication.file_sha256(path)
                                for path in data.rglob('*') if path.is_file()}
                    result = subprocess.run(['bash', str(root / 'scripts/build_pages_dist.sh'), '--skip-card-fallbacks'], cwd=root,
                                            capture_output=True, text=True)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    output = root / 'dist/webapps/quantum_exposure/webapp_data'
                    if marker_present:
                        self.assertEqual((output / 'published_generation.json').read_bytes(), legacy_marker)
                    else:
                        self.assertFalse((output / 'published_generation.json').exists())
                    self.assertEqual((output / '1000/dashboard_pubkeys_ge_1btc.csv').read_bytes(),
                                     legacy_files['1000/dashboard_pubkeys_ge_1btc.csv'])
                    self.assertFalse((output / '2000/dashboard_pubkeys_ge_1btc.csv').exists())
                    self.assertFalse((output / 'historical_archive_summaries.csv').exists())
                    self.assertFalse((output / 'archive_summary_sources').exists())
                    self.assertFalse((output / '.archive_summary_provenance.json').exists())
                    retained = json.loads((output / 'generations/later-run/manifest.json').read_text())
                    publication.validate_immutable_generation(output, retained)
                    self.assertFalse(retained['capabilities']['archive_summaries'])
                    self.assertFalse(retained['capabilities']['current_full'])
                    for logical, artifact in future['artifacts'].items():
                        if 'archive_summar' in logical:
                            self.assertNotIn(logical, retained['artifacts'])
                            self.assertFalse((output / artifact['path']).exists())
                    self.assertEqual(original, {path.relative_to(data): publication.file_sha256(path)
                                                for path in data.rglob('*') if path.is_file()})

    def test_quantum_v2_build_keeps_verified_runtime_and_prunes_manifest_capabilities(self):
        # Exercise the actual shell build as well as the pure pruning helper.
        if __package__:
            from .test_quantum_immutable_generation import publication, seed, seed_archive_summaries
        else:
            from test_quantum_immutable_generation import publication, seed, seed_archive_summaries
        from quantum_runtime import runtime_dependency_copies
        with tempfile.TemporaryDirectory(prefix="wsb-pages-quantum-v2-") as temporary:
            root = Path(temporary)
            (root / "scripts").mkdir()
            shutil.copy2(ROOT / "scripts/build_pages_dist.sh", root / "scripts")
            pipeline = root / "webapps/quantum_exposure/pipeline"
            pipeline.mkdir(parents=True)
            for filename in ("immutable_generation.py", "publish_generation.py", "quantum_archive_summaries.py"):
                shutil.copy2(ROOT / "webapps/quantum_exposure/pipeline" / filename, pipeline / filename)
            for source, target in runtime_dependency_copies(ROOT / "webapps/quantum_exposure", root):
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
            for filename in ("preview.html", "preview_app.js", "standalone_app.js"):
                shutil.copy2(ROOT / "webapps/quantum_exposure" / filename, pipeline.parent / filename)
            shutil.copy2(ROOT / "webapps/shared/preview_shared.js", root / "webapps/shared/preview_shared.js")
            data = pipeline.parent / "webapp_data"
            data.mkdir()
            seed(data, 500)
            (data / "archived").mkdir()
            (data / "500").rename(data / "archived/500")
            metadata = seed(data, 1000)
            seed_archive_summaries(data, heights=(100, 200))
            publication.publish_immutable_generation(data, metadata=metadata, reason="fixture",
                                                       generation_id="first", include_archives=True)
            metadata = seed(data, 2000)
            publication.publish_immutable_generation(data, metadata=metadata, reason="fixture",
                                                       generation_id="second", include_archives=True)
            original = {path.relative_to(data): publication.file_sha256(path)
                        for path in data.rglob("*") if path.is_file()}
            result = subprocess.run(["bash", str(root / "scripts/build_pages_dist.sh"), "--skip-card-fallbacks"], cwd=root,
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            dist = root / "dist"
            output = dist / "webapps/quantum_exposure/webapp_data"
            marker = json.loads((output / "published_generation.json").read_text())
            publication.validate_immutable_generation(output, marker)
            self.assertFalse(marker["capabilities"]["archives"])
            self.assertFalse(marker["capabilities"]["archive_summaries"])
            self.assertNotIn('archive_summaries', marker['metadata'])
            self.assertFalse((output / 'historical_archive_summaries.csv').exists())
            self.assertFalse((output / 'archive_summary_sources').exists())
            self.assertTrue(marker["capabilities"]["current_full"])
            for height in ('1000','2000'):
                self.assertIn(f'{height}/dashboard_script_corrections.csv',marker['artifacts'])
                self.assertTrue((output/height/'dashboard_script_corrections.csv').is_file())
            self.assertNotIn("500", marker["metadata"]["methodology_by_snapshot"])
            self.assertEqual([path.parent.name for path in output.glob("*/dashboard_pubkeys_ge_1btc.csv")], ["2000"])
            self.assertFalse((output / "archived").exists())
            for manifest in output.glob("generations/*/manifest.json"):
                previous = json.loads(manifest.read_text())
                publication.validate_immutable_generation(output, previous)
                self.assertFalse(any(name.startswith("archived/") for name in previous["artifacts"]))
                self.assertFalse(any('archive_summar' in name for name in previous['artifacts']))
            for source, target in runtime_dependency_copies(ROOT / "webapps/quantum_exposure", dist):
                self.assertEqual(publication.file_sha256(source), publication.file_sha256(target))
            for filename in ("preview.html", "preview_app.js", "standalone_app.js"):
                self.assertEqual((dist / "webapps/quantum_exposure" / filename).read_bytes(),
                                 (ROOT / "webapps/quantum_exposure" / filename).read_bytes())
            self.assertTrue((dist / "webapps/shared/preview_shared.js").is_file())
            self.assertFalse((dist / "webapps/quantum_exposure/pipeline").exists())
            self.assertEqual(original, {path.relative_to(data): publication.file_sha256(path)
                                       for path in data.rglob("*") if path.is_file()})

    def test_generated_dashboard_passes_contract_and_requires_action_wiring(self):
        with tempfile.TemporaryDirectory(prefix="wsb-dashboard-scaffold-") as temporary:
            root = Path(temporary)
            generated = subprocess.run(
                ["bash", str(ROOT / "scripts/create_dashboard.sh"), "example", "Example Dashboard"],
                cwd=root,
                capture_output=True,
                text=True,
            )
            self.assertEqual(generated.returncode, 0, generated.stdout + generated.stderr)
            check = ["bash", str(ROOT / "scripts/check_dashboard_contract.sh"), "webapps/example"]
            valid = subprocess.run(check, cwd=root, capture_output=True, text=True)
            self.assertEqual(valid.returncode, 0, valid.stdout + valid.stderr)

            app = root / "webapps/example/dashboard_app.js"
            app.write_text(app.read_text().replace("initDashboardRuntime", "missingRuntime"))
            invalid = subprocess.run(check, cwd=root, capture_output=True, text=True)
            self.assertNotEqual(invalid.returncode, 0)
            self.assertIn("copy link buttons must use", invalid.stderr)

    def test_runtime_manifest_and_data_pruning(self):
        with tempfile.TemporaryDirectory(prefix="wsb-pages-build-") as temporary:
            root = Path(temporary)
            (root / "scripts").mkdir()
            shutil.copy2(ROOT / "scripts/build_pages_dist.sh", root / "scripts")
            shutil.copy2(ROOT / "scripts/build_eoe_live_reference.py", root / "scripts")
            shutil.copy2(ROOT / "scripts/build_target_hashes.py", root / "scripts")

            fixtures = {
                "index.html": "<!doctype html><title>Fixture</title>",
                "assets/top_kpis.json": "{}",
                "assets/card_fallbacks/eoe_growth.png": "EOE preview fixture",
                "assets/qr_lightning.png": "current Lightning QR fixture",
                "eoe_growth.html": '<script src="webapps/eoe_growth/standalone_bootstrap.js"></script>',
                "webapps/eoe_growth/eoe_growth_model.js": "window.WSBEOEGrowthModel = {};",
                "target_and_block_hashes.html": '<script src="webapps/target_and_block_hashes/standalone_bootstrap.js"></script>',
                "webapps/target_and_block_hashes/target_hashes_model.js": "window.WSBTargetHashesModel = {};",
                "webapps/target_and_block_hashes/target_hashes_chart.js": "window.WSBTargetHashesChart = {};",
                "webapps/eoe_growth/eoe_growth_live.js": "window.WSBEOEGrowthLive = {};",
                "webapps/mined_supply_price/mined_supply_live.js": "window.WSBMinedSupplyLive = {};",
                "webapps/issuance_rate/issuance_live.js": "window.WSBIssuanceLive = {};",
                "webapps/eoe_growth/eoe_growth_charts.js": "window.WSBEOEGrowthCharts = {};",
                "webapps/eoe_growth/eoe_growth_export.js": "window.WSBEOEGrowthExport = {};",
                "webapps/dca_cost_basis/dca_cost_basis_export.js": "window.WSBDCACostBasisExport = {};",
                "webapps/eoe_growth/standalone_bootstrap.js": "window.eoeGrowthShell = true;",
                "moving_average.html": '<script src="webapps/moving_average/standalone_bootstrap.js"></script>',
                "webapps/moving_average/moving_average_model.js": "window.WSBMovingAverageModel = {};",
                "webapps/moving_average/moving_average_charts.js": "window.WSBMovingAverageCharts = {};",
                "webapps/moving_average/moving_average_export.js": "window.WSBMovingAverageExport = {};",
                "webapps/shared/dashboard_export_branding.js": "window.WSBDashboardExportBranding = {};",
                "webapps/shared/dashboard_mp4.js": "window.WSBDashboardMP4 = {};",
                "webapps/shared/export_assets/bitcoin-wordmark.jpg": "logo fixture",
                "webapps/shared/export_assets/wicked-apple.png": "creator fixture",
                "webapps/shared/export_assets/DejaVuSans.ttf": "font fixture",
                "webapps/shared/export_assets/DejaVuSans-Bold.ttf": "bold font fixture",
                "webapps/shared/export_assets/DejaVuSansMono.ttf": "hash font fixture",
                "webapps/shared/export_assets/DejaVuSerif.ttf": "ATH heading font fixture",
                "webapps/shared/export_assets/IBMPlexMono-Medium.ttf": "footer font fixture",
                "webapps/shared/export_assets/LICENSE_DEJAVU": "DejaVu license fixture",
                "webapps/shared/export_assets/LICENSE_IBM_PLEX": "IBM Plex license fixture",
                "webapps/shared/export_assets/README.md": "export asset provenance fixture",
                "webapps/moving_average/standalone_bootstrap.js": "window.movingAverageShell = true;",
                "webapps/shared/dashboard_share.js": "window.WSBDashboardShare = {};",
                "webapps/shared/bitcoin_chain_tip.js": "window.WSBBitcoinChainTip = {};",
                "assets/block_data_0_99999.csv": "block_height,timestamp,block_hash,difficulty,target\n" +
                    f"0,1231027200,{'0' * 63}1,1,{'0' * 8}ffff{'0' * 52}\n" +
                    f"1,1231027500,{'0' * 63}2,1,{'0' * 8}ffff{'0' * 52}\n",
                "assets/btcusd_10m_prices.csv": "timestamp,price,price_height\n1231027200,1.5,0\n1231027800,2.5,1\n",
                "webapps/node_count/node_live.js": "// node estimates",
                "webapps/uoa/rank_live.js": "// currency ranks",
                "webapps/shared/live_snapshot.js": "// reconnect",
                "webapps/example/dashboard.html": (
                    '<script src="dashboard_manifest.js"></script>'
                    '<script src="dashboard_app.js"></script>'
                ),
                "webapps/example/dashboard_manifest.js": (
                    'window.WSBDashboardManifest = {slug: "example"};'
                ),
                "webapps/example/v3_transport.js": "// pilot transport",
                "webapps/example/dashboard_app.js": (
                    'document.title = window.WSBDashboardManifest.slug;'
                ),
                "webapps/example/webapp_data/series.csv": "value\n1\n",
                "webapps/example/webapp_data/__pycache__/helper.pyc": "cache",
                "webapps/example/webapp_data/helper.py": "pipeline helper",
                "webapps/example/pipeline/update.py": "pipeline",
                "webapps/bip110_signaling/webapp_data/miner_attributions.json": "{}",
                "webapps/bip110_signaling/webapp_data/segwit_miners.json": "{}",
                "webapps/casascius_explorer/assets/items/legacy.js": "legacy image",
                "webapps/casascius_explorer/assets/all_front.png": "runtime image",
                "webapps/quantum_exposure/webapp_data/snapshots_index.csv": (
                    "snapshot_blockheight,snapshot_time\n200,2\n100,1\n"
                ),
                "webapps/quantum_exposure/webapp_data/archived_index.csv": (
                    "snapshot_blockheight,snapshot_time\n50,0\n"
                ),
                "webapps/quantum_exposure/webapp_data/historical_archive_summaries.csv": "unsealed archive summary",
                "webapps/quantum_exposure/webapp_data/.archive_summary_provenance.json": "unsealed provenance",
                "webapps/quantum_exposure/webapp_data/archive_summary_sources/original.csv": "unsealed evidence",
                "webapps/quantum_exposure/webapp_data/historical_archived.csv": (
                    "snapshot,balance_filter\n50,all\n"
                ),
                "webapps/quantum_exposure/webapp_data/archived/50/data.csv": "archive",
                "webapps/quantum_exposure/webapp_data/local_labels/private.csv": "enrichment",
                "webapps/quantum_exposure/webapp_data/200/dashboard_pubkeys_ge_1btc.csv": "current full rows",
                "webapps/quantum_exposure/webapp_data/100/dashboard_pubkeys_ge_1btc.csv": "old full rows",
                "webapps/quantum_exposure/webapp_data/100/dashboard_pubkeys_ge_1btc_top100.csv": "old compact rows",
            }
            for name, content in fixtures.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content)

            result = subprocess.run(
                ["bash", str(root / "scripts/build_pages_dist.sh"), "--skip-card-fallbacks"],
                cwd=root,
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            dist = root / "dist"

            kept = (
                "index.html",
                "eoe_growth.html",
                "target_and_block_hashes.html",
                "webapps/target_and_block_hashes/target_hashes_model.js",
                "webapps/target_and_block_hashes/target_hashes_chart.js",
                "webapps/eoe_growth/eoe_growth_model.js",
                "webapps/eoe_growth/eoe_growth_live.js",
                "webapps/mined_supply_price/mined_supply_live.js",
                "webapps/issuance_rate/issuance_live.js",
                "webapps/eoe_growth/eoe_growth_charts.js",
                "webapps/eoe_growth/eoe_growth_export.js",
                "webapps/dca_cost_basis/dca_cost_basis_export.js",
                "webapps/eoe_growth/standalone_bootstrap.js",
                "moving_average.html",
                "webapps/moving_average/moving_average_model.js",
                "webapps/moving_average/moving_average_charts.js",
                "webapps/moving_average/moving_average_export.js",
                "webapps/shared/dashboard_export_branding.js",
                "webapps/shared/dashboard_mp4.js",
                "webapps/shared/export_assets/bitcoin-wordmark.jpg",
                "webapps/shared/export_assets/wicked-apple.png",
                "webapps/shared/export_assets/DejaVuSans.ttf",
                "webapps/shared/export_assets/DejaVuSans-Bold.ttf",
                "webapps/shared/export_assets/DejaVuSerif.ttf",
                "webapps/shared/export_assets/IBMPlexMono-Medium.ttf",
                "webapps/shared/export_assets/LICENSE_DEJAVU",
                "webapps/shared/export_assets/LICENSE_IBM_PLEX",
                "webapps/shared/export_assets/README.md",
                "webapps/moving_average/standalone_bootstrap.js",
                "assets/top_kpis.json",
                "assets/card_fallbacks/eoe_growth.png",
                "assets/qr_lightning.png",
                "webapps/shared/dashboard_share.js",
                "webapps/shared/bitcoin_chain_tip.js",
                "webapps/node_count/node_live.js",
                "webapps/uoa/rank_live.js",
                "webapps/shared/live_snapshot.js",
                "webapps/example/dashboard.html",
                "webapps/example/dashboard_manifest.js",
                "webapps/example/dashboard_app.js",
                "webapps/example/v3_transport.js",
                "webapps/example/webapp_data/series.csv",
                "webapps/bip110_signaling/webapp_data/miner_attributions.json",
                "webapps/casascius_explorer/assets/all_front.png",
                "webapps/quantum_exposure/webapp_data/200/dashboard_pubkeys_ge_1btc.csv",
                "webapps/quantum_exposure/webapp_data/100/dashboard_pubkeys_ge_1btc_top100.csv",
            )
            for name in kept:
                with self.subTest(kept=name):
                    self.assertTrue((dist / name).is_file(), name)
                    self.assertEqual((dist / name).read_text(), fixtures[name])

            reference = dist / "webapps/eoe_growth/webapp_data/reference"
            catalog = json.loads((reference / "manifest.json").read_text())
            self.assertEqual((catalog["first_height"], catalog["last_height"]), (0, 1))
            chunk = catalog["chunks"][0]
            payload = (reference / chunk["path"]).read_bytes()
            self.assertEqual(hashlib.sha256(payload).hexdigest(), chunk["sha256"])
            self.assertEqual(struct.unpack_from("<IId", payload, 16), (1231027500, 1231027200, 1.5))

            hashes = dist / "webapps/target_and_block_hashes/webapp_data"
            marker = json.loads((hashes / "manifest.json").read_text())
            self.assertEqual(marker['count'], 2)
            chunk = marker['chunks'][0]
            packed = (hashes / chunk['path']).read_bytes()
            self.assertEqual(hashlib.sha256(packed).hexdigest(), chunk['sha256'])
            self.assertEqual(struct.unpack_from('<I32s', packed, 36), (1231027500, bytes.fromhex('0' * 63 + '2')))

            pruned = (
                "assets/block_data_0_99999.csv",
                "assets/btcusd_10m_prices.csv",
                "webapps/example/pipeline",
                "webapps/example/webapp_data/__pycache__",
                "webapps/example/webapp_data/helper.py",
                "webapps/bip110_signaling/webapp_data/segwit_miners.json",
                "webapps/casascius_explorer/assets/items",
                "webapps/quantum_exposure/webapp_data/archived",
                "webapps/quantum_exposure/webapp_data/archive_summary_sources",
                "webapps/quantum_exposure/webapp_data/historical_archive_summaries.csv",
                "webapps/quantum_exposure/webapp_data/.archive_summary_provenance.json",
                "webapps/quantum_exposure/webapp_data/local_labels",
                "webapps/quantum_exposure/webapp_data/100/dashboard_pubkeys_ge_1btc.csv",
            )
            for name in pruned:
                with self.subTest(pruned=name):
                    self.assertFalse((dist / name).exists(), name)

            quantum = dist / "webapps/quantum_exposure/webapp_data"
            for name in ("archived_index.csv", "historical_archived.csv"):
                with self.subTest(archive_catalog=name):
                    self.assertEqual(len((quantum / name).read_text().splitlines()), 1)

            # Packaging must never rewrite the source data during pruning.
            for name, content in fixtures.items():
                with self.subTest(source=name):
                    self.assertEqual((root / name).read_text(), content)


if __name__ == "__main__":
    unittest.main()

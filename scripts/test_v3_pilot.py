"""Exercise the optional phase-two handoff with disposable paths only."""
import hashlib
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from scripts.automation import _v3_pilot as pilot


def digest(data):
    return hashlib.sha256(data).hexdigest()


class PilotTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.run = base / "run"
        self.repo = base / "repos/site"
        self.root = base / "onchain/quantum-v3/per-block"
        self.root.mkdir(mode=0o700, parents=True)
        self.target = self.run / "preparing" / pilot.DATA
        self.other = self.run / "preparing/issuance"
        self.other.parent.mkdir(parents=True)
        self.other.write_bytes(b"keep")
        self.tip = 1001
        self.block = "1"*64
        self.folder = self.root / self.block
        self.current = self.repo / pilot.DATA / pilot.MARKER
        self.current.parent.mkdir(parents=True)
        self.current.write_text('{"snapshot_blockheight":1000}')
        self.window = dict(start=time.time()-5, end=time.time()+200, base=1000, last=1006)
        self.manifest = dict(format=2, generation_id=f"v3-1001-{self.block[-16:]}-{'a'*12}",
                             metadata=dict(block_hash=self.block, label_version="chain-behavior-v1"),
                             snapshot_blockheight=1001, artifacts={})
        for key in pilot.CATALOG | {f"1001/{k}" for k in pilot.SUMMARY | {pilot.DETAIL}}:
            content = {"identity_groups.json": b'{"groups":{},"group_descriptions":{}}',
                       "latest_snapshot.txt": b"1001\n"}.get(key, key.encode())
            sha = digest(content)
            name = f"generations/objects/{sha[:2]}/{sha}{Path(key).suffix}"
            path = self.folder / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
            self.manifest["artifacts"][key] = dict(path=name, bytes=len(content), sha256=sha, rows=1)
        self.save()

    def save(self):
        (self.root / "window.json").write_text(json.dumps(self.window))
        raw = json.dumps(self.manifest).encode()
        (self.folder / pilot.MARKER).write_bytes(raw)
        receipt = dict(marker=digest(raw), previous=None, parent=digest(self.current.read_bytes()), rows=1)
        (self.folder / "ready.json").write_text(json.dumps(receipt))

    def stage(self):
        result = pilot.stage_pilot(self.repo, self.run, self.tip, self.block)
        self.assertEqual(self.other.read_bytes(), b"keep")
        self.assertEqual(self.target.exists(), result)
        return result

    def test_complete_generation(self):
        (self.folder / "unlisted").write_bytes(b"omit")
        self.assertTrue(self.stage())
        self.assertEqual(json.loads((self.target / pilot.MARKER).read_text()), self.manifest)
        self.assertFalse((self.target / "unlisted").exists())
        self.assertEqual(sum(f.is_file() for f in self.target.rglob("*")), 13)

    def test_compact_history_validates_parent_files_and_coverage(self):
        def put(key, raw):
            sha = digest(raw)
            obj = dict(bytes=len(raw), sha256=sha, path=pilot.wire.object_path(sha, Path(key).suffix))
            obj, payload = pilot.wire.encode(key, obj, raw, None, None)
            path = self.folder / obj["path"]
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(payload)
            self.manifest["artifacts"][key] = obj
            return path

        for n in (996, 1000):
            for name in pilot.SUMMARY:
                key = f"{n}/{name}"
                source = put(key, key.encode())
                installed = self.current.parent / self.manifest["artifacts"][key]["path"]
                installed.parent.mkdir(parents=True, exist_ok=True)
                installed.write_bytes(source.read_bytes())
        put("snapshots_index.csv", b"snapshot_blockheight\n1001\n1000\n996\n")
        raw = b"snapshot\n" + b"996\n"*160 + b"1000\n"*160 + b"1001\n"*160

        def prepare(history, grid):
            put("historical_eco.csv", grid)
            self.save()
            path = self.folder / "ready.json"
            receipt = json.loads(path.read_bytes())
            receipt.update(previous=1000, history=history)
            path.write_text(json.dumps(receipt))

        prepare([996, 1000], raw[:-5])
        self.assertFalse(self.stage())
        prepare([1000, 996], raw)
        self.assertFalse(self.stage())
        prepare([996, 1000], raw)
        installed.write_bytes(b"changed")
        self.assertFalse(self.stage())
        installed.write_bytes(source.read_bytes())
        self.manifest["history_step"] = 10000
        prepare([996, 1000], raw)
        self.assertFalse(self.stage())
        del self.manifest["history_step"]
        prepare([996, 1000], raw)
        self.assertTrue(self.stage())
        self.assertFalse((self.target / self.manifest["artifacts"][key]["path"]).exists())

    def test_refresh_preserves_previous_references(self):
        policy = pilot.retention
        parent = dict(self.manifest, retention=[[] for _ in range(policy.GRACE)])
        objects = self.manifest["artifacts"].copy()
        old = objects["snapshots_index.csv"]["path"]
        sha = digest(b"new index")
        objects["snapshots_index.csv"] = dict(sha256=sha, bytes=9, path=pilot.wire.object_path(sha, ".csv"))
        child = dict(parent, artifacts=objects)
        buckets = policy.refresh(parent, child)
        self.assertEqual(len(buckets), policy.GRACE)
        self.assertEqual(buckets[-1], [old])
        with self.assertRaises(ValueError):
            policy.refresh(parent, dict(child, snapshot_blockheight=1002))
        with self.assertRaises(ValueError):
            policy.refresh(parent, dict(child, metadata=dict(block_hash="a"*64)))

    def test_absent_and_expired(self):
        (self.root / "window.json").unlink()
        self.assertFalse(self.stage())
        for changes in (dict(end=time.time()-1), dict(last=1007), dict(start=time.time()+10),
                        dict(end=time.time()+7300), dict(base=1001)):
            with self.subTest(changes=changes), patch.dict(self.window, changes):
                self.save()
                self.assertFalse(self.stage())

    def test_bounded_checkpoint_window(self):
        self.window.update(mode="checkpoint-cycle", last=1024, end=time.time()+25000)
        self.save()
        self.assertTrue(pilot._enabled(self.root, 1001))
        self.assertTrue(pilot._enabled(self.root, 1024))
        self.assertFalse(pilot._enabled(self.root, 1025))
        self.assertFalse(self.stage())  # No verified retention ledger.
        for changes in (dict(end=time.time()+29000), dict(last=1025), dict(mode="other")):
            with self.subTest(changes=changes), patch.dict(self.window, changes):
                self.save()
                self.assertFalse(pilot._enabled(self.root, 1001))

    def test_retention_replays_and_pins_the_full_base(self):
        from scripts.automation import _v3_retention as policy
        def view(h):
            return dict(snapshot_blockheight=h, artifacts={"latest_snapshot.txt": {
                "sha256": digest(str(h).encode()), "path": pilot.wire.object_path(digest(str(h).encode()), ".txt")}})
        first = next(iter(policy.dependencies(view(1))))
        current = policy.bootstrap([view(n) for n in range(1, 14)], view(14))
        for h in range(15, 26):
            child = view(h)
            child["retention"], retired = policy.advance(current, child)
            self.assertFalse(retired)
            current = child
        child = view(26)
        self.assertEqual(policy.advance(current, child)[1], {first})
        child["artifacts"].update(view(1)["artifacts"])
        self.assertFalse(policy.advance(current, child)[1])
        obj = dict(encoding="rows1", wire_sha256="1"*64, path=pilot.wire.object_path("1"*64, ".rows.bin"),
                   checkpoint=dict(height=25, bytes=100, sha256="2"*64))
        child["artifacts"]["26/"+pilot.DETAIL] = obj
        cp = pilot.wire.checkpoint_path(obj["checkpoint"])
        current["retention"][0] = [cp]
        self.assertFalse(policy.advance(current, child)[1])
        current["retention"][0] = ["../x.csv"]
        with self.assertRaises(ValueError):
            policy.advance(current, child)

    def test_changed_parent_or_marker(self):
        self.current.write_text('{"snapshot_blockheight":999}')
        self.assertFalse(self.stage())
        self.save()
        (self.folder / pilot.MARKER).write_text("{}")
        self.assertFalse(self.stage())

    def test_wrong_branch_or_height(self):
        self.manifest["metadata"]["block_hash"] = "2"*64
        self.save()
        self.assertFalse(self.stage())
        self.tip = 1002
        self.assertFalse(self.stage())

    def test_corrupt_or_missing_object(self):
        item = self.manifest["artifacts"][f"1001/{pilot.DETAIL}"]
        file = self.folder / item["path"]
        file.write_bytes(b"wrong")
        self.assertFalse(self.stage())
        file.unlink()
        self.assertFalse(self.stage())
        file.symlink_to(self.current)
        self.assertFalse(self.stage())

    def test_unsafe_and_unexpected_paths(self):
        self.manifest["artifacts"]["latest_snapshot.txt"]["path"] = "../other.txt"
        self.save()
        self.assertFalse(self.stage())
        self.manifest["artifacts"]["extra"] = {}
        self.save()
        self.assertFalse(self.stage())

    def test_revoked_during_copy(self):
        with patch.object(pilot, "_enabled", side_effect=[True, False]):
            self.assertFalse(self.stage())

"""Offline host tests with disposable independent repositories and fake runners."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts.automation.host import wsb_publisher as host


class PublisherIsolation(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.site = self.root / "production"
        self.dev = self.root / "development"
        self.remote = self.root / "origin.git"
        self.state = self.root / "state"
        self.git(self.root, "init", "--bare", str(self.remote))
        self.git(self.root, "init", "-b", "main", str(self.dev))
        runner = self.dev / "scripts/automation"
        runner.mkdir(parents=True)
        for name in ("1h", "onchain"):
            (runner / f"_run_{name}.py").write_text(
                "from pathlib import Path\nimport os\n"
                "site = Path(os.environ['WSB_PUBLISHER_ROOT'])\n"
                "assert site == Path(__file__).resolve().parents[2]\n"
                f"(site.parent / '{name}.ran').write_text(str(site))\n")
        (self.dev / "dashboard.js").write_text("original")
        (self.dev / ".gitignore").write_text("ignored/\n")
        self.git(self.dev, "add", ".")
        self.git(self.dev, "commit", "-m", "fixture")
        self.git(self.dev, "push", str(self.remote), "main")
        self.git(self.root, "clone", "--branch", "main", str(self.remote), str(self.site))
        setup = patch.multiple(host, SITE=self.site, ORIGIN=str(self.remote), STATE=self.state,
                               ROOT=self.root, live_lock=lambda path: False)
        setup.start()
        self.addCleanup(setup.stop)

    def git(self, cwd, *args):
        return subprocess.check_output(["git", "-c", "commit.gpgsign=false",
            "-c", "user.name=Fixture", "-c", "user.email=fixture@example.com", *args],
            cwd=cwd, stderr=subprocess.DEVNULL)

    def test_edited_development_and_untracked_research_do_not_block_either_runner(self):
        for path in ("dashboard.js", "scripts/automation/_run_1h.py", "research/new.py"):
            file = self.dev / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(b"unfinished")
        self.git(self.dev, "add", "dashboard.js")
        before = self.git(self.dev, "status", "--porcelain")
        for source in ("1h", "onchain"):
            self.assertEqual(host.launch(source), 0)
            self.assertEqual((self.root / f"{source}.ran").read_text(), str(self.site))
        self.assertEqual(before, self.git(self.dev, "status", "--porcelain"))
        self.assertFalse(list(self.root.glob("wsb-recovery-*")))

    def test_preserves_index_local_edits_ignored_and_untracked_before_replacing(self):
        (self.site / "dashboard.js").write_text("index")
        self.git(self.site, "add", "dashboard.js")
        (self.site / "dashboard.js").write_text("working")
        (self.site / "ignored").mkdir()
        (self.site / "ignored/file").write_bytes(b"\x00\xff")
        (self.site / "new").write_text("untracked")
        (self.site / "scripts/automation/_run_1h.py").write_text("raise SystemExit(99)")
        self.assertEqual(host.launch("1h"), 0)
        saved, = self.root.glob("wsb-recovery-*/preserved")
        self.assertEqual(self.git(saved, "show", ":dashboard.js"), b"index")
        self.assertEqual((saved / "dashboard.js").read_text(), "working")
        self.assertEqual((saved / "new").read_text(), "untracked")
        self.assertEqual((saved / "ignored/file").read_bytes(), b"\x00\xff")
        self.assertTrue(host.current(self.site))
        self.assertEqual(host.launch("onchain"), 0)

    def test_clone_failure_keeps_work_and_recovers_without_new_block(self):
        (self.site / "new").write_text("recover")
        with patch.object(host, "ORIGIN", str(self.root / "absent")):
            with self.assertRaises(subprocess.CalledProcessError):
                host.launch("onchain")
        self.assertEqual((self.site / "new").read_text(), "recover")
        self.assertEqual(host.launch("onchain"), 0)

    def test_live_lock_and_interrupted_switch(self):
        with host.checkout():
            with self.assertRaises(host.Busy):
                with host.checkout(timeout=0):
                    self.fail("concurrent producer")
        self.site.rename(self.root / "saved")
        self.assertEqual(host.launch("1h"), 0)
        self.assertTrue(host.current(self.site))
        with patch.object(host, "live_lock", return_value=True):
            with self.assertRaises(host.Busy):
                host.launch("1h")

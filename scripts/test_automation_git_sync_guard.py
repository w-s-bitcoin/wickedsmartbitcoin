#!/usr/bin/env python3
"""Check producer preflight against rewritten automation commits in fixture repos."""

import importlib.util
import os
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
AUTOMATION_DIR = ROOT / "scripts" / "automation"
sys.path.insert(0, str(AUTOMATION_DIR))
from _git_sync_guard import can_stage_across_rewritten_data_tip, merge_rewritten_data_tip


def git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args], cwd=repo, check=True, capture_output=True, text=True,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
    )
    return result.stdout.strip()


def commit(repo: Path, message: str = "Update data") -> None:
    git(repo, "add", "--all")
    git(repo, "-c", "commit.gpgsign=false", "commit", "-m", message)


def load_runner(name: str, path: Path, env_path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {"dotenv": types.SimpleNamespace(load_dotenv=lambda **_: None)}), patch.dict(
        os.environ, {"ANIMATIONS_ENV_FILE": str(env_path)}
    ):
        spec.loader.exec_module(module)
    return module


class AutomationGitSyncGuardTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="wsb-git-sync-guard-")
        root = Path(self.temporary.name)
        self.remote = root / "remote.git"
        self.local = root / "local"
        self.peer = root / "peer"
        git(root, "init", "--bare", str(self.remote))
        git(root, "init", "-b", "main", str(self.local))
        for repo in (self.local,):
            git(repo, "config", "user.name", "Fixture")
            git(repo, "config", "user.email", "fixture@example.test")
        (self.local / "README.md").write_text("source\n")
        data = self.local / "assets" / "daily_price.csv"
        data.parent.mkdir(parents=True)
        data.write_text("base\n")
        (self.local / "assets" / "last_updated.txt").write_text("Last updated on October 07, 2026 at 14:00 UTC\n")
        commit(self.local, "Initial source")
        git(self.local, "remote", "add", "origin", str(self.remote))
        git(self.local, "push", "-u", "origin", "main")
        git(root, "clone", "-q", str(self.remote), str(self.peer))
        git(self.peer, "config", "user.name", "Fixture")
        git(self.peer, "config", "user.email", "fixture@example.test")
        git(self.peer, "checkout", "main")
        data.write_text("local publication\n")
        (self.local / "assets" / "last_updated.txt").write_text("Last updated on October 07, 2026 at 15:12 UTC\n")
        commit(self.local)
        (self.peer / "assets" / "daily_price.csv").write_text("remote publication\n")
        (self.peer / "assets" / "last_updated.txt").write_text("Last updated on October 07, 2026 at 15:01 UTC\n")
        commit(self.peer)
        git(self.peer, "push", "origin", "main")
        git(self.local, "fetch", "origin")

    def tearDown(self):
        self.temporary.cleanup()

    def test_both_producers_merge_rewritten_tip_and_preserve_newer_data(self):
        local_before = git(self.local, "rev-parse", "HEAD")
        remote_before = git(self.local, "rev-parse", "origin/main")
        self.assertTrue(can_stage_across_rewritten_data_tip(self.local, "main", 1, 1))
        for name in ("_run_onchain.py", "_run_1h.py"):
            with self.subTest(runner=name):
                git(self.local, "reset", "--hard", local_before)
                runner = load_runner(name, AUTOMATION_DIR / name, self.local / "missing.env")
                self.assertTrue(runner.git_pull_rebase(self.local))
                self.assertEqual((self.local / "assets" / "daily_price.csv").read_text(), "local publication\n")
                self.assertEqual((self.local / "assets" / "last_updated.txt").read_text(), "Last updated on October 07, 2026 at 15:12 UTC\n")
                self.assertEqual(git(self.local, "rev-list", "--parents", "-n", "1", "HEAD").split()[1:], [local_before, remote_before])
                self.assertEqual(git(self.local, "log", "-1", "--format=%s"), "Merge remote-tracking branch 'origin/main'")
                self.assertEqual(
                    git(self.local, "show", "-s", "--format=%an%n%ae%n%cn%n%ce"),
                    "WSB Data Sync\nautomation@wickedsmartbitcoin.local\n"
                    "WSB Data Sync\nautomation@wickedsmartbitcoin.local",
                )
                git(self.local, "merge-base", "--is-ancestor", "origin/main", "HEAD")
        self.assertEqual(git(self.local, "rev-parse", "origin/main"), remote_before)

    def test_recovery_merge_overrides_inherited_identity_without_changing_parents(self):
        parents = [git(self.local, "rev-parse", ref) for ref in ("HEAD", "origin/main")]
        parent_identities = git(self.local, "show", "-s", "--format=%an%n%ae%n%cn%n%ce", *parents)
        config_before = (self.local / ".git" / "config").read_bytes()
        inherited_identity = {
            "GIT_AUTHOR_NAME": "Inherited Author",
            "GIT_AUTHOR_EMAIL": "author@example.test",
            "GIT_COMMITTER_NAME": "Inherited Committer",
            "GIT_COMMITTER_EMAIL": "committer@example.test",
        }
        with patch.dict(os.environ, inherited_identity):
            self.assertTrue(merge_rewritten_data_tip(self.local))
            self.assertEqual({key: os.environ[key] for key in inherited_identity}, inherited_identity)
        self.assertEqual(
            git(self.local, "show", "-s", "--format=%an%n%ae%n%cn%n%ce"),
            "WSB Data Sync\nautomation@wickedsmartbitcoin.local\n"
            "WSB Data Sync\nautomation@wickedsmartbitcoin.local",
        )
        self.assertEqual(git(self.local, "rev-list", "--parents", "-n", "1", "HEAD").split()[1:], parents)
        self.assertEqual(git(self.local, "show", "-s", "--format=%an%n%ae%n%cn%n%ce", *parents), parent_identities)
        self.assertEqual((self.local / ".git" / "config").read_bytes(), config_before)

    def test_both_producers_recover_identical_same_minute_retry(self):
        # Recreate the same publication in a distinct commit, even on fast CI.
        git(self.local, "checkout", "origin/main", "--", "assets")
        git(self.local, "-c", "commit.gpgsign=false", "commit", "--amend",
            "-m", "Update data", "-m", "Retry")
        local = git(self.local, "rev-parse", "HEAD")
        remote = git(self.local, "rev-parse", "origin/main")
        self.assertNotEqual(local, remote)
        for name in ("_run_onchain.py", "_run_1h.py"):
            with self.subTest(runner=name):
                git(self.local, "reset", "--hard", local)
                runner = load_runner(name, AUTOMATION_DIR / name, self.local / "missing.env")
                self.assertTrue(runner.git_pull_rebase(self.local))
                self.assertEqual(git(self.local, "rev-parse", "HEAD^{tree}"),
                                 git(self.local, "rev-parse", "origin/main^{tree}"))
                self.assertEqual(git(self.local, "rev-list", "--parents", "-n", "1", "HEAD").split()[1:],
                                 [local, remote])

    def test_same_minute_requires_identical_contents_and_modes(self):
        git(self.local, "checkout", "origin/main", "--", "assets/last_updated.txt")
        git(self.local, "-c", "commit.gpgsign=false", "commit", "--amend", "--no-edit")
        self.assertFalse(can_stage_across_rewritten_data_tip(self.local, "main", 1, 1))
        git(self.local, "checkout", "origin/main", "--", "assets/daily_price.csv")
        git(self.local, "update-index", "--chmod=+x", "assets/daily_price.csv")
        (self.local / "assets" / "daily_price.csv").chmod(0o755)
        git(self.local, "-c", "commit.gpgsign=false", "commit", "--amend", "--no-edit")
        self.assertEqual(git(self.local, "status", "--porcelain"), "")
        self.assertFalse(can_stage_across_rewritten_data_tip(self.local, "main", 1, 1))

    def test_older_local_generation_is_rejected(self):
        (self.local / "assets" / "last_updated.txt").write_text("Last updated on October 07, 2026 at 14:59 UTC\n")
        git(self.local, "add", "assets/last_updated.txt")
        git(self.local, "-c", "commit.gpgsign=false", "commit", "--amend", "--no-edit")
        self.assertFalse(can_stage_across_rewritten_data_tip(self.local, "main", 1, 1))

    def test_both_producers_recover_hourly_amend_containing_remote_onchain_data(self):
        (self.local / "assets" / "daily_price.csv").write_text("remote publication\n")
        (self.local / "assets" / "top_kpis.json").write_text('{"height":123}\n')
        git(self.local, "add", "assets")
        git(self.local, "-c", "commit.gpgsign=false", "commit", "--amend", "--no-edit")
        local_before = git(self.local, "rev-parse", "HEAD")
        tree_before = git(self.local, "rev-parse", "HEAD^{tree}")
        remote_before = git(self.local, "rev-parse", "origin/main")
        for name in ("_run_onchain.py", "_run_1h.py"):
            with self.subTest(runner=name):
                git(self.local, "reset", "--hard", local_before)
                runner = load_runner(name, AUTOMATION_DIR / name, self.local / "missing.env")
                self.assertTrue(runner.git_pull_rebase(self.local))
                self.assertEqual(git(self.local, "rev-parse", "HEAD^{tree}"), tree_before)
                self.assertEqual(git(self.local, "rev-list", "--parents", "-n", "1", "HEAD").split()[1:],
                                 [local_before, remote_before])

    def test_remote_only_data_paths_are_rejected(self):
        (self.peer / "assets" / "top_kpis.json").write_text('{}\n')
        git(self.peer, "add", "assets/top_kpis.json")
        git(self.peer, "-c", "commit.gpgsign=false", "commit", "--amend", "--no-edit")
        git(self.peer, "push", "--force", "origin", "main")
        git(self.local, "fetch", "origin")
        self.assertFalse(can_stage_across_rewritten_data_tip(self.local, "main", 1, 1))

    def test_subset_with_different_payload_mode_is_rejected(self):
        data = self.local / "assets" / "daily_price.csv"
        data.write_text("remote publication\n")
        data.chmod(0o755)
        (self.local / "assets" / "top_kpis.json").write_text('{}\n')
        git(self.local, "add", "assets")
        git(self.local, "-c", "commit.gpgsign=false", "commit", "--amend", "--no-edit")
        self.assertFalse(can_stage_across_rewritten_data_tip(self.local, "main", 1, 1))

    def test_different_data_path_sets_are_rejected(self):
        extra = self.local / "assets" / "top_kpis.json"
        extra.write_text("{}\n")
        git(self.local, "add", "assets/top_kpis.json")
        git(self.local, "-c", "commit.gpgsign=false", "commit", "--amend", "--no-edit")
        self.assertFalse(can_stage_across_rewritten_data_tip(self.local, "main", 1, 1))

    def test_source_change_disguised_as_data_commit_is_rejected(self):
        (self.local / "README.md").write_text("changed source\n")
        git(self.local, "add", "README.md")
        git(self.local, "-c", "commit.gpgsign=false", "commit", "--amend", "--no-edit")
        self.assertFalse(can_stage_across_rewritten_data_tip(self.local, "main", 1, 1))

    def test_dirty_worktree_is_rejected(self):
        (self.local / "scratch.txt").write_text("unrelated work\n")
        self.assertFalse(can_stage_across_rewritten_data_tip(self.local, "main", 1, 1))

    def test_unrelated_commit_and_non_main_branch_are_rejected(self):
        self.assertFalse(can_stage_across_rewritten_data_tip(self.local, "dev/work", 1, 1))
        self.assertFalse(can_stage_across_rewritten_data_tip(self.local, "main", 1, 2))
        git(self.local, "-c", "commit.gpgsign=false", "commit", "--amend", "-m", "Manual work")
        self.assertFalse(can_stage_across_rewritten_data_tip(self.local, "main", 1, 1))


if __name__ == "__main__":
    unittest.main()

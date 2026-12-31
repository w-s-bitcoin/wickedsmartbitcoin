"""Offline version workflow tests; no network, credentials, or production jobs."""

import base64
import copy
import json
from pathlib import Path
import unittest

from scripts.bump_site_version import (
    LEDGER, MERGE_CUTOFF, merged_prs_since, plan_bump, publish_bump, reconcile_bumps,
)


ROOT = Path(__file__).resolve().parents[1]
HTML = '<header>unchanged</header><span id="version-info">(v0.4.0)</span>\n'
EMPTY_LEDGER = '{"schema_version": 1, "pull_requests": []}\n'


class FakeGitHub:
    def __init__(self):
        self.head = "base"
        self.trees = {"base-tree": {"index.html": HTML, LEDGER: EMPTY_LEDGER, "data.csv": "original"}}
        self.commits = {"base": {"tree": {"sha": "base-tree"}, "parents": []}}
        self.pull = {"merged": True, "base": {"ref": "main"}}
        self.pull_pages = {}
        self.writes = []
        self.before_update = None
        self.block_writes = False

    @property
    def files(self):
        return self.trees[self.commits[self.head]["tree"]["sha"]]

    def advance(self, updates):
        tree = f"external-tree-{len(self.trees)}"
        self.trees[tree] = {**self.files, **updates}
        commit = f"external-{len(self.commits)}"
        self.commits[commit] = {"tree": {"sha": tree}, "parents": [self.head]}
        self.head = commit

    def assert_list_query(self, path):
        assert path.startswith("pulls?state=closed&base=main&sort=updated&direction=desc&per_page=100&page=")

    def request(self, method, path, data=None):
        if method == "GET":
            if path.startswith("pulls?"):
                self.assert_list_query(path)
                return copy.deepcopy(self.pull_pages.get(int(path.rsplit("&page=", 1)[1]), []))
            if path.startswith("pulls/"):
                return copy.deepcopy(self.pull)
            if path == "git/ref/heads/main":
                return {"object": {"sha": self.head}}
            if path.startswith("git/commits/"):
                return self.commits[path.removeprefix("git/commits/")]
            if path.startswith("contents/"):
                name, commit = path.removeprefix("contents/").split("?ref=")
                content = self.trees[self.commits[commit]["tree"]["sha"]][name]
                return {"type": "file", "encoding": "base64", "content": base64.b64encode(content.encode()).decode()}
        self.writes.append((method, path, copy.deepcopy(data)))
        if method == "POST" and path == "git/trees":
            sha = f"tree-{len(self.trees)}"
            self.trees[sha] = {**self.trees[data["base_tree"]], **{item["path"]: item["content"] for item in data["tree"]}}
            return {"sha": sha}
        if method == "POST" and path == "git/commits":
            sha = f"commit-{len(self.commits)}"
            self.commits[sha] = {"tree": {"sha": data["tree"]}, "parents": data["parents"]}
            return {"sha": sha}
        if method == "PATCH" and path == "git/refs/heads/main":
            assert data["force"] is False
            if self.before_update:
                callback, self.before_update = self.before_update, None
                callback()
            if self.block_writes or self.commits[data["sha"]]["parents"] != [self.head]:
                raise RuntimeError("Reference update rejected")
            self.head = data["sha"]
            return {"object": {"sha": self.head}}
        raise AssertionError((method, path, data))


class SiteVersionTest(unittest.TestCase):
    def test_bump_preserves_markup_and_patch_carries_past_nine(self):
        version, files = plan_bump(HTML.replace("v0.4.0", "v2.7.9"), EMPTY_LEDGER, 12)
        self.assertEqual(version, "2.7.10")
        self.assertEqual(files["index.html"], HTML.replace("v0.4.0", "v2.7.10"))
        self.assertEqual(json.loads(files[LEDGER])["pull_requests"], [12])

    def test_duplicate_rerun_does_not_write(self):
        api = FakeGitHub()
        self.assertEqual(publish_bump(api, 12), "0.4.1")
        head, writes = api.head, len(api.writes)
        self.assertEqual(publish_bump(api, 12), "0.4.1")
        self.assertEqual((api.head, len(api.writes)), (head, writes))
        self.assertEqual(api.files["data.csv"], "original")
        tree_write = next(data for _, path, data in api.writes if path == "git/trees")
        self.assertEqual({item["path"] for item in tree_write["tree"]}, {"index.html", LEDGER})

    def test_concurrent_data_update_is_preserved(self):
        api = FakeGitHub()
        api.before_update = lambda: api.advance({"data.csv": "new publication", "other.html": "new source"})
        self.assertEqual(publish_bump(api, 13), "0.4.1")
        self.assertEqual(api.files["data.csv"], "new publication")
        self.assertEqual(api.files["other.html"], "new source")
        self.assertEqual(json.loads(api.files[LEDGER])["pull_requests"], [13])

    def test_concurrent_pr_bumps_each_count_once_even_out_of_order(self):
        api = FakeGitHub()
        def other_pr():
            _, updates = plan_bump(api.files["index.html"], api.files[LEDGER], 14)
            api.advance(updates)
        api.before_update = other_pr
        self.assertEqual(publish_bump(api, 13), "0.4.2")
        self.assertEqual(json.loads(api.files[LEDGER])["pull_requests"], [13, 14])

    def test_same_pr_winning_race_is_not_counted_twice(self):
        api = FakeGitHub()
        def same_pr():
            _, updates = plan_bump(api.files["index.html"], api.files[LEDGER], 13)
            api.advance(updates)
        api.before_update = same_pr
        self.assertEqual(publish_bump(api, 13), "0.4.1")
        self.assertEqual(json.loads(api.files[LEDGER])["pull_requests"], [13])

    def test_unmerged_and_wrong_branch_fail_before_writes(self):
        for pull in ({"merged": False, "base": {"ref": "main"}}, {"merged": True, "base": {"ref": "dev/work"}}):
            api = FakeGitHub()
            api.pull = pull
            with self.assertRaises(ValueError):
                publish_bump(api, 12)
            self.assertEqual(api.writes, [])

    def test_bad_inputs_fail_closed(self):
        for html, ledger, pr in ((HTML + HTML, EMPTY_LEDGER, 1), ("no version", EMPTY_LEDGER, 1),
                (HTML, '{"schema_version": 1, "pull_requests": [1,1]}', 2),
                (HTML, '{"schema_version": 1, "pull_requests": ["1"]}', 2),
                (HTML, EMPTY_LEDGER, 0), (HTML, EMPTY_LEDGER, True)):
            with self.subTest(html=html, ledger=ledger, pr=pr), self.assertRaises(ValueError):
                plan_bump(html, ledger, pr)

    def test_protection_failure_does_not_force_or_repeat(self):
        api = FakeGitHub()
        api.block_writes = True
        with self.assertRaisesRegex(RuntimeError, "rejected"):
            publish_bump(api, 12)
        self.assertEqual(api.head, "base")
        self.assertEqual(len([item for item in api.writes if item[0] == "PATCH"]), 1)

    def test_reconcile_catches_skipped_merges_not_data_or_closed_unmerged_prs(self):
        api = FakeGitHub()
        _, prior = plan_bump(HTML, EMPTY_LEDGER, 13)
        api.advance(prior)
        def pull(pr, merged_at, updated_at, branch="main"):
            return {"number": pr, "merged_at": merged_at, "updated_at": updated_at,
                    "base": {"ref": branch}}
        date = "2026-12-31T19:00:00Z"
        api.pull_pages[1] = [
            pull(16, "2026-12-31T14:40:44Z", date),
            pull(15, None, date),
            pull(18, date, date, "dev/work"),
            pull(17, "2026-12-31T14:41:00Z", "2026-12-31T14:41:00Z"),
            pull(13, MERGE_CUTOFF, MERGE_CUTOFF),
            pull(4, "2026-10-01T00:00:00Z", "2026-11-13T00:00:00Z"),
        ]
        # A publisher commit arrived after both merges and before discovery;
        # another arrives while the first version commit is being made.
        api.advance({"data.csv": "publication after the merges"})
        api.before_update = lambda: api.advance({"data.csv": "later publication", "other.html": "new source"})
        self.assertEqual(reconcile_bumps(api), 2)
        self.assertIn("v0.4.3", api.files["index.html"])
        self.assertEqual(json.loads(api.files[LEDGER])["pull_requests"], [13, 16, 17])
        self.assertEqual(api.files["data.csv"], "later publication")
        self.assertEqual(api.files["other.html"], "new source")
        head, writes = api.head, len(api.writes)
        self.assertEqual(reconcile_bumps(api), 0)
        self.assertEqual((api.head, len(api.writes)), (head, writes))

    def test_reconcile_follows_pagination_and_deduplicates(self):
        api = FakeGitHub()
        date = "2026-12-31T19:00:00Z"
        def row(number, merged_at=None):
            return {"number": number, "merged_at": merged_at, "updated_at": date,
                    "base": {"ref": "main"}}
        api.pull_pages[1] = [row(110, date)] + [row(i) for i in range(11, 110)]
        api.pull_pages[2] = [row(110, date), row(5, "2026-12-30T00:00:00Z")]
        self.assertEqual(merged_prs_since(api), [5, 110])
        self.assertEqual(reconcile_bumps(api), 2)
        self.assertEqual(json.loads(api.files[LEDGER])["pull_requests"], [5, 110])

    def test_reconcile_without_merges_leaves_version_alone(self):
        api = FakeGitHub()
        api.advance({"data.csv": "ordinary data update"})
        initial_head = api.head
        self.assertEqual(reconcile_bumps(api), 0)
        self.assertEqual(api.head, initial_head)
        self.assertEqual(api.writes, [])
        self.assertEqual(api.files["index.html"], HTML)

    def test_workflow_uses_trusted_main_and_dispatches_deployment(self):
        workflow = (ROOT / ".github/workflows/bump-site-version.yml").read_text()
        for required in ("push:", "branches: [main]", "schedule:", "workflow_dispatch:",
                "github.ref == 'refs/heads/main'", "ref: main", "persist-credentials: false",
                "cancel-in-progress: false", "queue: max", "--reconcile --publish",
                "startsWith(github.event.head_commit.message, 'Update data')",
                "startsWith(github.event.head_commit.message, 'Updated images')",
                "startsWith(github.event.head_commit.message, 'Sync production data')",
                "steps.reconcile.outputs.changed == 'true'", "github.run_attempt > 1",
                "gh workflow run deploy-pages.yml", "--ref main"):
            self.assertIn(required, workflow)
        self.assertNotIn("pull_request_target:", workflow)
        self.assertNotIn("pull_request.head", workflow)
        self.assertIn("workflow_dispatch:", (ROOT / ".github/workflows/deploy-pages.yml").read_text())


if __name__ == "__main__":
    unittest.main()

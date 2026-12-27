"""Offline GitHub API for approval, retry, and branch protection tests."""

import json

import httpx

from app.publisher import oid
from app.snapshots import SAMPLE, SAMPLE_TASK

BASE = "a" * 40
PARENT = "b" * 40
TARGET = "c" * 40
COMMIT = "d" * 40
FIX = "8" * 40
FIX_TREE = "9" * 40
KEY = "github_pat_demo_for_offline_tests"


class ForgeStub:
    def __init__(self):
        self.issue = {
            "state": "open",
            "number": 7,
            "title": "修复订单筛选与分页顺序",
            "body": SAMPLE_TASK,
        }
        self.base = BASE
        self.branch = self.pr = self.commit = None
        self.posts = []
        self.files = {
            "orders.mjs": {
                "type": "blob",
                "path": "orders.mjs",
                "mode": "100755",
                "sha": oid(SAMPLE.encode()),
            },
            ".github/workflows/test.yml": {
                "type": "blob",
                "path": ".github/workflows/test.yml",
                "mode": "100644",
                "sha": "e" * 40,
            },
        }
        self.lose_response = False
        self.conclusion = "failure"
        self.head = COMMIT
        self.trees = {PARENT: self.files}
        self.commits = {}

    def __call__(self, req):
        assert req.url.host == "api.github.com"
        assert req.headers.get("Authorization") == "Bearer " + KEY
        path = req.url.path
        if path == "/user":
            return httpx.Response(200, json={"login": "octo"})
        assert path.startswith("/repos/org/demo")
        path = path.removeprefix("/repos/org/demo")
        if req.method == "PATCH":
            body = json.loads(req.content)
            assert (
                path == "/git/" + self.branch
                and body == {"force": False, "sha": FIX}
                and self.head == COMMIT
            )
            self.posts.append((path, body))
            self.head = FIX
            self.pr["head"]["sha"] = FIX
            self.conclusion = "success"
            return httpx.Response(200, json={"object": {"sha": FIX}})
        if req.method == "POST":
            body = json.loads(req.content)
            self.posts.append((path, body))
            if path == "/git/trees":
                self.updated = self.trees[body["base_tree"]].copy()
                for item in body["tree"]:
                    name = item["path"]
                    if "content" in item:
                        item = dict(item, sha=oid(item["content"].encode()))
                    if item["sha"] is None:
                        del self.updated[name]
                    else:
                        self.updated[name] = item
                target = TARGET if body["base_tree"] == PARENT else FIX_TREE
                self.trees[target] = self.updated
                return httpx.Response(201, json={"sha": target})
            if path == "/git/commits":
                self.commit = {
                    "message": body["message"],
                    "tree": {"sha": body["tree"]},
                    "parents": [{"sha": s} for s in body["parents"]],
                }
                sha = FIX if body["parents"] == [COMMIT] else COMMIT
                self.commits[sha] = self.commit
                return httpx.Response(201, json={"sha": sha})
            if path == "/git/refs":
                assert (
                    not self.branch
                    and body["ref"].startswith("refs/heads/agentstudio/")
                    and body["sha"] == COMMIT
                )
                self.branch = body["ref"]
                return httpx.Response(201, json={})
            if path == "/pulls":
                assert not self.pr and "refs/heads/" + body["head"] == self.branch
                self.pr = {
                    "number": 42,
                    "state": "open",
                    "base": {"ref": body["base"]},
                    "head": {
                        "ref": body["head"],
                        "sha": COMMIT,
                        "repo": {"full_name": "org/demo"},
                    },
                }
                if self.lose_response:
                    raise httpx.ReadTimeout("lost after creation")
                return httpx.Response(201, json=self.pr)
        assert req.method == "GET", path
        if path.startswith("/git/ref/heads/"):
            ref = "refs/" + path.split("/git/ref/")[1]
            if ref not in ("refs/heads/main", self.branch):
                return httpx.Response(404)
            return httpx.Response(
                200,
                json={
                    "ref": ref,
                    "object": {
                        "type": "commit",
                        "sha": self.head if ref == self.branch else self.base,
                    },
                },
            )
        if path == "/actions/runs":
            if getattr(self, "empty", False):
                return httpx.Response(200, json={"total_count": 0, "workflow_runs": []})
            assert req.url.params["head_sha"] == self.head
            row = {
                "id": 11,
                "name": "Node · 回归测试",
                "event": "pull_request",
                "head_sha": self.head,
                "head_branch": self.pr["head"]["ref"],
                "status": "completed" if self.conclusion else "in_progress",
                "conclusion": self.conclusion,
                "pull_requests": [{"number": 42}],
            }
            return httpx.Response(
                200,
                json={
                    "total_count": 2,
                    "workflow_runs": [row, {**row, "head_sha": "0" * 40}],
                },
            )
        routes = {
            "/pulls/42": self.pr,
            "/actions/runs/11/jobs": {
                "jobs": [
                    {
                        "name": "test-node",
                        "conclusion": "failure",
                        "steps": [{"name": "npm test", "conclusion": "failure"}],
                        "check_run_url": "https://api.github.com/repos/org/demo/check-runs/123",
                    }
                ]
            },
            "/check-runs/123/annotations": [
                {
                    "path": "orders.mjs",
                    "start_line": 4,
                    "message": "Expected paid page 2 to include order 5",
                    "annotation_level": "failure",
                }
            ],
            "": {
                "full_name": "org/demo",
                "id": 1,
                "private": getattr(self, "private", False),
                "default_branch": "main",
            },
            "/branches/main": {
                "commit": {"sha": BASE, "commit": {"tree": {"sha": PARENT}}}
            },
            "/issues": [self.issue, {"pull_request": {}}, {"state": "closed"}],
            "/issues/7": self.issue,
            "/issues/8": {"pull_request": {}},
            "/issues/9": {"state": "closed"},
            "/git/commits/" + BASE: {"tree": {"sha": PARENT}},
            "/git/commits/" + COMMIT: self.commits.get(COMMIT),
            "/git/commits/" + FIX: self.commits.get(FIX),
            "/git/trees/" + PARENT: {
                "tree": list(self.files.values()),
                "truncated": False,
            },
            "/git/trees/" + FIX_TREE: {
                "tree": list(self.trees.get(FIX_TREE, {}).values()),
                "truncated": False,
            },
            "/git/trees/" + TARGET: {
                "tree": list(self.trees.get(TARGET, {}).values()),
                "truncated": False,
            },
            "/pulls": [self.pr] if self.pr else [],
        }
        assert path in routes, path
        return httpx.Response(200, json=routes[path])

    def install(self, patch):
        client = httpx.Client
        patch(
            httpx,
            "Client",
            lambda **kw: client(transport=httpx.MockTransport(self), **kw),
        )
        patch(
            httpx,
            "get",
            lambda url, **kw: httpx.Response(
                200,
                json={"data": [{"id": "sample"}]},
                request=httpx.Request("GET", url),
            ),
        )

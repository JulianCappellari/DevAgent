"""Deterministic tests with an in-process API and synthetic Git repositories."""

import asyncio
import tempfile
import time
import unittest
from pathlib import Path
from uuid import uuid4

import httpx

from devagent.api import create_app
from devagent.backup import copy_workspace
from devagent.config import Settings
from devagent.fixture import create_fixture
from devagent.git_source import git, index_source
from devagent.ollama import Answer, Edit
from devagent.store import Store
from devagent.worker import ReviewWorker

ORIGIN = "http://127.0.0.1:8765"
CODE = "fixture-session-code"


class LocalModel:
    def __init__(self, settings):
        self.settings = settings
        self.results = []
        self.drafts = []

    def health(self):
        return {"state": "ready", "model": self.settings.model}

    def chat(self, *_args):
        return self.results.pop(0), {"eval_count": 10}

    def propose_edit(self, *_args):
        return self.drafts.pop(0), {"eval_count": 10}


class WorkbenchTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        sandbox = self.enterContext(
            tempfile.TemporaryDirectory(prefix="devagent-test-")
        )
        self.root = Path(sandbox)
        self.settings = Settings(self.root / "data", self.root)
        self.provider = LocalModel(self.settings)
        self.client = await self.enterAsyncContext(
            httpx.AsyncClient(
                transport=httpx.ASGITransport(
                    app=create_app(
                        self.settings,
                        CODE,
                        provider=self.provider,
                        embedded_worker=False,
                    )
                ),
                base_url=ORIGIN,
                headers={"Origin": ORIGIN},
            )
        )
        self.store = Store(self.settings.data)
        self.worker = ReviewWorker(self.store, self.provider)

    async def call(self, method, path, status=200, body=None, headers=None):
        response = await self.client.request(
            method, "/v1" + path, json=body, headers=headers
        )
        self.assertEqual(status, response.status_code, response.text)
        return response

    async def login(self):
        response = await self.call("POST", "/session", body={"code": CODE})
        self.assertIn("HttpOnly", response.headers["Set-Cookie"])
        self.assertIn("SameSite=strict", response.headers["Set-Cookie"])
        self.assertEqual(response.headers["Cache-Control"], "no-store")

    async def demo(self):
        return (await self.call("POST", "/repositories", 201, {"kind": "demo"})).json()

    async def review(self, snap, **kwargs):
        data = {"snapshot_id": snap["id"], **kwargs}
        return (await self.call("POST", "/agent-runs", 202, data)).json()["run_id"]

    async def test_authentication_origin_and_resource_scope(self):
        await self.call("GET", "/repositories", 401)
        await self.call("POST", "/session", 401, {"code": "fixture-invalid-code"})
        await self.call(
            "POST",
            "/session",
            403,
            {"code": CODE},
            {"Origin": "https://example.invalid"},
        )
        await self.call(
            "POST", "/session", 400, {"code": CODE}, {"Host": "example.invalid"}
        )
        await self.login()
        await self.call(
            "POST", "/repositories", 403, {"kind": "demo"}, {"Origin": "null"}
        )
        await self.call(
            "POST", "/repositories", 413, {"kind": "demo"}, {"Content-Length": "128001"}
        )
        await self.call(
            "POST", "/repositories", 422, {"kind": "demo", "owner": "other"}
        )
        await self.call("GET", f"/snapshots/{uuid4()}/files", 404)
        await self.call("GET", f"/test-runs/{uuid4()}", 404)
        foreign_repo, foreign_snapshot = str(uuid4()), str(uuid4())
        with self.store.connect(write=True) as db:
            db.execute(
                "INSERT INTO repositories(id,owner,kind,source,name) VALUES (?,'foreign','demo','','foreign')",
                (foreign_repo,),
            )
            db.execute(
                "INSERT INTO snapshots(id,repo_id,sha) VALUES (?,?,?)",
                (foreign_snapshot, foreign_repo, "a" * 40),
            )
        await self.call("GET", f"/snapshots/{foreign_snapshot}/files", 404)
        self.assertEqual((await self.call("GET", "/repositories")).json()["items"], [])
        await self.call("DELETE", "/session")
        await self.call("GET", "/repositories", 401)

    async def test_index_local_commit_allowlist_exclusions_and_new_snapshot(self):
        await self.login()
        await self.call(
            "POST",
            "/repositories",
            422,
            {"kind": "local", "source": str(self.root.parent)},
        )
        await self.call(
            "POST",
            "/repositories",
            422,
            {"kind": "git", "source": "https://example.invalid/demo.git"},
        )
        repo = create_fixture(self.root / "example")
        (repo / ".env").write_text("FAKE_VALUE=dummy-credential", encoding="utf-8")
        (repo / "committed.py").write_text(
            'api_key = "synthetic-example-value"\n', encoding="utf-8"
        )
        (repo / "workspace.py").write_text(
            "def example():\n    return 1\n", encoding="utf-8"
        )
        git(repo, "add", "--", ".env", "committed.py", "workspace.py")
        git(
            repo,
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@example.invalid",
            "commit",
            "-qm",
            "Fixture",
        )
        body = {"kind": "local", "source": str(repo)}
        first = (await self.call("POST", "/repositories", 201, body)).json()
        second = (await self.call("POST", "/repositories", 201, body)).json()
        self.assertEqual(first["id"], second["id"])
        (repo / "workspace.py").write_text(
            "def example():\n    return 2\n", encoding="utf-8"
        )
        files = (await self.call("GET", f"/snapshots/{first['id']}/files")).json()[
            "items"
        ]
        self.assertEqual(
            {item["path"] for item in files},
            {"README.md", "attendance.py", "tests/test_attendance.py", "workspace.py"},
        )
        code = (
            await self.call("GET", f"/snapshots/{first['id']}/file?path=workspace.py")
        ).json()
        self.assertIn("return 1", code["text"])
        await self.call(
            "GET", f"/snapshots/{first['id']}/file?path=../workspace.py", 422
        )
        await self.call("GET", f"/snapshots/{first['id']}/file?path=.env", 404)
        git(repo, "add", "--", "workspace.py")
        git(
            repo,
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@example.invalid",
            "commit",
            "-qm",
            "Second commit",
        )
        new = (
            await self.call(
                "POST", f"/repositories/{first['repo_id']}/snapshots", 201, {}
            )
        ).json()
        self.assertNotEqual(first["sha"], new["sha"])
        self.assertEqual(
            (
                await self.call(
                    "GET", f"/snapshots/{first['id']}/file?path=workspace.py"
                )
            ).json()["text"],
            code["text"],
        )
        symbols = (
            await self.call("GET", f"/snapshots/{first['id']}/symbols?limit=1")
        ).json()
        self.assertEqual(len(symbols["items"]), 1)
        self.assertEqual(symbols["next"], 1)
        result = (
            await self.call(
                "POST", f"/snapshots/{first['id']}/search", body={"query": "normalize"}
            )
        ).json()
        self.assertEqual(result["sha"], first["sha"])
        self.assertTrue(result["items"])
        await self.call(
            "POST", f"/snapshots/{first['id']}/search", 422, {"query": "   "}
        )

    async def test_review_patch_approval_report_and_cascade(self):
        await self.login()
        snap = await self.demo()
        first, second = await asyncio.gather(self.review(snap), self.review(snap))
        self.assertEqual(first, second)
        proposed = {
            "path": "attendance.py",
            "start_line": 4,
            "end_line": 4,
            "replacement": "def record(item):",
        }
        await self.call("POST", f"/agent-runs/{first}/patches", 409, proposed)
        await self.call("DELETE", f"/repositories/{snap['repo_id']}", 409)
        self.assertTrue(self.worker.tick())
        findings = (await self.call("GET", f"/agent-runs/{first}/findings")).json()
        self.assertEqual(findings["sha"], snap["sha"])
        self.assertEqual([f["rule"] for f in findings["items"]], ["PY-MUTABLE-DEFAULT"])
        self.assertEqual(findings["items"][0]["start_line"], 4)
        await self.call(
            "POST", f"/agent-runs/{first}/patches", 422, {**proposed, "end_line": 900}
        )
        edit = (await self.call("GET", f"/agent-runs/{first}/suggestion")).json()[
            "item"
        ]
        patch_id = (
            await self.call("POST", f"/agent-runs/{first}/patches", 201, edit)
        ).json()["id"]
        patch = (await self.call("GET", f"/agent-runs/{first}/patches")).json()[
            "items"
        ][0]
        exact = {"sha": patch["base_sha"], "hash": patch["hash"]}
        await self.call("POST", f"/patches/{patch_id}/test", 409, exact)
        await self.call(
            "POST", f"/patches/{patch_id}/approve", 409, {**exact, "sha": "f" * 40}
        )
        await self.call(
            "POST", f"/patches/{patch_id}/approve", 409, {**exact, "hash": "f" * 64}
        )
        results = await asyncio.gather(
            *[
                self.client.post(f"/v1/patches/{patch_id}/approve", json=exact)
                for _ in range(2)
            ]
        )
        self.assertEqual(sorted(r.status_code for r in results), [200, 409])
        await self.call("POST", f"/patches/{patch_id}/test", 503, exact)
        report = await self.call("GET", f"/agent-runs/{first}/report")
        self.assertIn(snap["sha"], report.text)
        self.assertIn("Tests were not run", report.text)
        self.assertIn("attachment", report.headers["Content-Disposition"])
        code = (
            await self.call("GET", f"/snapshots/{snap['id']}/file?path=attendance.py")
        ).json()["text"]
        self.assertIn("registry=[]", code)
        await self.call("DELETE", f"/repositories/{snap['repo_id']}")
        await self.call("GET", f"/agent-runs/{first}", 404)
        with self.store.connect() as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM approvals").fetchone()[0], 0
            )
            self.assertEqual(db.execute("SELECT count(*) FROM files").fetchone()[0], 0)

    async def test_agent_budget_validates_citations_and_draft(self):
        await self.login()
        snap = await self.demo()
        run = await self.review(snap, mode="chat", goal="Revisá record", max_steps=1)
        self.worker.tick()
        self.assertEqual(
            (await self.call("GET", f"/agent-runs/{run}")).json()["status"], "partial"
        )
        event_list = (await self.call("GET", f"/agent-runs/{run}/events")).json()[
            "items"
        ]
        self.assertEqual([e["tool"] for e in event_list].count("search_code"), 1)
        self.assertNotIn("ollama", [e["tool"] for e in event_list])
        claim = {
            "path": "attendance.py",
            "start_line": 4,
            "end_line": 8,
            "claim": "El estado se comparte entre llamadas.",
            "severity": "medium",
            "confidence": 0.8,
        }
        bad_claim = {**claim, "end_line": 500}
        self.provider.results.append(
            Answer.model_validate(
                {"answer": "Borrador", "findings": [claim, bad_claim]}
            )
        )
        run = await self.review(snap, mode="chat", goal="Revisá record y registry")
        self.worker.tick()
        result = (await self.call("GET", f"/agent-runs/{run}")).json()
        self.assertEqual(result["status"], "partial")
        self.assertIsNone(result["answer"])
        findings = (await self.call("GET", f"/agent-runs/{run}/findings")).json()[
            "items"
        ]
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["classification"], "hypothesis")
        edit = {
            "path": "attendance.py",
            "start_line": 4,
            "end_line": 4,
            "replacement": "def record(participant, registry=None):",
        }
        self.provider.results.append(
            Answer.model_validate(
                {"answer": "Borrador", "findings": [claim], "edit": edit}
            )
        )
        run = await self.review(snap, mode="chat", goal="Revisá y corregí record")
        self.worker.tick()
        self.assertEqual(
            (await self.call("GET", f"/agent-runs/{run}/suggestion")).json()["item"],
            edit,
        )
        self.provider.results.append(
            Answer.model_validate({"answer": "Borrador", "findings": [claim]})
        )
        self.provider.drafts.append(Edit.model_validate(edit))
        opted = await self.review(
            snap, mode="chat", goal="Prepará una corrección de record", propose_fix=True
        )
        self.worker.tick()
        self.assertEqual(
            (await self.call("GET", f"/agent-runs/{opted}/suggestion")).json()["item"],
            edit,
        )
        events = (await self.call("GET", f"/agent-runs/{opted}/events")).json()["items"]
        self.assertEqual([event["tool"] for event in events].count("propose_edit"), 1)
        await self.call(
            "POST",
            "/agent-runs",
            422,
            {"snapshot_id": snap["id"], "mode": "chat", "goal": ""},
        )

    async def test_recovery_worker_fencing_cancellation_and_sse(self):
        await self.login()
        snap = await self.demo()
        run = await self.review(snap)
        old = self.worker.claim()
        self.assertIsNone(self.worker.claim())
        with self.store.connect(write=True) as db:
            db.execute(
                "UPDATE runs SET lease_until=? WHERE id=?", (time.time() - 1, run)
            )
        recovered = self.worker.claim()
        self.assertNotEqual(old["started"], recovered["started"])
        self.worker.publish(old, "completed", "stale")
        await self.call("POST", f"/agent-runs/{run}/cancel", body={})
        self.worker.publish(recovered, "completed", "stale")
        result = (await self.call("GET", f"/agent-runs/{run}")).json()
        self.assertEqual(result["status"], "cancelled")
        self.assertIsNone(result["answer"])
        events = await self.call(
            "GET",
            f"/agent-runs/{run}/events?stream=true",
            headers={"Last-Event-ID": "2"},
        )
        self.assertIn("id: 3", events.text)
        self.assertIn("event: settled", events.text)
        self.assertNotIn("id: 2", events.text)

    def test_tree_paths_and_committed_links(self):
        repo = create_fixture(self.root / "links")
        target = (
            git(repo, "hash-object", "-w", "--stdin", payload=b"../../elsewhere.py")
            .decode()
            .strip()
        )
        git(
            repo, "update-index", "--add", "--cacheinfo", f"120000,{target},external.py"
        )
        git(
            repo,
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@example.invalid",
            "commit",
            "-qm",
            "Git symlink fixture",
        )
        _, files = index_source(self.settings, "local", str(repo), None)
        self.assertNotIn("external.py", [f["path"] for f in files])

    async def test_consistent_backup_and_restore(self):
        await self.login()
        snapshot = await self.demo()
        archive = self.root / "backup.sqlite3"
        recovered = self.root / "recovered" / "workspace.sqlite3"
        copy_workspace(self.store.path, archive)
        copy_workspace(archive, recovered)
        with self.assertRaises(FileExistsError):
            copy_workspace(archive, recovered)
        restored = Store(recovered.parent)
        with restored.connect() as db:
            self.assertEqual(
                restored.snapshot(db, snapshot["id"])["sha"], snapshot["sha"]
            )
            self.assertEqual(db.execute("SELECT count(*) FROM files").fetchone()[0], 3)

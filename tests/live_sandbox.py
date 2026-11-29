"""Exercise the real Docker profiles through the authenticated DevAgent API."""

import argparse
import asyncio
import json
import tempfile
from pathlib import Path

import httpx

from devagent.api import create_app
from devagent.config import Settings
from devagent.fixture import create_fixture
from devagent.git_source import git
from devagent.ollama import Ollama
from devagent.store import Store
from devagent.worker import ReviewWorker

ORIGIN = "http://127.0.0.1:8765"
CODE = "container-test-fixture-code"


def commit(repo):
    git(repo, "-c", "core.autocrlf=false", "add", "--", ".")
    git(
        repo,
        "-c",
        "user.name=Fixture",
        "-c",
        "user.email=fixture@example.invalid",
        "commit",
        "-qm",
        "Synthetic test",
    )


def create_node(repo):
    repo.mkdir()
    git(repo, "init", "--initial-branch=main", "--quiet", "--template=")
    (repo / "total.cjs").write_bytes(
        b"module.exports = (left, right) => left - right;\n"
    )
    (repo / "test").mkdir()
    (repo / "test" / "total.test.cjs").write_text(
        "const { test } = require('node:test');\n"
        "const assert = require('node:assert/strict');\n"
        "const total = require('../total.cjs');\n"
        "test('adds line items', () => assert.equal(total(4, 3), 7));\n"
        "test('runs as nonroot', () => assert.equal(process.getuid(), 65534));\n",
        encoding="utf-8",
    )
    commit(repo)


def add_isolation_test(repo):
    (repo / "tests" / "test_isolation.py").write_text(
        "import os\nimport socket\nimport unittest\n\n"
        "class Isolation(unittest.TestCase):\n"
        "    def test_constraints(self):\n"
        "        self.assertEqual(os.getuid(), 65534)\n"
        "        self.assertEqual({name for _, name in socket.if_nameindex()}, {'lo'})\n"
        "        self.assertFalse(os.environ.get('DEVAGENT_GIT_TOKEN'))\n"
        "        self.assertFalse(os.path.exists('/var/run/docker.sock'))\n"
        "        self.assertFalse(os.path.ismount('/tmp/project'))\n",
        encoding="utf-8",
    )
    commit(repo)


async def run(python_image, node_image):
    with tempfile.TemporaryDirectory(prefix="devagent-real-sandbox-") as folder:
        root = Path(folder).resolve()
        python_repo, node_repo = root / "python-demo", root / "node-demo"
        create_fixture(python_repo)
        add_isolation_test(python_repo)
        create_node(node_repo)
        untrusted = create_fixture(root / "not-approved")
        settings = Settings(
            root / "db",
            repo_root=root,
            test_image=python_image,
            node_test_image=node_image,
            trusted_tests=(
                (str(python_repo), "python-unittest"),
                (str(node_repo), "node-test"),
            ),
        )
        worker = ReviewWorker(Store(settings.data), Ollama(settings))
        app = create_app(settings, CODE, embedded_worker=False)
        records = []
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url=ORIGIN,
            headers={"Origin": ORIGIN},
        ) as client:

            async def request(method, path, body=None, status=200):
                result = await client.request(method, "/v1" + path, json=body)
                assert result.status_code == status, (
                    path,
                    result.status_code,
                    result.text,
                )
                return result.json()

            await request("POST", "/session", {"code": CODE})
            for repo, profile, path, start, stop, replacement, expected, status in (
                (
                    python_repo,
                    "python-unittest",
                    "attendance.py",
                    4,
                    8,
                    (
                        "def record(participant, registry=None):\n    if registry is None:\n        registry = []\n"
                        "    if participant not in registry:\n        registry.append(participant)\n    return registry"
                    ),
                    "completed",
                    200,
                ),
                (
                    node_repo,
                    "node-test",
                    "total.cjs",
                    1,
                    1,
                    "module.exports = (left, right) => left + right;",
                    "completed",
                    200,
                ),
                (
                    node_repo,
                    "node-test",
                    "total.cjs",
                    1,
                    1,
                    "module.exports = (left, right) => left * right;",
                    "failed",
                    200,
                ),
                (
                    untrusted,
                    None,
                    "attendance.py",
                    4,
                    4,
                    "def record(participant, registry=None):",
                    "test_profile_unavailable",
                    422,
                ),
            ):
                original = (repo / path).read_bytes()
                snap = await request(
                    "POST",
                    "/repositories",
                    {"kind": "local", "source": str(repo)},
                    status=201,
                )
                run = await request(
                    "POST", "/agent-runs", {"snapshot_id": snap["id"]}, status=202
                )
                assert worker.tick()
                run_path = "/agent-runs/" + run["run_id"]
                detail = await request("GET", run_path)
                assert (
                    detail["test_profile"] == profile
                    and detail["status"] == "completed"
                )
                edit = {
                    "path": path,
                    "start_line": start,
                    "end_line": stop,
                    "replacement": replacement,
                }
                await request("POST", run_path + "/patches", edit, status=201)
                patch = (await request("GET", run_path + "/patches"))["items"][0]
                endpoint = "/patches/" + patch["id"]
                permit = {"hash": patch["hash"], "sha": patch["base_sha"]}
                await request("POST", endpoint + "/test", permit, status=409)
                await request("POST", endpoint + "/approve", permit)
                outcome = await request(
                    "POST", endpoint + "/test", permit, status=status
                )
                assert outcome.get("status", outcome.get("code")) == expected, outcome
                record = {"profile": profile, "status": expected, "sha": snap["sha"]}
                if status == 200:
                    test = await request("GET", "/test-runs/" + outcome["test_id"])
                    assert test["profile"] == profile
                    assert test["exit_code"] == (0 if expected == "completed" else 1)
                    record["ms"] = test["elapsed_ms"]
                assert (repo / path).read_bytes() == original
                records.append(record)
        return records


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--python-image", required=True)
    parser.add_argument("--node-image", required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    records = asyncio.run(run(args.python_image, args.node_image))
    output = json.dumps(records, indent=2, ensure_ascii=False)
    if args.output:
        args.output.write_text(output + "\n", encoding="utf-8")
    print(output)


if __name__ == "__main__":
    main()

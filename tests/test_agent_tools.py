"""Typed tool registry, bounded agent loop, ToolCall persistence and draft guards."""

import tempfile
import unittest
from pathlib import Path

import httpx

from devagent.api import create_app
from devagent.config import Settings
from devagent.ollama import Answer, Edit
from devagent.store import Store
from devagent.tools import ToolRegistry, ToolRequest, symbol_window
from devagent.worker import ReviewWorker, draft_problem, verified_suggestion

ORIGIN = "http://127.0.0.1:8765"
CODE = "fixture-session-code"
CLAIM = {
    "path": "attendance.py",
    "start_line": 4,
    "end_line": 8,
    "claim": "El argumento mutable comparte el registro entre llamadas.",
    "severity": "medium",
    "confidence": 0.7,
}
JS_SOURCE = """function reserve(item, quantity) {
  if (item.available <= quantity) {
    return { ok: false };
  }
  item.available -= quantity;
  return { ok: true };
}
"""


class ScriptedModel:
    """Returns queued answers and records what each turn was offered."""

    def __init__(self, settings):
        self.settings = settings
        self.results = []
        self.calls = []

    def health(self):
        return {"state": "ready", "model": self.settings.model}

    def chat(self, system, goal, context, timeout, on_delta=None):
        self.calls.append({"system": system, "context": list(context)})
        return self.results.pop(0), {"eval_count": 12, "prompt_eval_count": 40}

    def propose_edit(self, *_args):
        raise AssertionError("not used")


def answer(findings=(), request=None, text="Respuesta"):
    return Answer.model_validate(
        {"answer": text, "findings": list(findings), "tool_request": request}
    )


class AgentToolTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = self.enterContext(
            tempfile.TemporaryDirectory(prefix="devagent-tools-")
        )
        self.root = Path(folder)
        self.settings = Settings(self.root / "data", self.root)
        self.provider = ScriptedModel(self.settings)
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
        self.worker = ReviewWorker(Store(self.settings.data), self.provider)
        await self.call("POST", "/session", body={"code": CODE})
        self.snap = (
            await self.call("POST", "/repositories", 201, {"kind": "demo"})
        ).json()

    async def call(self, method, path, status=200, body=None):
        response = await self.client.request(method, "/v1" + path, json=body)
        self.assertEqual(status, response.status_code, response.text)
        return response

    async def run_chat(self, goal, **extra):
        body = {"snapshot_id": self.snap["id"], "mode": "chat", "goal": goal, **extra}
        run_id = (await self.call("POST", "/agent-runs", 202, body)).json()["run_id"]
        self.assertTrue(self.worker.tick())
        return run_id

    async def test_model_requested_read_extends_evidence_and_is_recorded(self):
        # The seed read covers record(); normalize() (lines 11-13) is only reachable via a tool call.
        cite_normalize = {
            **CLAIM,
            "start_line": 11,
            "end_line": 13,
            "claim": "Normaliza.",
        }
        self.provider.results += [
            answer(
                request={
                    "tool": "read_file",
                    "path": "attendance.py",
                    "start_line": 11,
                    "end_line": 13,
                }
            ),
            answer([cite_normalize]),
        ]
        run_id = await self.run_chat("Revisá record y registry", max_steps=5)
        run = (await self.call("GET", f"/agent-runs/{run_id}")).json()
        self.assertEqual(run["status"], "completed", run)
        self.assertIn("tool_request", self.provider.calls[0]["system"])
        self.assertIn("No more tool requests", self.provider.calls[1]["system"])
        self.assertIn(
            {"path": "attendance.py", "start_line": 11, "end_line": 13},
            [
                {k: item.get(k) for k in ("path", "start_line", "end_line")}
                for item in self.provider.calls[1]["context"]
            ],
        )
        calls = (await self.call("GET", f"/agent-runs/{run_id}/tool-calls")).json()
        self.assertEqual(calls["max_steps"], 5)
        self.assertEqual(
            [(c["step_number"], c["tool"], c["status"]) for c in calls["items"]],
            [
                (1, "search_code", "completed"),
                (2, "read_file", "completed"),
                (3, "model", "completed"),
                (4, "read_file", "completed"),
                (5, "model", "completed"),
            ],
        )
        self.assertEqual(calls["items"][3]["args"]["ranges"][0]["start_line"], 11)
        report = (await self.call("GET", f"/agent-runs/{run_id}/report")).text
        self.assertIn("## Tool calls (step budget 5)", report)
        self.assertIn("step 4: read_file (completed", report)
        self.assertIn('"start\\_line": 11', report)

    async def test_rejected_path_and_step_budget_end_in_partial(self):
        self.provider.results += [
            answer(
                request={"tool": "read_file", "path": "../outside.py", "start_line": 1}
            ),
            answer(request={"tool": "list_symbols", "name": "record"}),
            answer(request={"tool": "search_code", "query": "registry"}),
        ]
        run_id = await self.run_chat("Revisá record", max_steps=8)
        calls = (await self.call("GET", f"/agent-runs/{run_id}/tool-calls")).json()[
            "items"
        ]
        self.assertLessEqual(max(c["step_number"] for c in calls), 8)
        self.assertEqual(calls[3]["tool"], "read_file")
        self.assertEqual(calls[3]["status"], "rejected")
        self.assertEqual(calls[5]["tool"], "list_symbols")
        self.assertEqual(calls[5]["status"], "completed")
        # The last model turn is told that tools are closed and its request is ignored.
        self.assertEqual(len(self.provider.calls), 3)
        self.assertIn("No more tool requests", self.provider.calls[2]["system"])
        run = (await self.call("GET", f"/agent-runs/{run_id}")).json()
        self.assertEqual(run["status"], "partial")
        rejected = self.provider.calls[1]["context"][-1]
        self.assertEqual(rejected["status"], "rejected")
        self.assertNotIn("outside", str(self.provider.calls[1]["context"][:-1]))

    async def test_invalid_output_retries_are_bounded(self):
        from devagent.config import Problem

        class Invalid(ScriptedModel):
            def chat(self, *args, **kwargs):
                self.calls.append(args)
                raise Problem(503, "ollama_invalid", "Formato inválido.")

        self.worker.provider = Invalid(self.settings)
        run_id = await self.run_chat("Revisá record")
        run = (await self.call("GET", f"/agent-runs/{run_id}")).json()
        self.assertEqual(run["status"], "failed")
        self.assertEqual(len(self.worker.provider.calls), 3)  # one call + two retries
        calls = (await self.call("GET", f"/agent-runs/{run_id}/tool-calls")).json()[
            "items"
        ]
        self.assertEqual(
            [c["status"] for c in calls if c["tool"] == "model"], ["failed"] * 3
        )

    async def test_transient_model_failure_is_retried_at_most_twice(self):
        from devagent.config import Problem

        class Offline(ScriptedModel):
            def chat(self, *args, **kwargs):
                self.calls.append(args)
                raise Problem(503, "ollama_unavailable", "Ollama no respondió.")

        self.worker.provider = Offline(self.settings)
        run_id = await self.run_chat("Revisá record")
        for _ in range(2):
            run = (await self.call("GET", f"/agent-runs/{run_id}")).json()
            self.assertEqual(run["status"], "queued")
            self.assertFalse(self.worker.tick())  # backoff keeps the slot idle
            self.worker.backoff_until = 0
            self.assertTrue(self.worker.tick())
        run = (await self.call("GET", f"/agent-runs/{run_id}")).json()
        self.assertEqual(run["status"], "failed")
        self.assertEqual(run["attempts"], 3)
        calls = (await self.call("GET", f"/agent-runs/{run_id}/tool-calls")).json()
        self.assertEqual(sorted({c["attempt"] for c in calls["items"]}), [1, 2, 3])

    async def test_static_mode_records_tool_call(self):
        body = {"snapshot_id": self.snap["id"]}
        run_id = (await self.call("POST", "/agent-runs", 202, body)).json()["run_id"]
        self.worker.tick()
        calls = (await self.call("GET", f"/agent-runs/{run_id}/tool-calls")).json()[
            "items"
        ]
        self.assertEqual([c["tool"] for c in calls], ["run_static_checks"])


class RegistryTest(unittest.TestCase):
    def setUp(self):
        text = "\n".join(f"line {n}" for n in range(1, 201))
        self.registry = ToolRegistry(
            [
                {
                    "path": "src/app.py",
                    "text": text,
                    "parsed_symbols": [
                        {
                            "name": "handler",
                            "kind": "function",
                            "start_line": 20,
                            "end_line": 35,
                        }
                    ],
                }
            ]
        )

    def test_policy_rejects_traversal_unknown_tools_and_extra_arguments(self):
        for name, args in [
            (
                "read_file",
                {"ranges": [{"path": "../etc/passwd", "start_line": 1, "end_line": 2}]},
            ),
            (
                "read_file",
                {
                    "ranges": [
                        {"path": "C:/Windows/win.ini", "start_line": 1, "end_line": 2}
                    ]
                },
            ),
            (
                "read_file",
                {
                    "ranges": [
                        {"path": "src/missing.py", "start_line": 1, "end_line": 2}
                    ]
                },
            ),
            ("shell", {"command": "dir"}),
            ("search_code", {"query": "x", "cwd": "/"}),
            ("list_symbols", {"path": "../src/app.py"}),
        ]:
            result = self.registry.invoke(name, args)
            self.assertEqual(result.status, "rejected", (name, args))
            self.assertIsNone(result.data)
            self.assertFalse(result.excerpts)

    def test_read_is_clamped_and_symbols_bound_excerpts(self):
        result = self.registry.invoke(
            "read_file",
            {"ranges": [{"path": "src/app.py", "start_line": 150, "end_line": 900}]},
        )
        self.assertEqual(result.status, "completed")
        self.assertEqual(
            (result.excerpts[0]["start_line"], result.excerpts[0]["end_line"]),
            (150, 200),
        )
        long = self.registry.invoke(
            "read_file",
            {"ranges": [{"path": "src/app.py", "start_line": 1, "end_line": 200}]},
        )
        self.assertEqual(long.excerpts[0]["end_line"], 80)
        self.assertEqual(symbol_window(self.registry.files["src/app.py"], 27), (20, 35))
        self.assertEqual(
            symbol_window(self.registry.files["src/app.py"], 100), (96, 107)
        )
        symbols = self.registry.invoke("list_symbols", {"name": "HAND"})
        self.assertEqual(symbols.data[0]["name"], "handler")

    def test_flat_request_maps_to_typed_arguments(self):
        request = ToolRequest.model_validate(
            {"tool": "read_file", "path": "src/app.py", "start_line": 5}
        )
        self.assertEqual(
            request.arguments(),
            {"ranges": [{"path": "src/app.py", "start_line": 5, "end_line": 45}]},
        )
        with self.assertRaises(ValueError):
            ToolRequest.model_validate({"tool": "run_shell", "query": "x"})


class ContextSettingTest(unittest.TestCase):
    def test_max_context_is_validated_and_sizes_evidence(self):
        import os
        from unittest import mock

        with mock.patch.dict(os.environ, {"DEVAGENT_MAX_CONTEXT": "4096"}):
            settings = Settings.from_env()
        self.assertEqual(settings.max_context, 4096)
        worker = ReviewWorker(None, ScriptedModel(settings))
        self.assertLess(worker.context_chars(), 6000)
        for value in ("1024", "abc", "99999"):
            with (
                mock.patch.dict(os.environ, {"DEVAGENT_MAX_CONTEXT": value}),
                self.assertRaises(ValueError),
            ):
                Settings.from_env()


class SandboxEngineTest(unittest.TestCase):
    def test_unreachable_docker_is_indeterminate_not_a_failed_suite(self):
        from unittest import mock

        from devagent import sandbox

        with (
            mock.patch.object(sandbox, "engine_ready", return_value=False),
            mock.patch.object(
                sandbox, "run_container", side_effect=AssertionError("must not run")
            ),
        ):
            status, summary, code, _ = sandbox.run_tests(
                "sha256:" + "0" * 64, "id", "python-unittest", b""
            )
        self.assertEqual((status, code), ("indeterminate", None))
        self.assertIn("no se ejecutaron", summary)
        failed = mock.Mock(returncode=1, stdout=b"")
        with mock.patch.object(sandbox.subprocess, "run", return_value=failed):
            self.assertFalse(sandbox.engine_ready(["docker"], {}))


class DraftGuardTest(unittest.TestCase):
    def test_drafts_that_drop_rejections_or_break_syntax_are_discarded(self):
        files = {"src/inventory.js": {"text": JS_SOURCE}}
        ranges = {"src/inventory.js": [(1, 7)]}
        findings = [{"path": "src/inventory.js", "start_line": 2, "end_line": 4}]
        dropped = Edit.model_validate(
            {
                "path": "src/inventory.js",
                "start_line": 2,
                "end_line": 4,
                "replacement": "  if (item.available < quantity) {\n  }",
            }
        )
        reasons = []
        self.assertIsNone(
            verified_suggestion(dropped, ranges, findings, files, reasons)
        )
        self.assertIn("return/throw/raise", reasons[0])
        broken = Edit.model_validate(
            {
                "path": "src/inventory.js",
                "start_line": 2,
                "end_line": 4,
                "replacement": "  if (item.available < quantity {\n    return { ok: false };\n  }",
            }
        )
        self.assertIsNone(verified_suggestion(broken, ranges, findings, files, reasons))
        self.assertIn("JavaScript", reasons[-1])
        fixed = Edit.model_validate(
            {
                "path": "src/inventory.js",
                "start_line": 2,
                "end_line": 2,
                "replacement": "  if (item.available < quantity) {",
            }
        )
        self.assertEqual(
            verified_suggestion(fixed, ranges, findings, files)["start_line"], 2
        )
        self.assertIn(
            "Python", draft_problem("a.py", "return 1", "return 1", "def f(:\n")
        )
        self.assertIsNone(draft_problem("a.py", "x = 1", "x = 2", "x = 2\n"))
        original = '        existing = db.execute(\n            "SELECT 1",\n        ).fetchone()'
        cut = original.replace(").fetchone()", ").fetchone")
        self.assertIn("truncaba", draft_problem("a.txt", original, cut, cut))
        kept = original.replace('"SELECT 1"', '"SELECT 2"')
        self.assertIsNone(draft_problem("a.txt", original, kept, kept))


if __name__ == "__main__":
    unittest.main()

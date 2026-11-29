"""Run use-case acceptance checks against the actual local DevAgent stack."""

import argparse
import json
import os
import re
import shutil
import socket
import tempfile
import threading
import time
import unicodedata
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from urllib.parse import urlencode

import httpx
import uvicorn
from playwright.sync_api import Error, expect, sync_playwright

from devagent.api import create_app
from devagent.config import Settings
from devagent.git_source import git

FIXTURES = Path(__file__).with_name("use_case_fixtures")
PUBLIC_URL = "https://github.com/pallets/markupsafe.git"
PUBLIC_SHA = "297fc8e356e6836a62087949245d09a28e9f1b13"
ACCESS_CODE = "acceptance-fixture-session"
DONE = {"completed", "partial", "failed", "cancelled"}
QR_PATH = "attendance/repository.py"
NODE_PATH = "src/inventory.cjs"
MARKUP_PATH = "src/markupsafe/__init__.py"
QR_GOAL = (
    "Una persona registró asistencia por la mañana y el kiosco la marca como duplicada por la tarde. "
    "¿Qué ocurre entre attendance/service.py y attendance/repository.py? Explicá la causa, citá la consulta "
    "que decide el duplicado y proponé el cambio mínimo."
)
STOCK_GOAL = (
    "Un comercio tiene cuatro cuadernos en stock. Al reservar cuatro desde src/orders.cjs recibe "
    "insufficient_stock. Revisá src/inventory.cjs, identificá la comparación responsable y proponé "
    "una corrección que mantenga el rechazo si piden cinco."
)
MARKUP_GOAL = (
    "Me incorporo a MarkupSafe. Explicá en qué archivo se decide entre la extensión _speedups "
    "y el fallback Python _native. ¿Qué función utiliza esa implementación al convertir texto a Markup? "
    "Citá las líneas exactas de src/markupsafe/__init__.py."
)


class Workstation:
    def __init__(self, client):
        self.client = client

    def __call__(self, method, route, body=None, status=200):
        response = self.client.request(method, f"/v1{route}", json=body)
        assert response.status_code == status, (
            route,
            response.status_code,
            response.text[:400],
        )
        return response.json()

    def snapshot(self, source, *, sha=None, remote=False):
        return self(
            "POST",
            "/repositories",
            {"kind": "git" if remote else "local", "source": str(source), "sha": sha},
            201,
        )

    def launch_review(self, snapshot_id, goal=None):
        return self(
            "POST",
            "/agent-runs",
            {
                "snapshot_id": snapshot_id,
                "mode": "chat" if goal else "static",
                "goal": goal or "",
                "propose_fix": bool(goal),
            },
            202,
        )["run_id"]

    def read_file(self, snapshot_id, path, status=200):
        return self(
            "GET",
            f"/snapshots/{snapshot_id}/file?" + urlencode({"path": path}),
            status=status,
        )

    def review_result(self, run_id, expected_snapshot):
        prefix = "/agent-runs/" + run_id
        deadline = time.monotonic() + 400
        while time.monotonic() < deadline:
            run = self("GET", prefix)
            if run["status"] in DONE:
                break
            time.sleep(0.3)
        else:
            raise AssertionError("The local review did not reach a terminal state.")
        assert (
            run["snapshot_id"] == expected_snapshot["id"]
            and run["sha"] == expected_snapshot["sha"]
        )
        results = self("GET", prefix + "/findings")
        assert results["sha"] == expected_snapshot["sha"]
        findings = []
        for item in results["items"]:
            code = self.read_file(expected_snapshot["id"], item["path"])
            lines = code["text"].splitlines()
            assert code["sha"] == results["sha"]
            assert 0 < item["start_line"] <= item["end_line"] <= len(lines)
            actual = "\n".join(lines[item["start_line"] - 1 : item["end_line"]])[:3500]
            assert item["evidence"] == actual
            findings.append(
                {
                    key: item[key]
                    for key in (
                        "path",
                        "start_line",
                        "end_line",
                        "claim",
                        "classification",
                    )
                }
            )
        events = self("GET", prefix + "/events")["items"]
        draft = self("GET", prefix + "/suggestion")["item"]
        return {
            "run_id": run_id,
            "state": run["status"],
            "sha": run["sha"],
            "answer": run["answer"],
            "error": run["error"],
            "model": run["model"],
            "findings": findings,
            "model_deltas": sum(entry["tool"] == "model_delta" for entry in events),
            "draft_available": bool(draft),
            "draft": draft,
        }

    def submit_patch(self, run_id, edit, *, expected=None, verify_guard=False):
        prefix = "/agent-runs/" + run_id
        proposal = self("POST", prefix + "/patches", edit, 201)
        patches = self("GET", prefix + "/patches")["items"]
        patch = next(item for item in patches if item["id"] == proposal["id"])
        body = {"sha": patch["base_sha"], "hash": patch["hash"]}
        endpoint = "/patches/" + patch["id"]
        if (
            patch["status"] in {"validated", "failed"}
            and patch["test_id"]
            and not verify_guard
        ):
            execution = self("GET", "/test-runs/" + patch["test_id"])
            return {
                "patch_id": patch["id"],
                "sha": patch["base_sha"],
                "status": execution["status"],
                "exit_code": execution["exit_code"],
                "profile": execution["profile"],
                "ms": execution["elapsed_ms"],
                "reused_identical_diff": True,
            }
        if verify_guard:
            blocked = self("POST", endpoint + "/test", body, 409)["code"]
            assert blocked == "approval_required"
            stale = self(
                "POST", endpoint + "/approve", {**body, "hash": "0" * 64}, 409
            )["code"]
            assert stale == "patch_changed"
        assert self("POST", endpoint + "/approve", body)["status"] == "approved"
        if expected == "test_profile_unavailable":
            blocked = self("POST", endpoint + "/test", body, 422)
            assert blocked["code"] == expected
            return {
                "patch_id": patch["id"],
                "status": blocked["code"],
                "sha": patch["base_sha"],
            }
        response = self("POST", endpoint + "/test", body)
        execution = self("GET", "/test-runs/" + response["test_id"])
        assert execution["status"] == response["status"]
        if expected:
            assert execution["status"] == expected, execution
            assert execution["exit_code"] == (0 if expected == "completed" else 1), (
                execution
            )
        return {
            "patch_id": patch["id"],
            "sha": patch["base_sha"],
            "status": execution["status"],
            "exit_code": execution["exit_code"],
            "profile": execution["profile"],
            "ms": execution["elapsed_ms"],
        }

    def report(self, run_id):
        result = self.client.get(f"/v1/agent-runs/{run_id}/report")
        assert (
            result.is_success and "attachment" in result.headers["Content-Disposition"]
        )
        return result.text


def prepare_repository(root, fixture, name):
    target = root / name
    shutil.copytree(
        FIXTURES / fixture,
        target,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    for case in target.rglob("*.case"):
        case.rename(case.with_suffix(""))
    (target / ".env").write_text(
        "TEST_ONLY_EXCLUDED_VALUE=fixture-placeholder\n", encoding="utf-8"
    )
    git(
        target,
        "init",
        "--initial-branch=main",
        "--object-format=sha1",
        "--quiet",
        "--template=",
    )
    git(target, "-c", "core.autocrlf=false", "add", "--", ".")
    tree = git(target, "write-tree").decode().strip()
    identity = "Acceptance Fixture <fixture@example.invalid> 1704067200 +0000"
    commit = f"tree {tree}\nauthor {identity}\ncommitter {identity}\n\nVersioned acceptance fixture\n"
    sha = git(
        target, "hash-object", "-t", "commit", "-w", "--stdin", payload=commit.encode()
    )
    git(target, "update-ref", "refs/heads/main", sha.decode().strip())
    return target


def open_browser_case(page, origin, qr):
    page.goto(origin)
    page.get_by_label("Código de acceso").fill(ACCESS_CODE)
    page.get_by_role("button", name="Entrar a DevAgent").click()
    expect(page.get_by_text("Todavía no hay repositorios")).to_be_visible()
    page.get_by_role("button", name="Importar repositorio", exact=True).click()
    page.get_by_label("Ruta del repositorio").fill(str(qr))
    with page.expect_response(
        lambda response: (
            response.url.endswith("/v1/repositories")
            and response.request.method == "POST"
        )
    ) as response:
        page.get_by_role("button", name="Crear snapshot").click()
    assert response.value.status == 201
    snap = response.value.json()
    expect(page.get_by_role("heading", name="Explorador", exact=True)).to_be_visible()
    page.get_by_text("Módulos del repositorio", exact=True).click()
    expect(page.get_by_role("heading", name="attendance", exact=True)).to_be_visible()
    page.get_by_role("button", name="Crear índice semántico").click()
    expect(page.get_by_text(re.compile(r"\d+ fragmentos indexados"))).to_be_visible(
        timeout=40000
    )
    page.get_by_label("Tipo de búsqueda").select_option("hybrid")
    page.get_by_label("Buscar en el snapshot").fill(
        "repeated check-in for a participant in different sessions"
    )
    with page.expect_response(
        lambda result: (
            result.url.endswith("/search") and result.request.method == "POST"
        )
    ) as response:
        page.get_by_role("button", name="Buscar", exact=True).click()
    assert response.value.status == 200
    hits = [item["path"] for item in response.value.json()["items"]]
    assert QR_PATH in hits, hits
    page.get_by_role("link", name="Revisiones", exact=True).click()
    page.get_by_role("radio", name=re.compile("Consulta técnica")).check()
    page.get_by_label("Consulta", exact=True).fill(QR_GOAL)
    page.get_by_label("Pedir una propuesta de corrección").check()
    with page.expect_response(
        lambda result: (
            result.url.endswith("/v1/agent-runs") and result.request.method == "POST"
        )
    ) as response:
        page.get_by_role("button", name="Iniciar revisión").click()
    assert response.value.status == 202
    return snap, response.value.json()["run_id"], list(dict.fromkeys(hits))


def normalized(text):
    return "".join(
        ch
        for ch in unicodedata.normalize("NFD", text.casefold())
        if not unicodedata.combining(ch)
    )


def cite(review, path, source, needle):
    position = source[: source.index(needle)].count("\n") + 1
    return any(
        item["path"] == path and item["start_line"] <= position <= item["end_line"]
        for item in review["findings"]
    )


def outcome(review, root, path, needle, conditions):
    source = (root / path).read_text(encoding="utf-8")
    answer = normalized(
        " ".join(
            [
                review["answer"] or "",
                *(finding["claim"] for finding in review["findings"]),
            ]
        )
    )
    anchors = cite(review, path, source, needle)
    predicate = all(re.search(expression, answer) for expression in conditions)
    return {
        "status": "PASS" if anchors and predicate else "FAIL",
        "matches_expected_source": anchors,
        "matches_expected_concept": predicate,
        **review,
    }


def patch_for(source, path, first, last, after):
    start = source[: source.index(first)].count("\n") + 1
    end = source[: source.index(last)].count("\n") + 1
    return {"path": path, "start_line": start, "end_line": end, "replacement": after}


def choose_run(api, snapshot, review):
    if review["state"] in {"completed", "partial"}:
        return review["run_id"]
    identifier = api.launch_review(snapshot["id"])
    assert api.review_result(identifier, snapshot)["state"] == "completed"
    return identifier


def verification_patches(api, snapshot, repo, review, *, node=False, denied=False):
    path = NODE_PATH if node else QR_PATH
    original = (repo / path).read_bytes()
    before = original.decode()
    run_id = choose_run(api, snapshot, review)
    if node:
        line = "  if (item.available <= quantity) {"
        inert = patch_for(before, path, line, line, line + " // acceptance control")
        correction = patch_for(before, path, line, line, line.replace("<=", "<"))
    else:
        first = '            "SELECT 1 FROM attendance WHERE participant_id = ?",'
        last = "            (participant_id,),"
        inert = patch_for(before, path, first, first, first + "  # acceptance control")
        correction = patch_for(
            before,
            path,
            first,
            last,
            '            "SELECT 1 FROM attendance WHERE participant_id = ? AND session_id = ?",\n'
            "            (participant_id, session_id),",
        )
    negative = api.submit_patch(
        run_id,
        inert,
        expected="test_profile_unavailable" if denied else "failed",
        verify_guard=True,
    )
    if denied:
        return {"status": "PASS", "untrusted": negative}
    positive = api.submit_patch(run_id, correction, expected="completed")
    written_draft = None
    if review.get("draft"):
        if review["draft"] in (correction, inert):
            written_draft = (
                positive.copy() if review["draft"] == correction else negative.copy()
            )
        else:
            written_draft = api.submit_patch(run_id, review["draft"])
    report = api.report(run_id)
    assert snapshot["sha"] in report and positive["profile"] in report
    assert "Exit code: 0" in report and "Exit code: 1" in report
    assert (repo / path).read_bytes() == original
    assert api.read_file(snapshot["id"], path)["text"].replace(
        "\r\n", "\n"
    ) == before.replace("\r\n", "\n")
    return {
        "status": "PASS",
        "baseline": negative,
        "known_correction": positive,
        "model_draft": written_draft,
        "report_includes_both_results": True,
        "source_unchanged": True,
    }


def inspect_public(api):
    snapshot = api.snapshot(PUBLIC_URL, sha=PUBLIC_SHA, remote=True)
    assert snapshot["sha"] == PUBLIC_SHA
    modules = api("GET", f"/snapshots/{snapshot['id']}/architecture")
    assert modules["sha"] == PUBLIC_SHA
    assert {"src", "tests"} <= {row["name"] for row in modules["modules"]}
    code = api.read_file(snapshot["id"], MARKUP_PATH)
    assert {"escape", "Markup"} <= {symbol["name"] for symbol in code["symbols"]}
    review = api.review_result(api.launch_review(snapshot["id"], MARKUP_GOAL), snapshot)
    answer = normalized(
        " ".join(
            [review["answer"] or "", *(item["claim"] for item in review["findings"])]
        )
    )
    mentions_components = (
        "_speedups" in answer
        and "_native" in answer
        and "escape" in answer
        and "markup" in answer
        and bool(re.search(r"import|fallback|python", answer))
    )
    anchors = {
        "fallback_branch": cite(review, MARKUP_PATH, code["text"], "from ._native"),
        "conversion_return": cite(
            review, MARKUP_PATH, code["text"], "return Markup(_escape_inner(s))"
        )
        or cite(
            review, MARKUP_PATH, code["text"], "return Markup(_escape_inner(str(s)))"
        ),
    }
    return {
        "status": "PASS" if all(anchors.values()) and mentions_components else "FAIL",
        "files": snapshot["files"],
        "modules": sorted(x["name"] for x in modules["modules"]),
        "mentions_expected_components": mentions_components,
        "matches_expected_source": anchors,
        **review,
    }


def run_suite(root, origin):
    results = {}
    qr = prepare_repository(root, "qr-attendance", "qr-attendance")
    node = prepare_repository(root, "stock-reservation", "stock-reservation")
    denied = prepare_repository(root, "stock-reservation", "stock-untrusted")
    with httpx.Client(
        base_url=origin, headers={"Origin": origin}, timeout=60, trust_env=False
    ) as client:
        api = Workstation(client)

        def record(name, operation):
            try:
                value = operation()
            except (AssertionError, Error, httpx.HTTPError) as exc:
                value = {"status": "FAIL", "error": str(exc)[:1200]}
            results[name] = value

        assert api("GET", "/repositories", status=401)["code"] == "session_required"
        api("POST", "/session", {"code": ACCESS_CODE})
        assert api("GET", "/status")["ollama"]["state"] == "ready"

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(
                channel=os.getenv("DEVAGENT_BROWSER_CHANNEL", "msedge")
            )
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            qr_snap = qr_id = qr_review = None
            try:
                qr_snap, qr_id, hits = open_browser_case(page, origin, qr)
                qr_review = api.review_result(qr_id, qr_snap)
                finding = next(
                    (item for item in qr_review["findings"] if item["path"] == QR_PATH),
                    None,
                )
                assert finding, "The review did not return a repository citation."
                caption = f"{QR_PATH}:{finding['start_line']}–{finding['end_line']} · {qr_snap['sha'][:8]}"
                evidence = page.get_by_role("button", name=caption, exact=True)
                expect(evidence).to_be_visible(timeout=12000)
                evidence.click()
                expect(
                    page.get_by_role("heading", name=QR_PATH, exact=True)
                ).to_be_visible()
                page.get_by_role("link", name="Revisiones", exact=True).click()
                with page.expect_download() as download:
                    page.get_by_role("link", name="Informe", exact=True).click()
                assert qr_snap["sha"] in Path(download.value.path()).read_text(
                    encoding="utf-8"
                )
                results["qr_browser"] = {
                    "status": "PASS",
                    "searched": hits,
                    "browser": browser.version,
                    "opened_citation": True,
                    "downloaded_report": True,
                }
            except (AssertionError, Error) as exc:
                results["qr_browser"] = {"status": "FAIL", "error": str(exc)[:1200]}
                if not qr_snap:
                    qr_snap = api.snapshot(qr)
                    qr_id = api.launch_review(qr_snap["id"], QR_GOAL)
            finally:
                browser.close()
        qr_review = qr_review or api.review_result(qr_id, qr_snap)
        record(
            "uc02_qr_diagnosis",
            lambda: outcome(
                qr_review,
                qr,
                QR_PATH,
                "SELECT 1 FROM attendance WHERE participant_id",
                (
                    r"participante|participant_id",
                    r"sesion|turno|session_id",
                    r"solo|unicamente|ignora|sin |no (?:usa|incluye|considera|filtra)",
                ),
            ),
        )
        record(
            "uc03_qr_regression",
            lambda: verification_patches(api, qr_snap, qr, qr_review),
        )

        ns = api.snapshot(node)
        node_review = api.review_result(api.launch_review(ns["id"], STOCK_GOAL), ns)
        record(
            "uc04_stock_diagnosis",
            lambda: outcome(
                node_review,
                node,
                NODE_PATH,
                "item.available <= quantity",
                (
                    r"igual|exact|mismo|<=",
                    r"rechaz|insuficien|deneg",
                    r"stock|disponib|available",
                ),
            ),
        )
        record(
            "uc05_stock_regression",
            lambda: verification_patches(api, ns, node, node_review, node=True),
        )

        def safeguards():
            rejected = api.snapshot(denied)
            identifier = api.launch_review(rejected["id"])
            denied_review = api.review_result(identifier, rejected)
            disallowed = verification_patches(
                api, rejected, denied, denied_review, node=True, denied=True
            )
            assert (
                api(
                    "POST",
                    "/repositories",
                    {"kind": "local", "source": str(root.parent)},
                    422,
                )["code"]
                == "source_forbidden"
            )
            assert api.read_file(qr_snap["id"], ".env", 404)["code"] == "not_found"
            # The index must stay bound to committed content after a working-tree edit.
            path = qr / QR_PATH
            persisted = api.read_file(qr_snap["id"], QR_PATH)["text"]
            path.write_bytes(path.read_bytes() + b"\n# local-only edit\n")
            repeated = api.snapshot(qr)
            assert repeated["id"] == qr_snap["id"] and repeated["sha"] == qr_snap["sha"]
            assert api.read_file(qr_snap["id"], QR_PATH)["text"] == persisted
            assert qr_snap["sha"] in api.report(qr_id)
            return {
                "status": "PASS",
                "untrusted_sandbox": disallowed["untrusted"],
                "anonymous_http": 401,
                "outside_root_http": 422,
                "excluded_file_http": 404,
                "read_only_snapshot": True,
            }

        record("uc06_safeguards", safeguards)
        record("uc01_public_onboarding", lambda: inspect_public(api))

    drafts = {}
    for language, key in (
        ("python", "uc03_qr_regression"),
        ("node", "uc05_stock_regression"),
    ):
        result = results[key]
        draft = result.get("model_draft")
        drafts[language] = draft["status"] if draft else "missing"
    results["model_drafts"] = {
        "status": "PASS"
        if all(value == "completed" for value in drafts.values())
        else "FAIL",
        "outcomes": drafts,
    }
    return results, qr_review


@contextmanager
def serve(settings, code):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        app = create_app(replace(settings, port=port), code)
        server = uvicorn.Server(
            uvicorn.Config(
                app, access_log=False, log_level="error", proxy_headers=False
            )
        )
        thread = threading.Thread(
            target=server.run, kwargs={"sockets": [listener]}, daemon=True
        )
        thread.start()
        try:
            until = time.monotonic() + 10
            while not server.started and thread.is_alive() and time.monotonic() < until:
                time.sleep(0.05)
            assert server.started
            yield f"http://127.0.0.1:{port}"
        finally:
            server.should_exit = True
            thread.join(timeout=10)


def recover_saved_review(origin, code, initial):
    with httpx.Client(
        base_url=origin, headers={"Origin": origin}, timeout=10, trust_env=False
    ) as client:
        api = Workstation(client)
        endpoint = "/agent-runs/" + initial["run_id"]
        assert api("GET", endpoint, status=401)["code"] == "session_required"
        api("POST", "/session", {"code": code})
        restored = api("GET", endpoint)
        report = api.report(initial["run_id"])
        assert (restored["sha"], restored["status"]) == (
            initial["sha"],
            initial["state"],
        )
        assert (
            restored["sha"] in report
            and "Exit code: 0" in report
            and "Exit code: 1" in report
        )
        return {"status": "PASS", "sha": restored["sha"], "report_after_restart": True}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--python-image", required=True)
    parser.add_argument("--node-image", required=True)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--max-context", type=int, default=8192)
    args = parser.parse_args()

    with tempfile.TemporaryDirectory(prefix="devagent-acceptance-") as temp:
        root = Path(temp).resolve()
        settings = Settings(
            root / "data",
            repo_root=root,
            remotes=(PUBLIC_URL,),
            test_image=args.python_image,
            node_test_image=args.node_image,
            trusted_tests=(
                (str(root / "qr-attendance"), "python-unittest"),
                (str(root / "stock-reservation"), "node-test"),
            ),
            max_context=args.max_context,
        )
        with serve(settings, ACCESS_CODE) as origin:
            results, initial = run_suite(root, origin)
        next_code = "acceptance-restart-fixture"
        try:
            with serve(settings, next_code) as origin:
                results["restart"] = recover_saved_review(origin, next_code, initial)
        except (AssertionError, httpx.HTTPError) as exc:
            results["restart"] = {"status": "FAIL", "error": str(exc)[:1200]}

    serialized = json.dumps(results, ensure_ascii=False, indent=2)
    if args.output:
        args.output.write_text(serialized + "\n", encoding="utf-8")
    print(json.dumps({name: result["status"] for name, result in results.items()}))
    if any(result["status"] != "PASS" for result in results.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()

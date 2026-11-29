"""Loopback API, authenticated workbench and defensive review workflow."""

import asyncio
import hashlib
import json
import logging
import re
import secrets
import threading
import time
from collections import deque
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
from uuid import UUID

from fastapi import FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import (
    FileResponse,
    JSONResponse,
    PlainTextResponse,
    StreamingResponse,
)
from pydantic import BaseModel, ConfigDict, Field
from starlette.exceptions import HTTPException
from starlette.staticfiles import StaticFiles

from .config import Problem
from .fixture import FILES
from .git_source import (
    SECRET,
    index_source,
    label_for,
    local_source,
    remote_allowed,
    safe_path,
)
from .ollama import Ollama
from .review import patch_file, search, suggested_edit, unified_diff
from .sandbox import archive_snapshot, profile_for, run_tests
from .semantic import build_index, fuse, get_index, semantic_search
from .store import (
    OWNER,
    Store,
    append_event,
    object_row,
    prepare_files,
    recover_tests,
    uid,
)
from .worker import TERMINAL, ReviewWorker

WEB = Path(__file__).resolve().parent / "web"
LOGGER = logging.getLogger("devagent.api")


UUID_SEGMENT = re.compile(
    r"/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}(?=/|$)"
)


def route_label(path):
    """Route template for logs: identifiers are replaced and queries never logged."""
    return UUID_SEGMENT.sub("/{id}", path)[:120]


def markdown_text(value):
    return re.sub(r"([\\`*_{}\[\]<>#!|])", r"\\\1", " ".join(str(value).split()))


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)


class Access(Body):
    code: str = Field(min_length=8, max_length=128)


class SnapshotInput(Body):
    sha: str | None = Field(default=None, pattern=r"^[0-9a-f]{40}$")


class ImportInput(SnapshotInput):
    kind: Literal["demo", "local", "git"]
    source: str = Field(default="", max_length=1000)


class SearchInput(Body):
    query: str = Field(min_length=1, max_length=200)
    limit: int = Field(default=35, ge=1, le=50)
    strategy: Literal["text", "semantic", "hybrid"] = "text"


class RunInput(Body):
    snapshot_id: UUID
    mode: Literal["static", "chat"] = "static"
    goal: str = Field(default="", max_length=600)
    max_steps: int = Field(default=8, ge=1, le=8)
    propose_fix: bool = False
    deep_review: bool = False


class PatchInput(Body):
    path: str = Field(min_length=1, max_length=500)
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)
    replacement: str = Field(max_length=16000)


class ApprovalInput(Body):
    sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    decision: Literal["approved", "rejected"] = "approved"


def create_app(settings, access_code, *, embedded_worker=True, provider=None):
    store = Store(settings.data)
    provider = provider or Ollama(settings)
    lock = threading.Lock()
    import_slot = threading.BoundedSemaphore(1)
    sessions = {}
    attempts = deque(maxlen=20)

    @asynccontextmanager
    async def lifespan(_app):
        stop = threading.Event()
        thread = None
        if embedded_worker:
            worker = ReviewWorker(store, provider)
            thread = threading.Thread(
                target=worker.serve, args=(stop,), name="devagent-worker", daemon=True
            )
            thread.start()
        try:
            yield
        finally:
            stop.set()
            if thread is not None:
                await asyncio.to_thread(thread.join, 2)

    app = FastAPI(
        title="DevAgent",
        version="1.0.0",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )

    def error(request, status, code, message):
        return JSONResponse(
            {
                "code": code,
                "message": message,
                "request_id": request.state.request_id,
                "details": None,
            },
            status_code=status,
        )

    @app.exception_handler(Problem)
    async def problem_handler(request, exc):
        return error(request, exc.status, exc.code, exc.message)

    @app.exception_handler(RequestValidationError)
    async def validation_handler(request, _exc):
        return error(
            request,
            422,
            "invalid_input",
            "Revisá los campos y el formato de la solicitud.",
        )

    @app.exception_handler(HTTPException)
    async def http_handler(request, exc):
        return error(
            request,
            exc.status_code,
            "http_error",
            "La ruta o el método solicitado no está disponible.",
        )

    def session_digest(token):
        return hashlib.sha256(token.encode()).hexdigest()

    def authorized(request):
        token = request.cookies.get("devagent_session", "")
        with lock:
            return sessions.get(session_digest(token), 0) > time.monotonic()

    @app.middleware("http")
    async def boundary(request, call_next):
        request.state.request_id = uid()
        started = time.perf_counter()
        host = request.headers.get("host", "")
        hosts = {f"127.0.0.1:{settings.port}", f"localhost:{settings.port}"}
        if settings.port == 80:
            hosts.update({"127.0.0.1", "localhost"})
        path = request.url.path
        method = request.method
        if host not in hosts:
            response = error(
                request, 400, "invalid_host", "Usá la dirección local de DevAgent."
            )
        elif (
            method not in {"GET", "HEAD"}
            and request.headers.get("origin") != f"http://{host}"
        ):
            response = error(
                request,
                403,
                "invalid_origin",
                "La solicitud debe originarse en el espacio local.",
            )
        elif method not in {"GET", "HEAD"} and (
            request.headers.get("transfer-encoding")
            or not request.headers.get("content-length", "0").isdigit()
            or len(request.headers.get("content-length", "0")) > 6
            or int(request.headers.get("content-length", "0")) > 128_000
        ):
            response = error(
                request,
                413,
                "request_limit",
                "La solicitud supera el tamaño permitido.",
            )
        elif (
            path.startswith("/v1/")
            and path != "/v1/session"
            and not authorized(request)
        ):
            response = error(
                request,
                401,
                "session_required",
                "Ingresá el código de la terminal para continuar.",
            )
        else:
            try:
                response = await call_next(request)
            except Exception as exc:  # noqa: BLE001 - keep unexpected request data out of logs
                LOGGER.error(
                    "request_failed request_id=%s error_type=%s",
                    request.state.request_id,
                    type(exc).__name__,
                )
                response = error(
                    request,
                    500,
                    "internal_error",
                    "Ocurrió un error interno. Reintentá la operación.",
                )
        LOGGER.info(
            json.dumps(
                {
                    "event": "request",
                    "request_id": request.state.request_id,
                    "method": method,
                    "route": route_label(path),
                    "status": response.status_code,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 1),
                }
            )
        )
        response.headers["X-Request-ID"] = request.state.request_id
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
            "connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
        )
        return response

    @app.get("/", include_in_schema=False)
    def home():
        return FileResponse(WEB / "index.html", media_type="text/html")

    @app.get("/v1/openapi.json", include_in_schema=False)
    def openapi():
        return app.openapi()

    @app.get("/v1/session")
    def session(request: Request):
        return {"authenticated": authorized(request)}

    @app.post("/v1/session")
    def login(body: Access):
        now = time.monotonic()
        with lock:
            while attempts and attempts[0] < now - 60:
                attempts.popleft()
            if len(attempts) >= 10:
                raise Problem(
                    429, "login_limited", "Esperá un minuto antes de reintentar."
                )
            if not secrets.compare_digest(
                body.code.strip().encode(), access_code.encode()
            ):
                attempts.append(now)
                raise Problem(
                    401, "invalid_access_code", "El código no coincide con la terminal."
                )
            for digest in [
                digest for digest, expiry in sessions.items() if expiry <= now
            ]:
                del sessions[digest]
            if len(sessions) >= 24:
                sessions.pop(next(iter(sessions)))
            token = secrets.token_urlsafe(32)
            sessions[session_digest(token)] = now + 12 * 60 * 60
        response = JSONResponse({"authenticated": True})
        response.set_cookie(
            "devagent_session",
            token,
            httponly=True,
            samesite="strict",
            max_age=12 * 60 * 60,
        )
        return response

    @app.delete("/v1/session")
    def logout(request: Request):
        with lock:
            sessions.pop(
                session_digest(request.cookies.get("devagent_session", "")), None
            )
        response = JSONResponse({"authenticated": False})
        response.delete_cookie("devagent_session")
        return response

    @app.get("/v1/status")
    def status():
        return {
            "api": "ready",
            "ollama": provider.health(),
            "sandbox": bool(settings.test_image or settings.node_test_image),
            "trusted_test_profiles": sorted(
                {profile for _, profile in settings.trusted_tests}
            ),
            "local_import": settings.repo_root is not None,
            "remote_import": bool(settings.remotes),
            "private_import": bool(settings.private_remote and settings.git_token),
        }

    @app.get("/v1/repositories")
    def repositories():
        with store.connect() as db:
            return {"items": store.repositories(db)}

    def add_snapshot(kind, raw, sha, repo_id=None):
        if not import_slot.acquire(blocking=False):
            raise Problem(429, "import_busy", "Ya hay una importación en curso.")
        try:
            source = "" if kind == "demo" else raw.strip()
            if kind == "local":
                source = str(local_source(settings, source))
            if kind == "git":
                remote_allowed(settings, source)
            commit, files = index_source(settings, kind, source, sha)
            if not files:
                raise Problem(
                    422,
                    "empty_snapshot",
                    "El commit no contiene archivos de texto admitidos.",
                )
            prepare_files(files)
            with store.connect(write=True) as db:
                snap = store.publish(
                    db, kind, source, label_for(kind, source), commit, files, repo_id
                )
            return {**snap, "files": len(files)}
        finally:
            import_slot.release()

    @app.post("/v1/repositories", status_code=201)
    def import_repository(body: ImportInput):
        if body.kind != "demo" and not body.source.strip():
            raise Problem(422, "source_required", "Indicá la ruta local o la URL Git.")
        return add_snapshot(body.kind, body.source, body.sha)

    @app.post("/v1/repositories/{identifier}/snapshots", status_code=201)
    def import_snapshot(identifier: UUID, body: SnapshotInput):
        with store.connect() as db:
            repo = store.repo(db, str(identifier))
        return add_snapshot(repo["kind"], repo["source"], body.sha, str(identifier))

    @app.delete("/v1/repositories/{identifier}")
    def remove_repository(identifier: UUID):
        with store.connect(write=True) as db:
            repo = store.repo(db, str(identifier))
            busy = db.execute(
                """SELECT 1 FROM snapshots s JOIN runs a ON a.snapshot_id=s.id
                LEFT JOIN patches p ON p.run_id=a.id WHERE s.repo_id=? AND
                (a.status='queued' OR a.lease_until IS NOT NULL OR p.status='testing')""",
                (repo["id"],),
            ).fetchone()
            if busy:
                raise Problem(
                    409,
                    "repository_busy",
                    "Esperá a que terminen las operaciones en curso.",
                )
            db.execute(
                "DELETE FROM repositories WHERE id=? AND owner=?", (repo["id"], OWNER)
            )
        return {"deleted": True}

    @app.get("/v1/snapshots/{identifier}/files")
    def list_files(identifier: UUID):
        with store.connect() as db:
            snap = store.snapshot(db, str(identifier))
            files = [
                dict(row)
                for row in db.execute(
                    "SELECT path, hash FROM files WHERE snapshot_id=? ORDER BY path",
                    (snap["id"],),
                )
            ]
        return {"snapshot": snap, "items": files}

    def file_record(db, snapshot_id, path):
        return object_row(
            db.execute(
                "SELECT path,text,hash,symbols FROM files WHERE snapshot_id=? AND path=?",
                (snapshot_id, safe_path(path)),
            )
        )

    @app.get("/v1/snapshots/{identifier}/file")
    def file_detail(identifier: UUID, path: str = Query(min_length=1, max_length=500)):
        with store.connect() as db:
            snap = store.snapshot(db, str(identifier))
            item = file_record(db, snap["id"], path)
        return {**item, "symbols": json.loads(item["symbols"]), "sha": snap["sha"]}

    @app.get("/v1/snapshots/{identifier}/symbols")
    def list_symbols(
        identifier: UUID,
        offset: int = Query(0, ge=0, le=1_000_000),
        limit: int = Query(50, ge=1, le=100),
    ):
        with store.connect() as db:
            snap = store.snapshot(db, str(identifier))
            cursor = db.execute(
                "SELECT path,symbols FROM files WHERE snapshot_id=? ORDER BY path",
                (snap["id"],),
            )
            entries = (
                {**symbol, "path": row["path"]}
                for row in cursor
                for symbol in json.loads(row["symbols"])
            )
            from itertools import islice

            page = list(islice(entries, offset, offset + limit + 1))
        return {
            "sha": snap["sha"],
            "items": page[:limit],
            "next": offset + limit if len(page) > limit else None,
        }

    @app.get("/v1/snapshots/{identifier}/architecture")
    def snapshot_architecture(identifier: UUID):
        with store.connect() as db:
            snap = store.snapshot(db, str(identifier))
            modules = {}
            files = db.execute(
                "SELECT path,symbols FROM files WHERE snapshot_id=? ORDER BY path",
                (snap["id"],),
            )
            for file in files:
                path = file["path"]
                root, sep, _ = path.partition("/")
                name = root if sep else "."
                item = modules.setdefault(
                    name, {"name": name, "files": 0, "symbols": 0, "references": []}
                )
                item["files"] += 1
                entries = json.loads(file["symbols"])
                item["symbols"] += len(entries)
                if len(item["references"]) < 4:
                    sample = entries[0] if entries else {"name": path, "start_line": 1}
                    item["references"].append(
                        {
                            "path": path,
                            "symbol": sample["name"],
                            "line": sample["start_line"],
                        }
                    )
        return {
            "sha": snap["sha"],
            "modules": list(modules.values())[:100],
            "truncated": len(modules) > 100,
        }

    @app.post("/v1/snapshots/{identifier}/search")
    def search_snapshot(identifier: UUID, body: SearchInput):
        query = body.query.strip()
        if not query:
            raise Problem(422, "empty_query", "Escribí un término para buscar.")
        with store.connect() as db:
            snap = store.snapshot(db, str(identifier))
            files = db.execute(
                "SELECT path,text FROM files WHERE snapshot_id=? ORDER BY path",
                (snap["id"],),
            )
            items = (
                search(files, query, body.limit) if body.strategy != "semantic" else []
            )
        if body.strategy != "text":
            with store.embedding_slot():
                semantic = semantic_search(
                    store, provider, snap["id"], query, body.limit
                )
            items = fuse(items, semantic, body.limit)
        return {"sha": snap["sha"], "items": items}

    @app.get("/v1/snapshots/{identifier}/semantic-index")
    def semantic_index_status(identifier: UUID):
        with store.connect() as db:
            snap = store.snapshot(db, str(identifier))
            index = get_index(db, snap["id"])
        return {
            "index": index,
            "configured": bool(settings.embedding_model),
            "model": settings.embedding_model,
        }

    @app.post("/v1/snapshots/{identifier}/semantic-index")
    def semantic_index_build(identifier: UUID):
        with store.connect() as db:
            snap = store.snapshot(db, str(identifier))
        return {"index": build_index(store, provider, snap["id"])}

    @app.get("/v1/agent-runs")
    def list_runs(snapshot_id: UUID | None = None):
        with store.connect() as db:
            identifier = str(snapshot_id) if snapshot_id else None
            if identifier:
                store.snapshot(db, identifier)
            return {
                "items": [
                    dict(row)
                    for row in db.execute(
                        """SELECT a.id,a.mode,a.goal,a.status,a.created,a.snapshot_id,s.sha,r.name FROM runs a
                   JOIN snapshots s ON s.id=a.snapshot_id JOIN repositories r ON r.id=s.repo_id
                   WHERE r.owner=? AND (? IS NULL OR a.snapshot_id=?) ORDER BY a.created DESC,a.rowid DESC LIMIT 100""",
                        (OWNER, identifier, identifier),
                    )
                ]
            }

    @app.post("/v1/agent-runs", status_code=202)
    def start_run(body: RunInput):
        goal = body.goal.strip()
        if body.mode == "chat" and not goal:
            raise Problem(422, "goal_required", "Ingresá una consulta para el modelo.")
        if SECRET.search(goal):
            raise Problem(
                422,
                "sensitive_goal",
                "La consulta parece contener un secreto. Quitalo e intentá nuevamente.",
            )
        goal = goal or "Revisión estática de calidad"
        want_fix = body.mode == "chat" and body.propose_fix
        deep_review = body.mode == "chat" and body.deep_review
        if body.mode == "chat" and provider.health()["state"] != "ready":
            raise Problem(
                503,
                "ollama_unavailable",
                "Iniciá Ollama y descargá el modelo configurado.",
            )
        with store.connect(write=True) as db:
            snap = store.snapshot(db, str(body.snapshot_id))
            existing = db.execute(
                """SELECT id,status FROM runs WHERE snapshot_id=? AND mode=? AND goal=?
               AND steps=? AND want_fix=? AND deep_review=? AND status IN ('queued','running')""",
                (snap["id"], body.mode, goal, body.max_steps, want_fix, deep_review),
            ).fetchone()
            if existing:
                return {"run_id": existing["id"], "status": existing["status"]}
            if (
                db.execute(
                    "SELECT count(*) FROM runs WHERE status IN ('queued','running')"
                ).fetchone()[0]
                >= 6
            ):
                raise Problem(
                    429,
                    "queue_full",
                    "La cola admite hasta seis revisiones simultáneas.",
                )
            if db.execute("SELECT count(*) FROM runs").fetchone()[0] >= 500:
                raise Problem(
                    429,
                    "workspace_limit",
                    "El espacio alcanzó el máximo de 500 revisiones.",
                )
            run_id = uid()
            db.execute(
                "INSERT INTO runs(id,snapshot_id,mode,goal,steps,want_fix,deep_review,status) VALUES (?,?,?,?,?,?,?,'queued')",
                (
                    run_id,
                    snap["id"],
                    body.mode,
                    goal,
                    body.max_steps,
                    want_fix,
                    deep_review,
                ),
            )
            append_event(db, run_id, "queue", "La solicitud entró en la cola local.")
        return {"run_id": run_id, "status": "queued"}

    @app.get("/v1/agent-runs/{identifier}")
    def detail_run(identifier: UUID):
        with store.connect() as db:
            run = store.run(db, str(identifier))
            snapshot = store.snapshot(db, run["snapshot_id"])
            repository = store.repo(db, snapshot["repo_id"])
        return {
            **run,
            "test_profile": profile_for(
                settings, repository["kind"], repository["source"]
            ),
        }

    @app.post("/v1/agent-runs/{identifier}/cancel")
    def cancel_run(identifier: UUID):
        with store.connect(write=True) as db:
            run = store.run(db, str(identifier))
            if run["status"] == "cancelled":
                return {"status": "cancelled"}
            if run["status"] in TERMINAL:
                raise Problem(409, "run_finished", "La revisión ya terminó.")
            db.execute("UPDATE runs SET status='cancelled' WHERE id=?", (run["id"],))
            append_event(db, run["id"], "cancel", "La revisión se canceló.")
        return {"status": "cancelled"}

    def events_page(identifier, after):
        with store.connect() as db:
            run = store.run(db, identifier)
            items = [
                dict(item)
                for item in db.execute(
                    "SELECT seq,tool,message,created FROM events WHERE run_id=? AND seq>? ORDER BY seq LIMIT 100",
                    (identifier, after),
                )
            ]
        return items, run["status"]

    @app.get("/v1/agent-runs/{identifier}/events")
    async def events(
        identifier: UUID,
        request: Request,
        after: int = Query(0, ge=0, le=10000),
        stream: bool = False,
    ):
        key = str(identifier)
        if not stream:
            items, state = await asyncio.to_thread(events_page, key, after)
            return {"items": items, "status": state}
        header = request.headers.get("last-event-id", "")
        if header.isascii() and header.isdigit() and len(header) <= 5:
            after = max(after, int(header))
        await asyncio.to_thread(events_page, key, after)

        async def generate():
            cursor = after
            while authorized(request) and not await request.is_disconnected():
                try:
                    items, state = await asyncio.to_thread(events_page, key, cursor)
                except Problem:
                    return
                for item in items:
                    cursor = item["seq"]
                    yield f"id: {cursor}\ndata: {json.dumps(item, ensure_ascii=False)}\n\n"
                if state in TERMINAL and len(items) < 100:
                    yield f"event: settled\ndata: {json.dumps(state)}\n\n"
                    return
                await asyncio.sleep(0.45)

        return StreamingResponse(generate(), media_type="text/event-stream")

    def tool_calls_for(db, run_id):
        return [
            {**dict(item), "args": json.loads(item["args"])}
            for item in db.execute(
                """SELECT attempt,step_number,tool,args,status,summary,duration_ms,created
                FROM tool_calls WHERE run_id=? ORDER BY attempt,step_number""",
                (run_id,),
            )
        ]

    @app.get("/v1/agent-runs/{identifier}/tool-calls")
    def run_tool_calls(identifier: UUID):
        with store.connect() as db:
            run = store.run(db, str(identifier))
            items = tool_calls_for(db, run["id"])
        return {"max_steps": run["steps"], "items": items}

    @app.get("/v1/agent-runs/{identifier}/findings")
    def run_findings(identifier: UUID):
        with store.connect() as db:
            run = store.run(db, str(identifier))
            items = [
                dict(item)
                for item in db.execute(
                    "SELECT * FROM findings WHERE run_id=? ORDER BY rowid", (run["id"],)
                )
            ]
        return {"sha": run["sha"], "items": items}

    def patches_for(db, run_id):
        return [
            dict(item)
            for item in db.execute(
                """SELECT p.id,p.path,p.base_sha,p.hash,p.diff,p.status,p.created,t.id AS test_id,
               t.status AS test_status,t.summary AS test_summary,t.exit_code,t.elapsed_ms,t.profile AS test_profile
               FROM patches p LEFT JOIN test_runs t ON t.id=(SELECT x.id FROM test_runs x
               WHERE x.patch_id=p.id ORDER BY x.created DESC LIMIT 1)
               WHERE p.run_id=? ORDER BY p.rowid DESC""",
                (run_id,),
            )
        ]

    @app.get("/v1/agent-runs/{identifier}/patches")
    def list_patches(identifier: UUID):
        with store.connect() as db:
            run = store.run(db, str(identifier))
            return {"items": patches_for(db, run["id"])}

    @app.get("/v1/agent-runs/{identifier}/suggestion")
    def suggestion(identifier: UUID):
        with store.connect() as db:
            run = store.run(db, str(identifier))
            if run["suggestion"]:
                return {"item": json.loads(run["suggestion"])}
            if run["kind"] != "demo" or run["status"] != "completed":
                return {"item": None}
            source = file_record(db, run["snapshot_id"], "attendance.py")
        return {
            "item": {
                "path": source["path"],
                **suggested_edit(source["path"], source["text"]),
            }
        }

    @app.post("/v1/agent-runs/{identifier}/patches", status_code=201)
    def propose_patch(identifier: UUID, body: PatchInput):
        if SECRET.search(body.replacement):
            raise Problem(
                422, "sensitive_patch", "El reemplazo parece contener un secreto."
            )
        with store.connect(write=True) as db:
            run = store.run(db, str(identifier))
            if run["status"] not in {"completed", "partial"}:
                raise Problem(
                    409,
                    "review_required",
                    "Completá la revisión antes de preparar un diff.",
                )
            item = file_record(db, run["snapshot_id"], body.path)
            diff, after, digest = patch_file(
                item["path"],
                item["text"],
                body.start_line,
                body.end_line,
                body.replacement,
            )
            existing = db.execute(
                "SELECT id,status FROM patches WHERE run_id=? AND hash=?",
                (run["id"], digest),
            ).fetchone()
            if existing:
                return dict(existing)
            if (
                db.execute(
                    "SELECT count(*) FROM patches WHERE run_id=?", (run["id"],)
                ).fetchone()[0]
                >= 20
            ):
                raise Problem(
                    429, "patch_limit", "Una revisión admite hasta 20 propuestas."
                )
            patch_id = uid()
            db.execute(
                """INSERT INTO patches(id,run_id,path,base_sha,base_hash,diff,hash,replacement,status)
                          VALUES (?,?,?,?,?,?,?,?,'proposed')""",
                (
                    patch_id,
                    run["id"],
                    item["path"],
                    run["sha"],
                    item["hash"],
                    diff,
                    digest,
                    after,
                ),
            )
        return {"id": patch_id, "status": "proposed"}

    def matched_patch(db, identifier, body):
        patch = store.patch(db, identifier)
        item = file_record(db, patch["snapshot_id"], patch["path"])
        if (
            body.sha != patch["base_sha"]
            or body.hash != patch["hash"]
            or patch["sha"] != patch["base_sha"]
            or item["hash"] != patch["base_hash"]
            or hashlib.sha256(patch["diff"].encode()).hexdigest() != patch["hash"]
            or unified_diff(patch["path"], item["text"], patch["replacement"])
            != patch["diff"]
        ):
            raise Problem(
                409,
                "patch_changed",
                "El SHA o el hash ya no coincide con el diff revisado.",
            )
        return patch

    @app.post("/v1/patches/{identifier}/approve")
    def approve(identifier: UUID, body: ApprovalInput):
        with store.connect(write=True) as db:
            patch = matched_patch(db, str(identifier), body)
            if patch["status"] != "proposed":
                raise Problem(
                    409,
                    "decision_conflict",
                    "La propuesta ya tiene una decisión registrada.",
                )
            db.execute(
                "INSERT INTO approvals(patch_id,owner,sha,hash,decision) VALUES (?,?,?,?,?)",
                (patch["id"], OWNER, body.sha, body.hash, body.decision),
            )
            db.execute(
                "UPDATE patches SET status=? WHERE id=?", (body.decision, patch["id"])
            )
        return {"status": body.decision}

    @app.post("/v1/patches/{identifier}/test")
    def test_patch(identifier: UUID, body: ApprovalInput):
        with store.connect(write=True) as db:
            recover_tests(db, time.time() - 90)
        with store.connect(write=True) as db:
            patch = matched_patch(db, str(identifier), body)
            approval = db.execute(
                """SELECT 1 FROM approvals WHERE patch_id=? AND owner=? AND sha=? AND hash=?
                                   AND decision='approved'""",
                (patch["id"], OWNER, body.sha, body.hash),
            ).fetchone()
            if (
                not approval
                or body.decision != "approved"
                or patch["status"] not in {"approved", "failed"}
            ):
                raise Problem(
                    409,
                    "approval_required",
                    "Se requiere una aprobación vigente del diff.",
                )
            profile = profile_for(settings, patch["kind"], patch["source"])
            if profile is None:
                raise Problem(
                    422,
                    "test_profile_unavailable",
                    "Autorizá este repositorio y su perfil en DEVAGENT_TRUSTED_TEST_REPOS.",
                )
            if profile == "fixture":
                edit = suggested_edit("attendance.py", FILES["attendance.py"])
                _, expected, _ = patch_file(
                    "attendance.py",
                    FILES["attendance.py"],
                    edit["start_line"],
                    edit["end_line"],
                    edit["replacement"],
                )
                if patch["path"] != "attendance.py" or patch["replacement"] != expected:
                    raise Problem(
                        422,
                        "test_profile_unavailable",
                        "El perfil de demostración admite la corrección original de la demo.",
                    )
            image = (
                settings.node_test_image
                if profile == "node-test"
                else settings.test_image
            )
            if not image:
                raise Problem(
                    503,
                    "sandbox_disabled",
                    "Configurá la imagen local de pruebas para habilitar el sandbox.",
                )
            if db.execute("SELECT 1 FROM test_runs WHERE status='running'").fetchone():
                raise Problem(429, "sandbox_busy", "Ya hay una prueba en ejecución.")
            files = {
                row["path"]: row["text"]
                for row in db.execute(
                    "SELECT path,text FROM files WHERE snapshot_id=?",
                    (patch["snapshot_id"],),
                )
            }
            files[patch["path"]] = patch["replacement"]
            payload = archive_snapshot(files, profile)
            test_id = uid()
            db.execute("UPDATE patches SET status='testing' WHERE id=?", (patch["id"],))
            db.execute(
                """INSERT INTO test_runs(id,patch_id,status,image,summary,created,profile)
                          VALUES (?,?,'running',?,'Prueba en ejecución.',?,?)""",
                (test_id, patch["id"], image, time.time(), profile),
            )
        outcome, summary, code, elapsed = run_tests(image, test_id, profile, payload)
        with store.connect(write=True) as db:
            updated = db.execute(
                """UPDATE test_runs SET status=?,summary=?,exit_code=?,elapsed_ms=?
                                    WHERE id=? AND status='running'""",
                (outcome, summary, code, elapsed, test_id),
            )
            if updated.rowcount:
                db.execute(
                    "UPDATE patches SET status=? WHERE id=?",
                    ("validated" if outcome == "completed" else "failed", patch["id"]),
                )
        return {"test_id": test_id, "status": outcome, "summary": summary}

    @app.get("/v1/test-runs/{identifier}")
    def test_detail(identifier: UUID):
        with store.connect() as db:
            row = object_row(
                db.execute(
                    """SELECT t.* FROM test_runs t JOIN patches p ON p.id=t.patch_id
                    JOIN runs a ON a.id=p.run_id JOIN snapshots s ON s.id=a.snapshot_id
                    JOIN repositories r ON r.id=s.repo_id WHERE t.id=? AND r.owner=?""",
                    (str(identifier), OWNER),
                )
            )
        return row

    @app.get("/v1/agent-runs/{identifier}/report")
    def report(identifier: UUID):
        with store.connect() as db:
            run = store.run(db, str(identifier))
            findings = db.execute(
                "SELECT * FROM findings WHERE run_id=? ORDER BY rowid", (run["id"],)
            ).fetchall()
            patches = patches_for(db, run["id"])
            calls = tool_calls_for(db, run["id"])
            events = db.execute(
                "SELECT * FROM events WHERE run_id=? AND tool NOT IN ('model_delta','model_reset') ORDER BY seq",
                (run["id"],),
            ).fetchall()
        output = [
            "# DevAgent report",
            "",
            f"Repository: {markdown_text(run['name'])}",
            f"Commit: {run['sha']}",
            f"Mode: {run['mode']}",
            f"Status: {run['status']}",
            f"Goal: {markdown_text(run['goal'])}",
        ]
        if run["model"]:
            output.extend(
                [f"Model: {run['model']}", f"Prompt: {run['prompt_version']}"]
            )
        if run["answer"] or run["error"]:
            output.extend(
                [
                    "",
                    "## Outcome",
                    "",
                    markdown_text(run["answer"] or ""),
                    markdown_text(run["error"] or ""),
                ]
            )
        output.extend(["", "## Findings", ""])
        for f in findings:
            citation = (
                f"- [{f['severity']} · {f['classification']}] {markdown_text(f['path'])}:"
                f"{f['start_line']}–{f['end_line']} @ {run['sha']}: {markdown_text(f['claim'])}"
            )
            output.extend(
                [
                    citation,
                    "",
                    *("      " + line for line in f["evidence"].splitlines()),
                    "",
                ]
            )
        if not findings:
            output += ["No findings were recorded."]
        output += ["", f"## Tool calls (step budget {run['steps']})", ""]
        output += [
            f"- Attempt {call['attempt']}, step {call['step_number']}: {call['tool']} "
            f"({call['status']}, {call['duration_ms']} ms) · "
            f"{markdown_text(json.dumps(call['args'], ensure_ascii=False))} · "
            f"{markdown_text(call['summary'])}"
            for call in calls
        ]
        if not calls:
            output += ["No tool calls were recorded."]
        output += ["", "## Tool timeline", ""]
        output += [
            f"- {event['seq']}. {event['tool']}: {event['message']}" for event in events
        ]
        output += ["", "## Patches and tests", ""]
        output += [
            f"- {markdown_text(p['path'])} ({p['status']}) · {p['hash']} · "
            f"{p['test_summary'] or 'Tests were not run.'}"
            + (
                f" Profile: {p['test_profile']}. Exit code: {p['exit_code']}. Duration: {p['elapsed_ms']} ms."
                if p["test_profile"]
                else ""
            )
            for p in patches
        ]
        if not patches:
            output += ["No patch was proposed. Tests were not run."]
        output += [
            "",
            "## Limitations",
            "",
            "Model findings are hypotheses. Code excerpts refer to the indexed Git commit.",
            "The static reviewer covers selected Python, JavaScript and TypeScript patterns. Tests use the configured trusted profile and the filtered snapshot.",
        ]
        return PlainTextResponse(
            "\n".join(output) + "\n",
            media_type="text/plain",
            headers={
                "Content-Disposition": f'attachment; filename="devagent-{run["id"]}.md"'
            },
        )

    app.mount("/assets", StaticFiles(directory=WEB / "assets"), name="assets")
    return app

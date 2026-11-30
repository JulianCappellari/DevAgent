"""Persistent single-slot review worker with leases and fencing."""

import json
import logging
import re
import threading
import time
from pathlib import Path

from .config import Problem, Settings
from .git_source import SECRET
from .ollama import Ollama
from .review import excerpt, patch_file, py_tree
from .semantic import fuse, get_index, semantic_search
from .store import Store, append_event, recover_tests, uid
from .syntax import syntax_tree
from .tools import (
    NAMED_FILE_LINES,
    STATIC_EXTENSIONS,
    ToolRegistry,
    model_payload,
    symbol_window,
)

PROMPT_VERSION = "review-v3"
PROMPT = Path(__file__).resolve().parents[1] / "prompts" / (PROMPT_VERSION + ".txt")
DEEP_PROMPT = PROMPT.with_name("review-deep-v1.txt")
BUDGET_SECONDS = 120
LEASE_SECONDS = 150
MAX_TOOL_ROUNDS = 3
MIN_SECONDS_FOR_TOOL = 40
CONTEXT_CHARS = 12000
# Tokens reserved for instructions, tool guidance and the structured answer.
RESERVED_TOKENS = 2000
MAX_INVALID_RETRIES = 2
MAX_ATTEMPTS = 3
RETRY_BACKOFF_SECONDS = 8
# Read-only model failures that are safe to retry (RNF-04); never side effects.
TRANSIENT = {"ollama_unavailable"}
TOOLS_OFFERED = (
    " Tool access for this turn: if the supplied excerpts are not enough to answer, set tool_request to"
    " one of search_code (query), read_file (path, start_line, end_line), list_symbols (path or name) or"
    " run_static_checks (path), leave findings empty and keep the answer to one sentence. The backend"
    " validates the request and returns the result in source_data. Otherwise set tool_request to null."
)
TOOLS_CLOSED = (
    " No more tool requests are available. Set tool_request to null and answer only from the supplied"
    " source_data."
)
EXITS = re.compile(r"\b(?:return|throw|raise)\b")
LOGGER = logging.getLogger("devagent.worker")
TERMINAL = {"completed", "partial", "failed", "cancelled"}


CLOSERS = set("()[]{};,")


def truncated_line(original, replacement):
    """Detect a kept line that lost only its trailing call or closing punctuation."""
    kept = {line.strip() for line in replacement.splitlines() if line.strip()}
    for line in original.splitlines():
        source = line.strip()
        if not source or source in kept:
            continue
        for candidate in kept:
            rest = source[len(candidate) :]
            if (
                len(candidate) >= 4
                and source.startswith(candidate)
                and rest
                and set(rest) <= CLOSERS
            ):
                return True
    return False


def draft_problem(path, original, replacement, after):
    """Return a reason when a model draft is unsafe to offer, otherwise None."""
    if path.endswith(".py") and py_tree(after) is None:
        return "La propuesta no produce Python válido."
    tree = syntax_tree(path, after)
    if tree is not None and tree.root_node.has_error:
        return "La propuesta no produce JavaScript/TypeScript válido."
    if truncated_line(original, replacement):
        return "La propuesta truncaba una línea existente (faltaban paréntesis o cierres) y se descartó."
    if len(EXITS.findall(replacement)) < len(EXITS.findall(original)):
        return "La propuesta eliminaba una salida de control (return/throw/raise) y se descartó."
    return None


def verified_suggestion(edit, ranges, findings, files, reasons=None):
    if not edit or SECRET.search(edit.replacement):
        return None
    if not any(
        low <= edit.start_line <= edit.end_line <= high
        for low, high in ranges.get(edit.path, [])
    ):
        return None
    if not any(
        item["path"] == edit.path
        and item["start_line"] <= edit.end_line
        and edit.start_line <= item["end_line"]
        for item in findings
    ):
        return None
    try:
        _, after, _ = patch_file(
            edit.path,
            files[edit.path]["text"],
            edit.start_line,
            edit.end_line,
            edit.replacement,
        )
    except Problem:
        return None
    original = "\n".join(
        files[edit.path]["text"].splitlines()[edit.start_line - 1 : edit.end_line]
    )
    reason = draft_problem(edit.path, original, edit.replacement, after)
    if reason:
        if reasons is not None:
            reasons.append(reason)
        return None
    return edit.model_dump()


def verified_findings(response, ranges, files):
    findings = []
    for finding in response.findings:
        if any(
            low <= finding.start_line <= finding.end_line <= high
            for low, high in ranges.get(finding.path, [])
        ):
            lines = files[finding.path]["text"].splitlines()
            findings.append(
                {
                    **finding.model_dump(),
                    "rule": None,
                    "classification": "hypothesis",
                    "evidence": excerpt(lines, finding.start_line, finding.end_line),
                }
            )
    return findings


class Cancelled(Exception):
    pass


class ReviewWorker:
    def __init__(self, store, provider):
        self.store = store
        self.provider = provider
        self.backoff_until = 0.0

    def claim(self):
        if time.monotonic() < self.backoff_until:
            return None
        now = time.time()
        with self.store.connect(write=True) as db:
            recover_tests(db, now - 90)
            expired = db.execute(
                "SELECT id,status,attempts FROM runs WHERE lease_until < ? AND status IN ('running','cancelled')",
                (now,),
            ).fetchall()
            for run in expired:
                if run["status"] == "cancelled":
                    db.execute(
                        "UPDATE runs SET lease_until=NULL WHERE id=?", (run["id"],)
                    )
                elif run["attempts"] < 3:
                    db.execute(
                        "UPDATE runs SET status='queued',lease_until=NULL WHERE id=?",
                        (run["id"],),
                    )
                    append_event(
                        db,
                        run["id"],
                        "queue",
                        "Se recuperó una ejecución interrumpida.",
                    )
                else:
                    db.execute(
                        "UPDATE runs SET status='failed',lease_until=NULL,error=? WHERE id=?",
                        ("Se agotaron los intentos de recuperación.", run["id"]),
                    )
                    append_event(
                        db,
                        run["id"],
                        "queue",
                        "Se agotaron los intentos de recuperación.",
                    )
            if db.execute(
                "SELECT 1 FROM runs WHERE lease_until > ?", (now,)
            ).fetchone():
                return None
            run = db.execute(
                "SELECT * FROM runs WHERE status='queued' ORDER BY created,id LIMIT 1"
            ).fetchone()
            if run is None:
                return None
            if (
                run["mode"] == "chat"
                and db.execute(
                    "SELECT 1 FROM embedding_slot WHERE lease_until>?", (now,)
                ).fetchone()
            ):
                return None
            db.execute(
                "UPDATE runs SET status='running',started=?,lease_until=?,attempts=attempts+1 WHERE id=?",
                (now, now + LEASE_SECONDS, run["id"]),
            )
            append_event(db, run["id"], "worker", "Comenzó la revisión del snapshot.")
            return {**dict(run), "started": now, "attempt": run["attempts"] + 1}

    def active(self, db, run):
        return (
            db.execute(
                "SELECT 1 FROM runs WHERE id=? AND started=? AND status='running'",
                (run["id"], run["started"]),
            ).fetchone()
            is not None
        )

    def event(self, run, tool, msg):
        with self.store.connect(write=True) as db:
            if not self.active(db, run):
                raise Cancelled
            db.execute(
                "UPDATE runs SET lease_until=? WHERE id=?",
                (time.time() + LEASE_SECONDS, run["id"]),
            )
            append_event(db, run["id"], tool, msg)

    def publish(
        self,
        run,
        status,
        answer=None,
        findings=(),
        *,
        error=None,
        model=None,
        metrics=None,
        suggestion=None,
    ):
        with self.store.connect(write=True) as db:
            if not self.active(db, run):
                return
            db.execute(
                """UPDATE runs SET status=?,answer=?,error=?,model=?,prompt_version=?,metrics=?,suggestion=?,lease_until=NULL
                          WHERE id=?""",
                (
                    status,
                    answer,
                    error,
                    model,
                    (DEEP_PROMPT.stem if run["deep_review"] else PROMPT_VERSION)
                    if model
                    else None,
                    json.dumps(metrics) if metrics else None,
                    json.dumps(suggestion) if suggestion else None,
                    run["id"],
                ),
            )
            db.executemany(
                """INSERT INTO findings(id,run_id,path,start_line,end_line,claim,severity,evidence,
                              classification,rule,confidence) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                [
                    (
                        uid(),
                        run["id"],
                        f["path"],
                        f["start_line"],
                        f["end_line"],
                        f["claim"],
                        f["severity"],
                        f["evidence"],
                        f["classification"],
                        f["rule"],
                        f["confidence"],
                    )
                    for f in findings
                ],
            )
            LOGGER.info(
                json.dumps(
                    {
                        "event": "run_finished",
                        "run_id": run["id"],
                        "attempt": run.get("attempt"),
                        "mode": run["mode"],
                        "status": status,
                        "steps_used": run.get("step"),
                        "max_steps": run["steps"],
                        "duration_ms": round((time.time() - run["started"]) * 1000),
                        "model": model,
                        "prompt_version": (
                            DEEP_PROMPT.stem if run["deep_review"] else PROMPT_VERSION
                        )
                        if model
                        else None,
                        "prompt_tokens": (metrics or {}).get("prompt_eval_count"),
                        "output_tokens": (metrics or {}).get("eval_count"),
                        "first_token_ms": (metrics or {}).get("first_token_ms"),
                        "findings": len(findings),
                        "error": bool(error),
                    }
                )
            )
            append_event(
                db,
                run["id"],
                "result",
                {
                    "completed": "Resultado guardado.",
                    "partial": "Resultado parcial guardado.",
                    "failed": "La revisión no pudo completarse.",
                }[status],
            )

    def record(self, run, tool, args, status, summary, duration_ms, announce=None):
        """Persist one agent step as a ToolCall; never exceeds the run's step budget."""
        if run["step"] >= run["steps"]:
            raise Problem(
                409, "step_budget", "Se agotó el presupuesto de pasos de la revisión."
            )
        run["step"] += 1
        with self.store.connect(write=True) as db:
            if not self.active(db, run):
                raise Cancelled
            db.execute(
                "UPDATE runs SET lease_until=? WHERE id=?",
                (time.time() + LEASE_SECONDS, run["id"]),
            )
            db.execute(
                """INSERT INTO tool_calls(id,run_id,attempt,step_number,tool,args,status,summary,duration_ms)
                VALUES (?,?,?,?,?,?,?,?,?)""",
                (
                    uid(),
                    run["id"],
                    run["attempt"],
                    run["step"],
                    tool,
                    json.dumps(args, ensure_ascii=False),
                    status,
                    summary[:1000],
                    max(0, int(duration_ms)),
                ),
            )
            if announce:
                append_event(db, run["id"], announce, summary)

    def call_tool(self, run, registry, name, args):
        result = registry.invoke(name, args)
        self.record(
            run,
            name,
            args,
            result.status,
            result.summary,
            result.duration_ms,
            announce=name,
        )
        return result

    def call_model(self, run, kind, label, call, *args):
        """Run one model request as a recorded step; failures are recorded too."""
        started = time.monotonic()
        try:
            output = call(*args)
        except Problem as exc:
            self.record(
                run,
                kind,
                label,
                "failed",
                exc.message,
                (time.monotonic() - started) * 1000,
            )
            raise
        self.record(
            run,
            kind,
            label,
            "completed",
            "Respuesta estructurada recibida.",
            (time.monotonic() - started) * 1000,
        )
        return output

    def context_chars(self):
        """Evidence budget that fits the configured model context (about 2.8 chars per token)."""
        tokens = getattr(self.provider.settings, "max_context", 8192)
        return max(3000, min(CONTEXT_CHARS, int((tokens - RESERVED_TOKENS) * 2.8)))

    def seed_ranges(self, hits, by_path, named=()):
        """Symbol-bounded windows around search hits, within the context budget."""
        selected, budget = [], self.context_chars()
        # Files the operator names explicitly are read from the top first.
        for path in named:
            lines = by_path[path]["text"].splitlines()
            for stop in (min(len(lines), NAMED_FILE_LINES), min(len(lines), 30)):
                cost = sum(len(lines[n - 1]) + 8 for n in range(1, stop + 1))
                if lines and cost <= budget // 2:
                    budget -= cost
                    selected.append({"path": path, "start_line": 1, "end_line": stop})
                    break
        for path, center in hits:
            item = by_path[path]
            lines = item["text"].splitlines()
            if not lines or any(
                r["start_line"] <= center <= r["end_line"]
                for r in selected
                if r["path"] == path
            ):
                continue
            windows = [symbol_window(item, center)]
            narrow = (max(1, center - 4), min(len(lines), center + 7))
            if windows[0] != narrow:
                windows.append(narrow)
            for start, stop in windows:
                start = max(1, start)
                stop = min(stop, len(lines), start + 79)
                # Merge with overlapping or adjacent windows of the same file.
                merged = [
                    r
                    for r in selected
                    if r["path"] == path
                    and r["start_line"] <= stop + 1
                    and start <= r["end_line"] + 1
                ]
                low = min([start, *(r["start_line"] for r in merged)])
                high = max([stop, *(r["end_line"] for r in merged)])
                if high - low >= 80:
                    continue
                covered = {
                    n for r in merged for n in range(r["start_line"], r["end_line"] + 1)
                }
                cost = sum(
                    len(lines[n - 1]) + 8
                    for n in range(low, high + 1)
                    if n not in covered
                )
                if cost <= budget:
                    budget -= cost
                    selected = [r for r in selected if r not in merged]
                    selected.append({"path": path, "start_line": low, "end_line": high})
                    break
            if len(selected) >= 10:
                break
        return selected

    def process(self, run):
        end = time.monotonic() + BUDGET_SECONDS
        run["step"] = 0
        with self.store.connect() as db:
            has_semantic_index = bool(get_index(db, run["snapshot_id"]))
            files = [
                dict(item)
                for item in db.execute(
                    "SELECT * FROM files WHERE snapshot_id=? ORDER BY path",
                    (run["snapshot_id"],),
                )
            ]
        for item in files:
            item["parsed_symbols"] = json.loads(item["symbols"])

        def semantic(query, limit, lexical):
            found = semantic_search(
                self.store, self.provider, run["snapshot_id"], query, 8
            )
            return fuse(lexical, found, limit)

        registry = ToolRegistry(files, semantic if has_semantic_index else None)
        if run["mode"] == "static":
            result = self.call_tool(run, registry, "run_static_checks", {"paths": []})
            covered = sum(
                item["path"].lower().endswith(STATIC_EXTENSIONS) for item in files
            )
            summary = f"Archivos con análisis estático: {covered}. Observaciones: {len(result.findings)}."
            return self.publish(run, "completed", summary, result.findings)
        found = self.call_tool(
            run, registry, "search_code", {"query": run["goal"][:200], "limit": 14}
        )
        if run["steps"] < 2:
            return self.publish(
                run, "partial", "El presupuesto se agotó antes de leer el código."
            )
        by_path = registry.files
        hits = [(m["path"], m["line"]) for m in found.data or []]
        named = [path for path in by_path if path.casefold() in run["goal"].casefold()][
            :3
        ]
        if run["deep_review"]:
            hits = [(path, 1) for path in named] + hits
        else:
            # Prefer matches inside named files, keeping relevance order otherwise.
            hits = sorted(hits, key=lambda hit: hit[0] not in named)
        if not hits:
            hits = [
                (f["path"], 1)
                for f in sorted(
                    files,
                    key=lambda f: (
                        not f["path"].lower().endswith("readme.md"),
                        f["path"],
                    ),
                )[:5]
            ]
        seed = self.seed_ranges(hits, by_path, named)
        context, ranges = [], {}
        if seed:
            read = self.call_tool(run, registry, "read_file", {"ranges": seed})
            for snippet in read.excerpts:
                context.append(snippet)
                ranges.setdefault(snippet["path"], []).append(
                    (snippet["start_line"], snippet["end_line"])
                )
        if run["steps"] < 3 or not context:
            return self.publish(
                run,
                "partial",
                "No hubo evidencia de código suficiente dentro del presupuesto.",
            )
        if run["deep_review"]:
            return self.deep_review(run, context, ranges, by_path, end)
        system = PROMPT.read_text(encoding="utf-8")
        response, metrics = None, {}
        invalid = rounds = turns = 0
        while run["steps"] - run["step"] > 0:
            remaining = end - time.monotonic()
            if remaining <= 0:
                raise Problem(
                    503,
                    "budget_exceeded",
                    "Se agotó el tiempo disponible para el modelo.",
                )
            offer = (
                sum(len(json.dumps(item, ensure_ascii=False)) for item in context)
                < self.context_chars()
                and run["steps"] - run["step"] >= 3
                and rounds < MAX_TOOL_ROUNDS
                and remaining > MIN_SECONDS_FOR_TOOL
            )
            self.event(
                run,
                "ollama",
                "Se consultó el modelo local."
                if not turns
                else "Se reintentó el formato de respuesta."
                if invalid
                else "Se consultó el modelo con la evidencia adicional.",
            )
            if turns:
                self.event(run, "model_reset", "")
            turns += 1
            try:
                response, metrics = self.call_model(
                    run,
                    "model",
                    {"turn": turns, "tools_offered": offer},
                    self.provider.chat,
                    system + (TOOLS_OFFERED if offer else TOOLS_CLOSED),
                    run["goal"],
                    context,
                    remaining,
                    lambda delta: self.event(run, "model_delta", delta),
                )
            except Problem as exc:
                if exc.code != "ollama_invalid" or invalid >= MAX_INVALID_RETRIES:
                    raise
                invalid += 1
                response = None
                continue
            invalid = 0
            request = getattr(response, "tool_request", None) if offer else None
            if request is None:
                break
            rounds += 1
            result = self.call_tool(run, registry, request.tool, request.arguments())
            if result.excerpts:
                for snippet in result.excerpts:
                    context.append(snippet)
                    ranges.setdefault(snippet["path"], []).append(
                        (snippet["start_line"], snippet["end_line"])
                    )
            else:
                context.append(model_payload(request.tool, result))
            response = None
        if response is None:
            if invalid:
                raise Problem(
                    503, "ollama_invalid", "No se recibió una respuesta válida."
                )
            return self.publish(
                run,
                "partial",
                "El presupuesto de pasos se agotó antes de obtener una respuesta del modelo.",
                model=self.provider.settings.model,
                metrics=metrics,
            )
        findings = verified_findings(response, ranges, by_path)
        discarded = len(response.findings) - len(findings)
        if discarded:
            self.publish(
                run,
                "partial",
                error=f"Se omitieron {discarded} citas fuera de la evidencia disponible.",
                findings=findings,
                model=self.provider.settings.model,
                metrics=metrics,
            )
        elif not findings:
            self.publish(
                run,
                "partial",
                error="El modelo no devolvió citas verificables para respaldar la respuesta.",
                model=self.provider.settings.model,
                metrics=metrics,
            )
        else:
            reasons = []
            suggestion = verified_suggestion(
                response.edit, ranges, findings, by_path, reasons
            )
            remaining = end - time.monotonic()
            if (
                run["want_fix"]
                and not suggestion
                and run["steps"] - run["step"] > 0
                and remaining > 0
            ):
                self.event(
                    run,
                    "propose_edit",
                    "Se solicitó un reemplazo de código para la evidencia citada.",
                )
                try:
                    edit, draft_metrics = self.call_model(
                        run,
                        "propose_edit",
                        {"finding": 1},
                        self.provider.propose_edit,
                        system + TOOLS_CLOSED,
                        findings[0],
                        context,
                        remaining,
                    )
                    suggestion = verified_suggestion(
                        edit, ranges, findings, by_path, reasons
                    )
                    metrics["draft"] = draft_metrics
                except Problem:
                    pass
                if not suggestion:
                    self.event(
                        run,
                        "draft_status",
                        reasons[-1]
                        if reasons
                        else "No se pudo obtener una propuesta de reemplazo.",
                    )
            self.publish(
                run,
                "completed",
                response.answer,
                findings,
                model=self.provider.settings.model,
                metrics=metrics,
                suggestion=suggestion,
            )

    def deep_review(self, run, context, ranges, files, end):
        if run["steps"] < 4:
            return self.publish(
                run,
                "partial",
                "Ampliá el presupuesto para revisar archivos por separado.",
            )
        by_path = {}
        for snippet in context:
            by_path.setdefault(snippet["path"], []).append(snippet)
        paths = list(by_path)[: run["steps"] - run["step"] - 1]
        registry = ToolRegistry([files[path] for path in paths])
        findings = self.call_tool(
            run, registry, "run_static_checks", {"paths": paths}
        ).findings
        metrics = {"files": []}
        system = DEEP_PROMPT.read_text(encoding="utf-8")
        analyzed = 0
        unverified = 0
        draft = None
        for path in paths:
            remaining = end - time.monotonic()
            if remaining < 2 or run["step"] >= run["steps"]:
                break
            self.event(run, "ollama", f"Se revisó el archivo {path}.")
            self.event(run, "model_reset", "")
            try:
                response, timing = self.call_model(
                    run,
                    "model",
                    {"path": path},
                    self.provider.chat,
                    system,
                    run["goal"],
                    by_path[path],
                    min(40, remaining),
                    lambda delta: self.event(run, "model_delta", delta),
                )
            except Problem:
                continue
            analyzed += 1
            metrics["files"].append(timing)
            observed = verified_findings(response, {path: ranges[path]}, files)
            unverified += len(response.findings) - len(observed)
            if run["want_fix"] and not draft:
                draft = verified_suggestion(
                    response.edit, {path: ranges[path]}, observed, files
                )
            for item in observed:
                overlap = any(
                    other["path"] == item["path"]
                    and other["start_line"] <= item["end_line"]
                    and item["start_line"] <= other["end_line"]
                    for other in findings
                )
                if not overlap:
                    findings.append(item)
        status = (
            "completed" if analyzed == len(by_path) and not unverified else "partial"
        )
        summary = f"Archivos revisados con Ollama: {analyzed} de {len(by_path)} seleccionados. Observaciones: {len(findings)}."
        return self.publish(
            run,
            status,
            summary,
            findings,
            model=self.provider.settings.model,
            metrics=metrics,
            error=f"Citas omitidas por falta de evidencia: {unverified}."
            if unverified
            else None,
            suggestion=draft,
        )

    def tick(self):
        run = self.claim()
        if not run:
            return False
        try:
            self.process(run)
        except Cancelled:
            pass
        except Problem as exc:
            if exc.code in TRANSIENT and self.retry_later(run):
                return True
            self.publish(
                run,
                "failed",
                error=exc.message,
                model=self.provider.settings.model if run["mode"] == "chat" else None,
            )
        except Exception as exc:  # noqa: BLE001 - persist a safe terminal state for unexpected failures
            LOGGER.error(
                "run_failed run_id=%s error_type=%s", run["id"], type(exc).__name__
            )
            self.publish(
                run, "failed", error="Ocurrió un error interno durante la revisión."
            )
        finally:
            with self.store.connect(write=True) as db:
                db.execute(
                    "UPDATE runs SET lease_until=NULL WHERE id=? AND started=? AND status='cancelled'",
                    (run["id"], run["started"]),
                )
        return True

    def retry_later(self, run):
        """Requeue a run after a transient model failure, at most MAX_ATTEMPTS times."""
        if run["attempt"] >= MAX_ATTEMPTS:
            return False
        with self.store.connect(write=True) as db:
            if not self.active(db, run):
                return False
            db.execute(
                "UPDATE runs SET status='queued',lease_until=NULL WHERE id=?",
                (run["id"],),
            )
            append_event(
                db,
                run["id"],
                "queue",
                f"Fallo transitorio del modelo local. Se reintentará (intento {run['attempt'] + 1} de {MAX_ATTEMPTS}).",
            )
        LOGGER.info(
            json.dumps(
                {"event": "run_retry", "run_id": run["id"], "attempt": run["attempt"]}
            )
        )
        self.backoff_until = time.monotonic() + RETRY_BACKOFF_SECONDS
        return True

    def serve(self, stop: threading.Event):
        while not stop.is_set():
            try:
                if self.tick():
                    continue
            except Exception as exc:  # noqa: BLE001 - keep the queue available after an unexpected iteration failure
                LOGGER.error(
                    "worker_iteration_failed error_type=%s", type(exc).__name__
                )
            stop.wait(0.35)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    settings = Settings.from_env()
    ReviewWorker(Store(settings.data), Ollama(settings)).serve(threading.Event())

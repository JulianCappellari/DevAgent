"""Typed, snapshot-scoped tool registry for the bounded review agent.

The model may only *request* one of the allowlisted tools below. Arguments are
validated against a strict schema, paths are normalized and must belong to the
immutable snapshot, and every result is size-bounded. Nothing here executes
code, shell commands or SQL produced by the model (RN-01, RN-02).
"""

import time
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .config import Problem
from .git_source import safe_path
from .review import excerpt, search, static_check

TOOL_NAMES = ("search_code", "read_file", "list_symbols", "run_static_checks")
MAX_READ_LINES = 80
MAX_SYMBOL_WINDOW = 60
MIN_SYMBOL_WINDOW = 8
NAMED_FILE_LINES = 60
MAX_RESULT_CHARS = 6000
STATIC_EXTENSIONS = (
    ".py",
    ".js",
    ".jsx",
    ".mjs",
    ".cjs",
    ".ts",
    ".tsx",
    ".mts",
    ".cts",
)


class ToolArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SearchArgs(ToolArgs):
    query: str = Field(min_length=1, max_length=200)
    limit: int = Field(default=14, ge=1, le=20)


class Range(ToolArgs):
    path: str = Field(min_length=1, max_length=500)
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)


class ReadArgs(ToolArgs):
    ranges: list[Range] = Field(min_length=1, max_length=10)


class SymbolArgs(ToolArgs):
    path: str | None = Field(default=None, max_length=500)
    name: str | None = Field(default=None, max_length=120)


class StaticArgs(ToolArgs):
    paths: list[str] = Field(default_factory=list, max_length=8)


SCHEMAS = {
    "search_code": SearchArgs,
    "read_file": ReadArgs,
    "list_symbols": SymbolArgs,
    "run_static_checks": StaticArgs,
}


class ToolRequest(BaseModel):
    """Flat request emitted by the model; mapped to a typed schema before use."""

    model_config = ConfigDict(extra="forbid")
    tool: Literal["search_code", "read_file", "list_symbols", "run_static_checks"]
    query: str | None = Field(default=None, max_length=200)
    path: str | None = Field(default=None, max_length=500)
    start_line: int | None = Field(default=None, ge=1)
    end_line: int | None = Field(default=None, ge=1)
    name: str | None = Field(default=None, max_length=120)

    def arguments(self):
        if self.tool == "search_code":
            return {"query": self.query or ""}
        if self.tool == "read_file":
            return {
                "ranges": [
                    {
                        "path": self.path or "",
                        "start_line": self.start_line or 1,
                        "end_line": self.end_line or (self.start_line or 1) + 40,
                    }
                ]
            }
        if self.tool == "list_symbols":
            return {
                key: value
                for key, value in (("path", self.path), ("name", self.name))
                if value
            }
        return {"paths": [self.path] if self.path else []}


class ToolRejected(Exception):
    """A request violated the tool policy; it is recorded but never executed."""

    def __init__(self, message):
        super().__init__(message)
        self.message = message


class ToolResult:
    def __init__(self, status, summary, data=None, excerpts=(), findings=()):
        self.status = status
        self.summary = summary
        self.data = data
        self.excerpts = list(excerpts)
        self.findings = list(findings)
        self.duration_ms = 0


def numbered(lines, start, stop):
    return "\n".join(f"{line}: {lines[line - 1]}" for line in range(start, stop + 1))


def symbol_window(item, center):
    """Prefer the smallest enclosing symbol (Tree-sitter/AST range) around a hit."""
    lines = item["text"].splitlines()
    if not lines:
        return None
    center = min(max(1, center), len(lines))
    enclosing = [
        symbol
        for symbol in item.get("parsed_symbols") or []
        if symbol["start_line"] <= center <= symbol["end_line"]
        and symbol["end_line"] - symbol["start_line"] < MAX_SYMBOL_WINDOW
    ]
    narrow = max(1, center - 4), min(len(lines), center + 7)
    if enclosing:
        best = min(enclosing, key=lambda s: s["end_line"] - s["start_line"])
        start, stop = best["start_line"], min(best["end_line"], len(lines))
        if stop - start < MIN_SYMBOL_WINDOW:
            # One-line declarations carry too little context on their own.
            return min(start, narrow[0]), max(stop, narrow[1])
        return start, stop
    return narrow


class ToolRegistry:
    """Executes allowlisted tools over one snapshot with a fixed policy."""

    def __init__(self, files, semantic=None):
        self.files = {item["path"]: item for item in files}
        self.semantic = semantic

    def resolve(self, path):
        try:
            normalized = safe_path(path)
        except Problem as exc:
            raise ToolRejected(
                "La ruta debe ser relativa y pertenecer al snapshot."
            ) from exc
        if normalized not in self.files:
            raise ToolRejected("El archivo no existe en el snapshot indexado.")
        return self.files[normalized]

    def invoke(self, name, args):
        started = time.monotonic()
        try:
            if name not in SCHEMAS:
                raise ToolRejected("La herramienta no está permitida.")
            try:
                typed = SCHEMAS[name].model_validate(args)
            except ValidationError as exc:
                raise ToolRejected(
                    "Los argumentos no cumplen el schema de la herramienta."
                ) from exc
            result = getattr(self, name)(typed)
        except ToolRejected as exc:
            result = ToolResult("rejected", exc.message)
        result.duration_ms = round((time.monotonic() - started) * 1000)
        return result

    def search_code(self, args):
        matches = search(self.files.values(), args.query, args.limit)
        if self.semantic is not None:
            try:
                matches = self.semantic(args.query, args.limit, matches)
            except Problem:
                # The lexical index stays available if the optional embedding model is offline.
                pass
        return ToolResult(
            "completed",
            f"Búsqueda «{args.query[:60]}»: {len(matches)} coincidencias.",
            data=[
                {"path": m["path"], "line": m["line"], "preview": m["preview"][:200]}
                for m in matches
            ],
        )

    def read_file(self, args):
        excerpts = []
        for item in args.ranges:
            record = self.resolve(item.path)
            lines = record["text"].splitlines()
            if not lines:
                continue
            start = min(item.start_line, len(lines))
            stop = min(
                max(item.end_line, start), len(lines), start + MAX_READ_LINES - 1
            )
            excerpts.append(
                {
                    "path": record["path"],
                    "start_line": start,
                    "end_line": stop,
                    "numbered_source": numbered(lines, start, stop),
                }
            )
        if not excerpts:
            raise ToolRejected("El rango solicitado no contiene líneas legibles.")
        label = ", ".join(
            f"{e['path']}:{e['start_line']}–{e['end_line']}" for e in excerpts
        )
        return ToolResult("completed", f"Lectura de {label}.", excerpts=excerpts)

    def list_symbols(self, args):
        if args.path:
            candidates = [self.resolve(args.path)]
        else:
            candidates = list(self.files.values())
        needle = (args.name or "").casefold()
        found = [
            {
                "path": record["path"],
                "name": symbol["name"],
                "kind": symbol["kind"],
                "start_line": symbol["start_line"],
                "end_line": symbol["end_line"],
            }
            for record in candidates
            for symbol in record.get("parsed_symbols") or []
            if not needle or needle in symbol["name"].casefold()
        ][:40]
        scope = args.path or "snapshot"
        return ToolResult(
            "completed", f"Símbolos en {scope}: {len(found)}.", data=found
        )

    def run_static_checks(self, args):
        selected = (
            [self.resolve(path) for path in args.paths]
            if args.paths
            else list(self.files.values())
        )
        findings = static_check(selected)
        covered = sum(
            record["path"].lower().endswith(STATIC_EXTENSIONS) for record in selected
        )
        return ToolResult(
            "completed",
            f"Reglas estáticas sobre {covered} archivos de código: {len(findings)} observaciones.",
            data=[
                {
                    "path": f["path"],
                    "start_line": f["start_line"],
                    "end_line": f["end_line"],
                    "rule": f["rule"],
                    "claim": f["claim"],
                }
                for f in findings[:20]
            ],
            findings=findings,
        )


def model_payload(name, result):
    """Bounded, data-only description of a tool result for the next model turn."""
    payload = {"tool_result": name, "status": result.status, "summary": result.summary}
    if result.data is not None:
        payload["data"] = result.data
    text = str(payload)
    if len(text) > MAX_RESULT_CHARS and isinstance(result.data, list):
        payload["data"] = result.data[: max(1, len(result.data) // 3)]
        payload["truncated"] = True
    return payload


__all__ = [
    "TOOL_NAMES",
    "ToolRegistry",
    "ToolRequest",
    "ToolResult",
    "excerpt",
    "model_payload",
    "symbol_window",
]

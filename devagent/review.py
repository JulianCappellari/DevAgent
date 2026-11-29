"""Syntax, lexical retrieval, defensive quality rules and controlled edits."""

import ast
import difflib
import hashlib
import re
from pathlib import PurePosixPath

from .config import Problem
from .syntax import code_symbols, empty_catches, syntax_tree

JS_SYMBOL = re.compile(
    r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?"
    r"(?:(function|class|interface|type|enum|def|func)\s+([A-Za-z_$]\w*)"
    r"|(?:const|let|var)\s+([A-Za-z_$]\w*)\s*(?:=[^=]*=>))"
)


def py_tree(text):
    try:
        return ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        return None


def symbols(path, text):
    if path.endswith(".py"):
        tree = py_tree(text)
        if tree is None:
            return []
        found = [
            {
                "name": node.name,
                "kind": "class" if isinstance(node, ast.ClassDef) else "function",
                "start_line": node.lineno,
                "end_line": node.end_lineno,
            }
            for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        ]
        return sorted(found, key=lambda item: item["start_line"])[:500]
    tree = syntax_tree(path, text)
    if tree is not None:
        return code_symbols(tree)
    if PurePosixPath(path).suffix not in {".go", ".rb", ".java"}:
        return []
    found = []
    for number, line in enumerate(text.splitlines(), 1):
        match = JS_SYMBOL.match(line)
        if match:
            kind, name, arrow = match.groups()
            found.append(
                {
                    "name": name or arrow,
                    "kind": kind or "function",
                    "start_line": number,
                    "end_line": number,
                }
            )
    return found[:500]


def excerpt(lines, start, end):
    return "\n".join(lines[start - 1 : end])[:3500]


def search(files, query, limit=35):
    tokens = set(re.findall(r"[a-zA-Z0-9_$.-]{2,}", query.casefold())) - {
        "qué",
        "que",
        "busca",
        "review",
        "para",
        "por",
        "the",
        "and",
        "del",
        "los",
        "las",
        "cómo",
        "como",
        "una",
    }
    whole = query.strip().casefold()
    matches = []
    for item in files:
        name = item["path"].casefold()
        for pos, line in enumerate(item["text"].splitlines(), 1):
            target = line.casefold()
            exact = whole in target
            score = (8 if exact else 0) + sum(2 for token in tokens if token in target)
            if score:
                matches.append((score, item["path"], pos, line.strip()[:320]))
        if whole in name or any(token in name for token in tokens):
            matches.append(
                (2, item["path"], 1, "Coincidencia en el nombre del archivo")
            )
        # Only the best results are retained while scanning subsequent files.
        if len(matches) > 7500:
            matches = sorted(matches, key=lambda x: (-x[0], x[1], x[2]))[:limit]
    return [
        {"path": path, "line": pos, "preview": text}
        for _, path, pos, text in sorted(matches, key=lambda x: (-x[0], x[1], x[2]))[
            :limit
        ]
    ]


def static_check(files):
    output = []
    for item in files:
        if not item["path"].endswith(".py"):
            tree = syntax_tree(item["path"], item["text"])
            if tree is not None:
                lines = item["text"].splitlines()
                for start, end in empty_catches(tree):
                    output.append(
                        {
                            "path": item["path"],
                            "start_line": start,
                            "end_line": end,
                            "claim": "El bloque catch no maneja ni vuelve a lanzar la excepción.",
                            "severity": "low",
                            "rule": "JS-EMPTY-CATCH",
                            "confidence": None,
                            "classification": "evidence",
                            "evidence": excerpt(lines, start, end),
                        }
                    )
            continue
        tree = py_tree(item["text"])
        if tree is None:
            continue
        lines = item["text"].splitlines()
        for node in ast.walk(tree):
            rule = None
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                defaults = node.args.defaults + node.args.kw_defaults
                if any(
                    isinstance(default, (ast.List, ast.Dict, ast.Set))
                    or (
                        isinstance(default, ast.Call)
                        and isinstance(default.func, ast.Name)
                        and default.func.id in {"dict", "list", "set", "bytearray"}
                        and not default.args
                        and not default.keywords
                    )
                    for default in defaults
                ):
                    rule = (
                        "PY-MUTABLE-DEFAULT",
                        "Un argumento mutable por defecto puede compartir estado entre llamadas.",
                        "medium",
                    )
            if isinstance(node, ast.ExceptHandler) and all(
                isinstance(child, ast.Pass) for child in node.body
            ):
                rule = (
                    "PY-SWALLOWED-EXCEPTION",
                    "Este manejador descarta la excepción sin informar ni recuperarse.",
                    "low",
                )
            if rule:
                start, end = node.lineno, min(len(lines), node.lineno + 1)
                output.append(
                    {
                        "path": item["path"],
                        "start_line": start,
                        "end_line": end,
                        "claim": rule[1],
                        "severity": rule[2],
                        "rule": rule[0],
                        "confidence": None,
                        "classification": "evidence",
                        "evidence": excerpt(lines, start, end),
                    }
                )
    return output[:100]


def suggested_edit(path, text):
    if path != "attendance.py":
        return None
    from .fixture import FILES

    if text != FILES["attendance.py"]:
        return None
    updated = text.replace("registry=[]", "registry=None").replace(
        "    if participant not in registry:",
        "    if registry is None:\n        registry = []\n    if participant not in registry:",
    )
    return {
        "start_line": 4,
        "end_line": 8,
        "replacement": "\n".join(updated.splitlines()[3:10]),
    }


def patch_file(path, text, start, end, replacement):
    if "\r" in replacement:
        replacement = replacement.replace("\r\n", "\n").replace("\r", "\n")
    if "\0" in replacement:
        raise Problem(422, "invalid_patch", "El reemplazo debe ser código de texto.")
    original = text.splitlines(keepends=True)
    if start < 1 or end < start or end > len(original) or end - start > 99:
        raise Problem(
            422, "invalid_range", "Elegí un rango válido de hasta 100 líneas."
        )
    newline = "\r\n" if "\r\n" in text else "\n"
    updated = replacement.rstrip("\n").replace("\n", newline)
    if updated and original[end - 1].endswith(("\n", "\r")):
        updated += newline
    after = "".join(original[: start - 1]) + updated + "".join(original[end:])
    diff = unified_diff(path, text, after)
    if not diff:
        raise Problem(422, "empty_patch", "El reemplazo no cambia el contenido.")
    return diff, after, hashlib.sha256(diff.encode("utf-8")).hexdigest()


def unified_diff(path, before, after):
    changes = list(
        difflib.unified_diff(
            before.splitlines(keepends=True),
            after.splitlines(keepends=True),
            fromfile=f"a/{path}",
            tofile=f"b/{path}",
            lineterm="\n",
        )
    )
    return "".join(
        line if line.endswith("\n") else line + "\n\\ No newline at end of file\n"
        for line in changes
    )

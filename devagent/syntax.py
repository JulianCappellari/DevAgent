"""Tree-sitter parsing for JavaScript and TypeScript source locations."""

from functools import cache
from pathlib import PurePosixPath

from tree_sitter import Language, Parser
from tree_sitter_javascript import language as javascript
from tree_sitter_typescript import language_tsx, language_typescript

JS = {".js", ".mjs", ".cjs", ".jsx"}
TS = {".ts", ".tsx", ".mts", ".cts"}
NAMED = {
    "function_declaration": "function",
    "generator_function_declaration": "function",
    "method_definition": "method",
    "class_declaration": "class",
    "abstract_class_declaration": "class",
    "interface_declaration": "interface",
    "type_alias_declaration": "type",
    "enum_declaration": "enum",
}


@cache
def grammar(extension):
    factory = (
        javascript
        if extension in JS
        else language_tsx
        if extension == ".tsx"
        else language_typescript
    )
    return Language(factory())


def syntax_tree(path, source):
    extension = PurePosixPath(path).suffix.lower()
    if extension not in JS | TS:
        return None
    return Parser(grammar(extension)).parse(source.encode("utf-8"))


def walk(tree):
    pending = [tree.root_node]
    while pending:
        node = pending.pop()
        yield node
        pending.extend(reversed(node.named_children))


def coordinates(node):
    return node.start_point.row + 1, node.end_point.row + (
        1 if node.end_point.column else 0
    )


def code_symbols(tree):
    symbols = []
    for node in walk(tree):
        kind = NAMED.get(node.type)
        if node.type == "variable_declarator":
            value = node.child_by_field_name("value")
            if value is not None and value.type in {
                "arrow_function",
                "function_expression",
                "generator_function",
            }:
                kind = "function"
        if kind is not None:
            name = node.child_by_field_name("name")
            if name is not None and name.text:
                start, end = coordinates(node)
                symbols.append(
                    {
                        "name": name.text.decode("utf-8"),
                        "kind": kind,
                        "start_line": start,
                        "end_line": end,
                    }
                )
                if len(symbols) >= 500:
                    break
    return symbols


def empty_catches(tree):
    for node in walk(tree):
        if node.type == "catch_clause":
            body = node.child_by_field_name("body")
            if body is not None and not any(
                child.type != "comment" for child in body.named_children
            ):
                yield coordinates(node)

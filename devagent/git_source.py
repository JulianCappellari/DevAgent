"""Read committed blobs without loading the source repository's Git configuration."""

import base64
import hashlib
import os
import re
import stat
import subprocess
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from .config import Problem, Settings

SHA = re.compile(r"[0-9a-f]{40}")
MAX_FILES = 1500
MAX_ENTRIES = 25000
MAX_FILE_BYTES = 96 * 1024
MAX_INDEX_BYTES = 16 * 1024 * 1024
EXTENSIONS = {
    ".py",
    ".js",
    ".jsx",
    ".mjs",
    ".cjs",
    ".ts",
    ".tsx",
    ".mts",
    ".cts",
    ".json",
    ".toml",
    ".yaml",
    ".yml",
    ".md",
    ".txt",
    ".sql",
    ".css",
    ".html",
    ".go",
    ".rs",
    ".java",
    ".kt",
    ".cs",
    ".rb",
    ".php",
    ".sh",
    ".ps1",
    ".c",
    ".cpp",
    ".h",
    ".swift",
    ".vue",
    ".svelte",
}
EXCLUDED = {
    ".git",
    ".github",
    ".aws",
    ".ssh",
    ".venv",
    "venv",
    "node_modules",
    "vendor",
    "dist",
    "build",
    "coverage",
    "__pycache__",
    ".next",
    ".devagent",
    ".ai-memory",
}
SECRET = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|"
    r"AKIA[A-Z0-9]{16}|sk-(?:proj-)?[A-Za-z0-9_-]{24,})|"
    r"""(?im:\b(?:password|passwd|secret|api[_-]?key|access[_-]?token)\s*[:=]\s*['"][^'"\r\n]{8,}['"])"""
)
WINDOWS_RESERVED = re.compile(
    r"(?i)^(?:con|prn|aux|nul|com[1-9¹²³]|lpt[1-9¹²³])(?:\.|$)"
)
BRANCH = re.compile(r"refs/(?:heads|tags)/[A-Za-z0-9._/-]+")


def safe_path(value: str) -> str:
    path = PurePosixPath(value)
    if (
        not path.parts
        or len(value) > 500
        or path.is_absolute()
        or str(path) != value
        or any(character in value for character in '\\:<>|"*?')
        or any(ord(character) < 32 or ord(character) == 127 for character in value)
        or any(
            part in {".", ".."}
            or part.endswith((".", " "))
            or WINDOWS_RESERVED.match(part)
            for part in path.parts
        )
    ):
        raise Problem(
            422, "invalid_path", "La ruta debe ser relativa y pertenecer al snapshot."
        )
    return value


def git_env() -> dict[str, str]:
    keys = {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "COMSPEC", "PATHEXT", "LANG"}
    result = {key: value for key, value in os.environ.items() if key.upper() in keys}
    result.update(
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_TERMINAL_PROMPT="0",
        GIT_NO_LAZY_FETCH="1",
        GIT_NO_REPLACE_OBJECTS="1",
    )
    return result


def git(
    folder: Path,
    *args: str,
    objects: Path | None = None,
    payload: bytes | None = None,
    timeout: int = 15,
    configuration: tuple[tuple[str, str], ...] = (),
) -> bytes:
    env = git_env()
    if objects:
        env["GIT_OBJECT_DIRECTORY"] = str(objects)
    if configuration:
        env["GIT_CONFIG_COUNT"] = str(len(configuration))
        for index, (key, value) in enumerate(configuration):
            env[f"GIT_CONFIG_KEY_{index}"] = key
            env[f"GIT_CONFIG_VALUE_{index}"] = value
    try:
        result = subprocess.run(
            [
                "git",
                "-c",
                "core.hooksPath=" + os.devnull,
                "-c",
                "core.fsmonitor=false",
                "-c",
                "core.commitGraph=false",
                "-c",
                "credential.helper=",
                "-c",
                "protocol.ext.allow=never",
                *args,
            ],
            cwd=folder,
            env=env,
            input=payload,
            capture_output=True,
            timeout=timeout,
            check=True,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise Problem(
            422,
            "git_error",
            "Git no pudo leer el commit indicado o terminó fuera del plazo.",
        ) from exc
    return result.stdout


def regular(path: Path, directory: bool = False) -> None:
    result = path.lstat()
    if getattr(
        result, "st_file_attributes", 0
    ) & stat.FILE_ATTRIBUTE_REPARSE_POINT or not (
        stat.S_ISDIR(result.st_mode) if directory else stat.S_ISREG(result.st_mode)
    ):
        raise Problem(
            422,
            "unsafe_git_layout",
            "La estructura Git contiene un enlace o una entrada no admitida.",
        )


def read_small(path: Path, max_bytes: int) -> str:
    regular(path)
    with path.open("rb") as handle:
        value = handle.read(max_bytes + 1)
    if len(value) > max_bytes:
        raise Problem(
            422, "unsafe_git_layout", "Los metadatos Git exceden el tamaño admitido."
        )
    return value.decode("ascii").strip()


def commit_at(git_dir: Path) -> str:
    head = read_small(git_dir / "HEAD", 1024)
    if SHA.fullmatch(head):
        return head
    branch = head.removeprefix("ref: ")
    if not head.startswith("ref: ") or not BRANCH.fullmatch(branch):
        raise Problem(422, "invalid_ref", "La referencia HEAD no está admitida.")
    safe_path(branch)
    *parents, name = PurePosixPath(branch).parts
    folder = git_dir
    for part in parents:
        folder /= part
        if not folder.exists() and not folder.is_symlink():
            break
        regular(folder, directory=True)
    else:
        location = folder / name
        if location.exists() or location.is_symlink():
            value = read_small(location, 1024)
            if SHA.fullmatch(value):
                return value
            raise Problem(
                422, "invalid_ref", "La referencia no identifica un commit SHA-1."
            )
    packed = git_dir / "packed-refs"
    if packed.exists() or packed.is_symlink():
        for line in read_small(packed, 2_000_000).splitlines():
            value, _, ref = line.partition(" ")
            if ref == branch and SHA.fullmatch(value):
                return value
    raise Problem(
        422, "missing_commit", "El repositorio todavía no tiene un commit legible."
    )


def validate_objects(objects: Path) -> None:
    regular(objects, directory=True)
    for folder in objects.iterdir():
        regular(folder, directory=True)
        if folder.name == "info":
            if any(
                (folder / name).exists() or (folder / name).is_symlink()
                for name in ("alternates", "http-alternates")
            ):
                raise Problem(
                    422, "unsafe_git_layout", "El repositorio usa objetos Git externos."
                )
            for item in folder.iterdir():
                if item.name == "commit-graphs":
                    regular(item, directory=True)
                    for graph in item.iterdir():
                        regular(graph)
                else:
                    regular(item)
            continue
        if folder.name != "pack" and not re.fullmatch(r"[0-9a-f]{2}", folder.name):
            raise Problem(
                422,
                "unsafe_git_layout",
                "El almacenamiento de objetos Git no está admitido.",
            )
        for item in folder.iterdir():
            regular(item)


def local_source(settings: Settings, source: str) -> Path:
    if settings.repo_root is None:
        raise Problem(
            422,
            "local_disabled",
            "Configurá DEVAGENT_REPO_ROOT para importar repositorios locales.",
        )
    try:
        root = settings.repo_root.resolve(strict=True)
        candidate = Path(source)
        raw = candidate if candidate.is_absolute() else root / candidate
        resolved = raw.resolve(strict=True)
        if not resolved.is_relative_to(root) or resolved.is_relative_to(
            settings.data.resolve()
        ):
            raise Problem(
                422,
                "source_forbidden",
                "El repositorio debe estar dentro de la carpeta autorizada.",
            )
        return resolved
    except (OSError, RuntimeError, ValueError) as exc:
        raise Problem(
            422, "source_invalid", "No se encontró la carpeta del repositorio."
        ) from exc


def remote_allowed(settings: Settings, source: str) -> None:
    try:
        url = urlsplit(source)
        permitted = (
            source in settings.remotes
            and url.scheme == "https"
            and bool(re.fullmatch(r"[A-Za-z0-9.-]+", url.hostname or ""))
            and not any((url.username, url.password, url.query, url.fragment))
            and url.port != 0
            and re.fullmatch(r"/[A-Za-z0-9._/-]+", url.path)
            and not any(part in {".", "..", ""} for part in url.path[1:].split("/"))
        )
    except ValueError:
        permitted = False
    if not permitted:
        raise Problem(
            422,
            "remote_forbidden",
            "Autorizá la URL HTTPS exacta en DEVAGENT_ALLOWED_REMOTES.",
        )


@contextmanager
def source_checkout(
    settings: Settings, kind: str, source: str, sandbox: Path, requested: str | None
):
    if kind == "demo":
        from .fixture import create_fixture

        folder = create_fixture(sandbox / "demo")
        yield folder / ".git"
    elif kind == "local":
        yield local_source(settings, source) / ".git"
    else:
        remote_allowed(settings, source)
        configuration = []
        if source == settings.private_remote:
            if not settings.git_token:
                raise Problem(
                    503,
                    "git_credential_missing",
                    "Configurá el token de lectura del repositorio privado.",
                )
            credential = f"{settings.git_username}:{settings.git_token}".encode("ascii")
            header = "Authorization: Basic " + base64.b64encode(credential).decode(
                "ascii"
            )
            configuration.append((f"http.{source}.extraHeader", header))
        if settings.git_ca_file and source == settings.private_remote:
            if os.name == "nt":
                configuration.append(("http.sslBackend", "openssl"))
            configuration.append(
                (f"http.{source}.sslCAInfo", str(settings.git_ca_file))
            )
        target = sandbox / "remote.git"
        if requested:
            target.mkdir()
            git(
                target,
                "init",
                "--quiet",
                "--bare",
                "--object-format=sha1",
                "--template=",
            )
            operation = ["fetch", "--depth=1", "--no-tags", "--", source, requested]
            working = target
        else:
            operation = [
                "clone",
                "--bare",
                "--depth=1",
                "--no-tags",
                "--",
                source,
                str(target),
            ]
            working = sandbox
        git(
            working,
            "-c",
            "http.followRedirects=false",
            "-c",
            "protocol.allow=never",
            "-c",
            "protocol.https.allow=always",
            *operation,
            timeout=45,
            configuration=tuple(configuration),
        )
        yield target


def relevant(path: str) -> bool:
    parts = [part.casefold() for part in PurePosixPath(path).parts]
    name = parts[-1]
    if (
        any(part in EXCLUDED or part.startswith(".env") for part in parts)
        or any(
            word in name
            for word in ("credential", "secret", "private-key", "id_rsa", "id_ed25519")
        )
        or name
        in {"package-lock.json", "pnpm-lock.yaml", "yarn.lock", ".npmrc", ".netrc"}
    ):
        return False
    return PurePosixPath(name).suffix in EXTENSIONS or name in {
        "readme",
        "dockerfile",
        "makefile",
    }


def label_for(kind: str, source: str) -> str:
    if kind == "demo":
        return "attendance-lab"
    return (
        Path(source).name
        if kind == "local"
        else source.rstrip("/").rsplit("/", 1)[-1].removesuffix(".git")
    ) or "repositorio"


def parse_tree(tree: bytes) -> dict[bytes, list[str]]:
    entries = tree.split(b"\0")
    if len(entries) > MAX_ENTRIES + 1:
        raise Problem(
            422, "repository_too_large", "El árbol supera el límite de 25.000 entradas."
        )
    candidates: dict[bytes, list[str]] = {}
    for entry in filter(None, entries):
        header, path_bytes = entry.split(b"\t", 1)
        mode, kind, identifier = header.split(b" ")
        if kind != b"blob" or mode not in {b"100644", b"100755"}:
            continue
        try:
            path = safe_path(path_bytes.decode("utf-8"))
        except (UnicodeError, Problem):
            continue
        if relevant(path):
            candidates.setdefault(identifier, []).append(path)
    return candidates


def blobs(
    reader: Path, objects: Path, candidates: dict[bytes, list[str]]
) -> list[dict]:
    if not candidates:
        return []
    indexed = []
    budget = MAX_INDEX_BYTES
    meta = git(
        reader,
        "cat-file",
        "--batch-check",
        objects=objects,
        payload=b"\n".join(candidates) + b"\n",
    )
    batch = []
    for line in meta.splitlines():
        identifier, kind, size = line.split(b" ")
        length = int(size)
        paths = candidates[identifier]
        cost = length * len(paths)
        if kind == b"blob" and length <= MAX_FILE_BYTES and cost <= budget:
            batch.append(identifier)
            budget -= cost
        if len(batch) >= MAX_FILES or budget <= 0:
            break
    if not batch:
        return indexed
    content = git(
        reader,
        "cat-file",
        "--batch",
        objects=objects,
        payload=b"\n".join(batch) + b"\n",
    )
    offset = 0
    for identifier in batch:
        newline = content.index(b"\n", offset)
        actual, kind, size = content[offset:newline].split(b" ")
        end = newline + 1 + int(size)
        value = content[newline + 1 : end]
        offset = end + 1
        if actual != identifier or kind != b"blob" or offset > len(content):
            raise Problem(422, "git_error", "No se pudo verificar un objeto Git.")
        try:
            text = value.decode("utf-8")
        except UnicodeError:
            continue
        if "\0" in text or SECRET.search(text):
            continue
        for path in candidates[identifier]:
            indexed.append(
                {"path": path, "text": text, "hash": hashlib.sha256(value).hexdigest()}
            )
            if len(indexed) >= MAX_FILES:
                return sorted(indexed, key=lambda item: item["path"])
    return sorted(indexed, key=lambda item: item["path"])


def index_source(settings: Settings, kind: str, source: str, requested: str | None):
    try:
        with TemporaryDirectory(prefix="devagent-git-") as tmp:
            scratch = Path(tmp)
            if requested and not SHA.fullmatch(requested):
                raise Problem(
                    422, "invalid_commit", "Indicá un SHA completo en hexadecimal."
                )
            with source_checkout(settings, kind, source, scratch, requested) as git_dir:
                regular(git_dir, directory=True)
                objects = git_dir / "objects"
                validate_objects(objects)
                commit = requested or commit_at(git_dir)
                reader = scratch / "reader"
                reader.mkdir()
                git(
                    reader,
                    "init",
                    "--quiet",
                    "--bare",
                    "--object-format=sha1",
                    "--template=",
                )
                if (
                    git(reader, "cat-file", "-t", commit, objects=objects).strip()
                    != b"commit"
                ):
                    raise Problem(
                        422,
                        "invalid_commit",
                        "El SHA solicitado debe identificar un commit.",
                    )
                tree = git(reader, "ls-tree", "-r", "-z", commit, objects=objects)
                return commit, blobs(reader, objects, parse_tree(tree))
    except Problem:
        raise
    except (OSError, UnicodeError, ValueError, KeyError) as exc:
        raise Problem(
            422, "invalid_source", "No se pudo leer la estructura del repositorio."
        ) from exc

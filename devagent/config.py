"""Workstation configuration and API errors."""

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit


class Problem(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def load_env(path: Path = Path(".env")) -> None:
    if path.is_file():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            key, sep, value = line.partition("=")
            if sep and re.fullmatch(r"DEVAGENT_[A-Z_]+", key.strip()):
                os.environ.setdefault(key.strip(), value.strip())


@dataclass(frozen=True)
class Settings:
    data: Path
    repo_root: Path | None = None
    remotes: tuple[str, ...] = ()
    ollama: str = "http://127.0.0.1:11434"
    model: str = "qwen3.5:9b"
    test_image: str = ""
    port: int = 8765
    trusted_tests: tuple[tuple[str, str], ...] = ()
    node_test_image: str = ""
    private_remote: str = ""
    git_username: str = "x-access-token"
    git_token: str = field(default="", repr=False)
    git_ca_file: Path | None = None
    embedding_model: str = "qwen3-embedding:0.6b-q8_0"
    max_context: int = 8192

    @classmethod
    def from_env(cls):
        load_env()
        root = os.getenv("DEVAGENT_REPO_ROOT", "")
        ollama = os.getenv("DEVAGENT_OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
        address = urlsplit(ollama)
        if (
            address.scheme != "http"
            or address.hostname not in {"127.0.0.1", "localhost"}
            or address.username
            or address.password
            or address.path
            or address.query
            or address.fragment
        ):
            raise ValueError("DEVAGENT_OLLAMA_URL must be a loopback HTTP origin")
        image = os.getenv("DEVAGENT_TEST_IMAGE", "")
        node_image = os.getenv("DEVAGENT_NODE_TEST_IMAGE", "")
        if any(
            value and not re.fullmatch(r"sha256:[a-f0-9]{64}", value)
            for value in (image, node_image)
        ):
            raise ValueError("Test images must be local image IDs (sha256:...)")
        remotes = tuple(
            item.strip()
            for item in os.getenv("DEVAGENT_ALLOWED_REMOTES", "").split(",")
            if item.strip()
        )
        private_remote = os.getenv("DEVAGENT_PRIVATE_REMOTE", "")
        git_token = os.getenv("DEVAGENT_GIT_TOKEN", "")
        username = os.getenv("DEVAGENT_GIT_USERNAME", "x-access-token")
        if private_remote and private_remote not in remotes:
            raise ValueError(
                "The private remote must also be in DEVAGENT_ALLOWED_REMOTES"
            )
        if git_token and (
            not private_remote or not re.fullmatch(r"[\x21-\x7e]{1,1024}", git_token)
        ):
            raise ValueError(
                "Use a token scoped to the exact configured private remote"
            )
        if not re.fullmatch(r"[A-Za-z0-9_.@-]{1,100}", username):
            raise ValueError("Invalid DEVAGENT_GIT_USERNAME")
        max_context = os.getenv("DEVAGENT_MAX_CONTEXT", "8192")
        if not max_context.isdigit() or not 4096 <= int(max_context) <= 32768:
            raise ValueError(
                "DEVAGENT_MAX_CONTEXT must be an integer between 4096 and 32768"
            )
        ca = os.getenv("DEVAGENT_GIT_CA_FILE", "")
        trusted = json.loads(os.getenv("DEVAGENT_TRUSTED_TEST_REPOS", "{}"))
        if not isinstance(trusted, dict) or any(
            value not in ("python-unittest", "node-test") for value in trusted.values()
        ):
            raise ValueError(
                "DEVAGENT_TRUSTED_TEST_REPOS must map sources to supported test profiles"
            )
        repo_root = Path(root).resolve(strict=True) if root else None
        profiles = []
        for source, profile in trusted.items():
            if source.startswith("https://"):
                if source not in remotes:
                    raise ValueError(
                        "A trusted HTTPS test source must also be an allowed remote"
                    )
            else:
                local = Path(source).resolve(strict=True)
                if (
                    not repo_root
                    or not local.is_dir()
                    or not local.is_relative_to(repo_root)
                ):
                    raise ValueError(
                        "A trusted local test source must be inside DEVAGENT_REPO_ROOT"
                    )
                source = str(local)
            profiles.append((source, profile))
        return cls(
            data=Path(os.getenv("DEVAGENT_DATA_DIR", ".devagent")).resolve(),
            repo_root=repo_root,
            remotes=remotes,
            ollama=ollama,
            model=os.getenv("DEVAGENT_MODEL", "qwen3.5:9b"),
            test_image=image,
            port=int(os.getenv("DEVAGENT_PORT", "8765")),
            trusted_tests=tuple(profiles),
            node_test_image=node_image,
            private_remote=private_remote,
            git_username=username,
            git_token=git_token,
            git_ca_file=Path(ca).resolve(strict=True) if ca else None,
            embedding_model=os.getenv(
                "DEVAGENT_EMBEDDING_MODEL", "qwen3-embedding:0.6b-q8_0"
            ),
            max_context=int(max_context),
        )

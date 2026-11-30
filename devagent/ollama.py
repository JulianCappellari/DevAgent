"""Loopback-only Ollama transport with validated structured results."""

import json
import re
import time
from typing import Literal
from urllib.error import URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .config import Problem
from .tools import ToolRequest


class ClosedModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Citation(ClosedModel):
    path: str = Field(min_length=1, max_length=500)
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)
    claim: str = Field(min_length=1, max_length=1000)
    severity: Literal["high", "medium", "low", "info"]
    confidence: float = Field(ge=0, le=1)


class Edit(ClosedModel):
    path: str = Field(min_length=1, max_length=500)
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)
    replacement: str = Field(max_length=4000)


class Answer(ClosedModel):
    answer: str = Field(min_length=1, max_length=5000)
    findings: list[Citation] = Field(max_length=12)
    edit: Edit | None = None
    tool_request: ToolRequest | None = None


class EditDraft(ClosedModel):
    edit: Edit | None


ANSWER_PREFIX = re.compile(r'\s*\{\s*"answer"\s*:\s*"')


def preview_answer(content):
    opening = ANSWER_PREFIX.match(content)
    if not opening:
        return ""
    try:
        text, _end = json.JSONDecoder().raw_decode(content[opening.end() - 1 :])
        return text[:5000] if isinstance(text, str) else ""
    except ValueError:
        # Decode only characters and complete escape sequences from the still-open string.
        suffix = content[opening.end() :]
        end = 0
        while end < len(suffix):
            char = suffix[end]
            if char == '"' or ord(char) < 32:
                break
            if char == "\\":
                length = 6 if suffix[end + 1 : end + 2] == "u" else 2
                if end + length > len(suffix):
                    break
                end += length
            else:
                end += 1
        try:
            return json.loads('"' + suffix[:end] + '"')[:5000]
        except ValueError:
            return ""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


class Ollama:
    def __init__(self, settings):
        self.settings = settings
        self.client = build_opener(ProxyHandler({}), NoRedirect())

    def request(self, route, data=None, timeout=2, limit=250_000):
        request = Request(
            self.settings.ollama + route,
            json.dumps(data).encode() if data is not None else None,
            {"Content-Type": "application/json"},
        )
        deadline = time.monotonic() + timeout
        try:
            with self.client.open(request, timeout=timeout) as result:
                chunks = bytearray()
                while len(chunks) <= limit:
                    if time.monotonic() >= deadline:
                        raise TimeoutError
                    chunk = result.read1(16384)
                    if not chunk:
                        return json.loads(chunks)
                    chunks.extend(chunk)
        except (URLError, OSError, ValueError) as exc:
            raise Problem(
                503,
                "ollama_unavailable",
                "Ollama no respondió. Verificá el servicio local y el modelo configurado.",
            ) from exc
        raise Problem(
            503,
            "ollama_response_limit",
            "Ollama devolvió una respuesta demasiado grande.",
        )

    def health(self):
        try:
            data = self.request("/api/tags")
            names = {item["name"] for item in data["models"]}
            return {
                "state": "ready" if self.settings.model in names else "missing_model",
                "model": self.settings.model,
            }
        except (Problem, KeyError, TypeError):
            return {"state": "offline", "model": self.settings.model}

    def embedding_digest(self):
        try:
            models = self.request("/api/tags")["models"]
            return next(
                item["digest"]
                for item in models
                if item["name"] == self.settings.embedding_model
            )
        except (KeyError, TypeError, StopIteration) as exc:
            raise Problem(
                503,
                "embedding_model_missing",
                "Descargá el modelo de embeddings configurado en Ollama.",
            ) from exc

    def embed(self, texts, timeout):
        data = self.request(
            "/api/embed",
            {
                "model": self.settings.embedding_model,
                "input": texts,
                "truncate": True,
                "keep_alive": "2m",
            },
            timeout=timeout,
            limit=2_000_000,
        )
        try:
            result = data["embeddings"]
            if len(result) != len(texts):
                raise ValueError
            return result
        except (KeyError, ValueError, TypeError) as exc:
            raise Problem(
                503,
                "embedding_invalid",
                "Ollama devolvió un índice semántico inválido.",
            ) from exc

    def chat(self, system, goal, context, timeout, on_delta=None):
        return self.structured(Answer, system, goal, context, timeout, on_delta)

    def propose_edit(self, system, finding, context, timeout):
        instruction = (
            system
            + " Your single task now is to propose precise replacement source code for the selected finding. "
            "If the supplied lines establish a safe correction, return a non-null edit. "
            "Keep existing behavior outside the proposed range and preserve indentation. "
            "The replacement must rewrite every line of the chosen range, keeping untouched arguments and brackets."
        )
        result, metrics = self.structured(
            EditDraft, instruction, finding, context, timeout
        )
        return result.edit, metrics

    def structured(self, schema, system, goal, context, timeout, on_delta=None):
        body = {
            "model": self.settings.model,
            "stream": False,
            "think": False,
            "format": schema.model_json_schema(),
            "messages": [
                {"role": "system", "content": system},
                {
                    "role": "user",
                    "content": json.dumps(
                        {"goal": goal, "source_data": context}, ensure_ascii=False
                    ),
                },
            ],
            "options": {
                "temperature": 0,
                "num_ctx": self.settings.max_context,
                "num_predict": 1400,
            },
        }
        output = (
            self.stream_chat(body, timeout, on_delta)
            if on_delta
            else self.request("/api/chat", body, timeout)
        )
        try:
            answer = schema.model_validate_json(
                output["message"]["content"], strict=True
            )
        except (KeyError, TypeError, ValidationError) as exc:
            raise Problem(
                503,
                "ollama_invalid",
                "El modelo no devolvió una respuesta con el formato estructurado.",
            ) from exc
        metrics = {
            key: output[key]
            for key in (
                "total_duration",
                "load_duration",
                "prompt_eval_count",
                "eval_count",
                "eval_duration",
                "first_token_ms",
            )
            if isinstance(output.get(key), int) and 0 <= output[key] < 10**15
        }
        return answer, metrics

    def stream_chat(self, body, timeout, on_delta):
        request = Request(
            self.settings.ollama + "/api/chat",
            json.dumps({**body, "stream": True}).encode(),
            {"Content-Type": "application/json"},
        )
        started = time.monotonic()
        first = None
        sent = ""
        content = ""
        emitted_at = started
        received = 0
        try:
            with self.client.open(request, timeout=timeout) as result:
                for packed in iter(lambda: result.readline(32_001), b""):
                    received += len(packed)
                    now = time.monotonic()
                    if (
                        received > 600_000
                        or len(packed) > 32_000
                        or now - started >= timeout
                    ):
                        raise Problem(
                            503,
                            "ollama_stream_limit",
                            "Ollama superó el plazo o tamaño de respuesta.",
                        )
                    piece = json.loads(packed)
                    fragment = piece.get("message", {}).get("content", "")
                    if fragment:
                        if not isinstance(fragment, str):
                            raise ValueError
                        if first is None:
                            first = round((now - started) * 1000)
                        content += fragment
                    visible = preview_answer(content)
                    if (
                        visible.startswith(sent)
                        and visible != sent
                        and (now - emitted_at >= 0.35 or piece.get("done"))
                    ):
                        # JSON may split a supplementary Unicode character across two escapes.
                        try:
                            visible.encode("utf-8")
                        except UnicodeError:
                            visible = sent
                        if visible != sent:
                            on_delta(visible[len(sent) :])
                            sent, emitted_at = visible, now
                    if piece.get("done") is True:
                        return {
                            **piece,
                            "message": {"content": content},
                            "first_token_ms": first,
                        }
        except (URLError, OSError, TypeError, ValueError, AttributeError) as exc:
            raise Problem(
                503,
                "ollama_unavailable",
                "Se interrumpió la respuesta en vivo de Ollama.",
            ) from exc
        raise Problem(
            503,
            "ollama_invalid",
            "La respuesta en vivo terminó sin un resultado completo.",
        )

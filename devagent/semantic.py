"""Commit-scoped embeddings and bounded fusion with lexical search."""

import math
import struct
import time
from itertools import islice, zip_longest

from .config import Problem

CHUNK_LIMIT = 240
BATCH_SIZE = 12


def chunks_for(item):
    lines = item["text"].splitlines()
    for offset in range(0, len(lines), 18):
        selected = lines[offset : offset + 22]
        snippet = "\n".join(line[:350] for line in selected)
        if snippet.strip():
            yield (item["path"], offset + 1, offset + len(selected), snippet)


def normalized(values):
    if (
        not isinstance(values, list)
        or not 1 <= len(values) <= 4096
        or any(
            not isinstance(value, (float, int))
            or isinstance(value, bool)
            or not math.isfinite(value)
            for value in values
        )
    ):
        raise Problem(
            503,
            "embedding_invalid",
            "La respuesta de embeddings tiene un formato inesperado.",
        )
    length = math.hypot(*values)
    if not math.isfinite(length) or not length:
        raise Problem(
            503, "embedding_invalid", "El modelo no devolvió un vector utilizable."
        )
    return [value / length for value in values]


def get_index(db, snapshot_id):
    row = db.execute(
        "SELECT model,digest,dimensions,chunks,truncated,created FROM semantic_indexes WHERE snapshot_id=?",
        (snapshot_id,),
    ).fetchone()
    return dict(row) if row is not None else None


def build_index(store, provider, snapshot_id):
    with store.embedding_slot():
        deadline = time.monotonic() + 90
        model = provider.settings.embedding_model
        if not model:
            raise Problem(
                503, "semantic_disabled", "Configurá un modelo local de embeddings."
            )
        digest = provider.embedding_digest()
        with store.connect() as db:
            store.snapshot(db, snapshot_id)
            previous = get_index(db, snapshot_id)
            if previous and previous["model"] == model and previous["digest"] == digest:
                return previous
            files = db.execute(
                "SELECT path,text FROM files WHERE snapshot_id=? ORDER BY path",
                (snapshot_id,),
            )
            candidates = list(
                islice(
                    (chunk for item in files for chunk in chunks_for(item)),
                    CHUNK_LIMIT + 1,
                )
            )
        if not candidates:
            raise Problem(
                422,
                "semantic_empty",
                "El snapshot no contiene texto apto para indexar.",
            )
        stored = []
        dimensions = None
        for offset in range(0, min(len(candidates), CHUNK_LIMIT), BATCH_SIZE):
            group = candidates[offset : min(offset + BATCH_SIZE, CHUNK_LIMIT)]
            pending = deadline - time.monotonic()
            if pending <= 1:
                raise Problem(
                    503,
                    "semantic_timeout",
                    "El modelo agotó el tiempo del índice semántico.",
                )
            inputs = [f"{path}\n{source}" for path, _, _, source in group]
            for (path, start, end, _), values in zip(
                group, provider.embed(inputs, min(20, pending)), strict=True
            ):
                vector = normalized(values)
                dimensions = dimensions or len(vector)
                if len(vector) != dimensions:
                    raise Problem(
                        503,
                        "embedding_dimensions",
                        "El modelo cambió la dimensión de los vectores.",
                    )
                stored.append(
                    (
                        snapshot_id,
                        path,
                        start,
                        end,
                        struct.pack(f"<{dimensions}f", *vector),
                    )
                )
        if provider.embedding_digest() != digest:
            raise Problem(
                409,
                "embedding_changed",
                "El modelo cambió mientras se actualizaba el índice.",
            )
        with store.connect(write=True) as db:
            store.snapshot(db, snapshot_id)
            db.execute(
                "DELETE FROM semantic_indexes WHERE snapshot_id=?", (snapshot_id,)
            )
            db.execute(
                "INSERT INTO semantic_indexes(snapshot_id,model,digest,dimensions,chunks,truncated) VALUES (?,?,?,?,?,?)",
                (
                    snapshot_id,
                    model,
                    digest,
                    dimensions,
                    len(stored),
                    len(candidates) > CHUNK_LIMIT,
                ),
            )
            db.executemany(
                "INSERT INTO semantic_chunks(snapshot_id,path,start_line,end_line,vector) VALUES (?,?,?,?,?)",
                stored,
            )
            return get_index(db, snapshot_id)


def semantic_search(store, provider, snapshot_id, query, limit, timeout=12):
    with store.connect() as db:
        index = get_index(db, snapshot_id)
        if not index:
            raise Problem(
                409,
                "semantic_missing",
                "Creá el índice semántico de este snapshot primero.",
            )
        stored = list(
            db.execute(
                "SELECT path,start_line,end_line,vector FROM semantic_chunks WHERE snapshot_id=?",
                (snapshot_id,),
            )
        )
    if (
        index["model"] != provider.settings.embedding_model
        or index["digest"] != provider.embedding_digest()
    ):
        raise Problem(
            409,
            "embedding_changed",
            "Volvé a indexar este snapshot con el modelo local actual.",
        )
    vector = normalized(
        provider.embed(
            [
                f"Instruct: Retrieve repository code relevant to the question.\nQuery: {query}"
            ],
            timeout,
        )[0]
    )
    if (
        len(vector) != index["dimensions"]
        or index["digest"] != provider.embedding_digest()
    ):
        raise Problem(
            409,
            "embedding_changed",
            "El modelo de búsqueda cambió. Volvé a crear el índice.",
        )
    data_format = f"<{len(vector)}f"
    ranked = sorted(
        stored,
        key=lambda row: (
            -math.fsum(
                a * b for a, b in zip(vector, struct.unpack(data_format, row["vector"]))
            )
        ),
    )
    results = []
    with store.connect() as db:
        for row in ranked[:limit]:
            file = db.execute(
                "SELECT text FROM files WHERE snapshot_id=? AND path=?",
                (snapshot_id, row["path"]),
            ).fetchone()
            if file:
                lines = file["text"].splitlines()[
                    row["start_line"] - 1 : row["end_line"]
                ]
                preview = " ".join(line.strip() for line in lines if line.strip())[:320]
                results.append(
                    {
                        "path": row["path"],
                        "line": row["start_line"],
                        "end_line": row["end_line"],
                        "preview": preview,
                        "match": "semantic",
                    }
                )
    return results


def fuse(lexical, semantic, limit):
    result, used = [], set()
    for pair in zip_longest(lexical, semantic):
        for hit in pair:
            if hit and (hit["path"], hit["line"]) not in used:
                used.add((hit["path"], hit["line"]))
                result.append(hit)
                if len(result) == limit:
                    return result
    return result

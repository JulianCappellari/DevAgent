"""SQLite persistence, transaction boundaries and owner-scoped reads."""

import json
import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path
from uuid import uuid4

from .config import Problem
from .review import symbols
from .syntax import JS, TS

OWNER = "workstation"


def uid() -> str:
    return str(uuid4())


def object_row(cursor) -> dict:
    row = cursor.fetchone()
    if row is None:
        raise Problem(404, "not_found", "El recurso no existe en este espacio.")
    return dict(row)


class Store:
    def __init__(self, folder: Path):
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path = folder / "workspace.sqlite3"
        with closing(sqlite3.connect(self.path, isolation_level=None, timeout=5)) as db:
            db.execute("PRAGMA auto_vacuum = INCREMENTAL")
            db.execute("PRAGMA journal_mode = WAL")
        with self.connect(write=True) as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                schema = (
                    Path(__file__).with_name("schema.sql").read_text(encoding="utf-8")
                )
                for stmt in schema.split(";"):
                    if stmt.strip():
                        db.execute(stmt)
            if version <= 1:
                db.execute("ALTER TABLE runs ADD COLUMN suggestion TEXT")
            if version <= 2:
                db.execute(
                    "ALTER TABLE runs ADD COLUMN want_fix INTEGER NOT NULL DEFAULT 0 CHECK (want_fix IN (0,1))"
                )
            if version <= 3:
                migration = (
                    Path(__file__)
                    .with_name("schema_v4.sql")
                    .read_text(encoding="utf-8")
                )
                for stmt in migration.split(";"):
                    if stmt.strip():
                        db.execute(stmt)
                db.execute("PRAGMA user_version = 4")
            if version <= 4:
                db.execute(
                    "ALTER TABLE test_runs ADD COLUMN profile TEXT NOT NULL DEFAULT 'fixture' "
                    "CHECK (profile IN ('fixture','python-unittest','node-test'))"
                )
                if version:
                    backfill_symbols(db)
                db.execute("PRAGMA user_version = 5")
            if version <= 5:
                migration = (
                    Path(__file__)
                    .with_name("schema_v6.sql")
                    .read_text(encoding="utf-8")
                )
                for stmt in migration.split(";"):
                    if stmt.strip():
                        db.execute(stmt)
                db.execute("PRAGMA user_version = 6")
            elif version != 6:
                raise RuntimeError("Unsupported database schema")

    @contextmanager
    def connect(self, *, write=False):
        db = sqlite3.connect(self.path, isolation_level=None, timeout=5)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("PRAGMA secure_delete = ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def repositories(self, db):
        result = []
        for row in db.execute(
            "SELECT id,name,kind,created FROM repositories WHERE owner=? ORDER BY created DESC,rowid DESC",
            (OWNER,),
        ):
            repo = dict(row)
            repo["snapshots"] = [
                dict(snap)
                for snap in db.execute(
                    """SELECT s.id,s.sha,s.created,(SELECT count(*) FROM files f WHERE f.snapshot_id=s.id) AS files
                   FROM snapshots s WHERE s.repo_id=? ORDER BY s.created DESC,s.rowid DESC""",
                    (repo["id"],),
                )
            ]
            result.append(repo)
        return result

    @contextmanager
    def embedding_slot(self):
        now, token = time.time(), uid()
        with self.connect(write=True) as db:
            busy = db.execute(
                "SELECT 1 FROM runs WHERE mode='chat' AND lease_until>?", (now,)
            ).fetchone()
            busy = (
                busy
                or db.execute(
                    "SELECT 1 FROM embedding_slot WHERE lease_until>?", (now,)
                ).fetchone()
            )
            if busy:
                raise Problem(
                    429, "model_busy", "Ollama está procesando otra operación local."
                )
            db.execute(
                "INSERT OR REPLACE INTO embedding_slot(id,token,lease_until) VALUES (1,?,?)",
                (token, now + 120),
            )
        try:
            yield
        finally:
            with self.connect(write=True) as db:
                db.execute("DELETE FROM embedding_slot WHERE token=?", (token,))

    def repo(self, db, identifier):
        return object_row(
            db.execute(
                "SELECT * FROM repositories WHERE id=? AND owner=?", (identifier, OWNER)
            )
        )

    def snapshot(self, db, identifier):
        return object_row(
            db.execute(
                """SELECT s.*,r.name,r.kind FROM snapshots s JOIN repositories r ON s.repo_id=r.id
               WHERE s.id=? AND r.owner=?""",
                (identifier, OWNER),
            )
        )

    def run(self, db, identifier):
        return object_row(
            db.execute(
                """SELECT a.*,s.sha,r.name,r.kind FROM runs a JOIN snapshots s ON a.snapshot_id=s.id
               JOIN repositories r ON s.repo_id=r.id WHERE a.id=? AND r.owner=?""",
                (identifier, OWNER),
            )
        )

    def patch(self, db, identifier):
        return object_row(
            db.execute(
                """SELECT p.*,a.snapshot_id,s.sha,r.kind,r.source FROM patches p JOIN runs a ON p.run_id=a.id
               JOIN snapshots s ON a.snapshot_id=s.id JOIN repositories r ON s.repo_id=r.id
               WHERE p.id=? AND r.owner=?""",
                (identifier, OWNER),
            )
        )

    def publish(self, db, kind, source, name, sha, files, existing_repo=None):
        existing = db.execute(
            "SELECT id FROM repositories WHERE owner=? AND kind=? AND source=?",
            (OWNER, kind, source),
        ).fetchone()
        if existing_repo and (existing is None or existing["id"] != existing_repo):
            raise Problem(
                404, "not_found", "El repositorio se eliminó durante la importación."
            )
        repo_id = existing["id"] if existing else uid()
        if not existing:
            if (
                db.execute(
                    "SELECT count(*) FROM repositories WHERE owner=?", (OWNER,)
                ).fetchone()[0]
                >= 30
            ):
                raise Problem(
                    429, "workspace_limit", "El espacio admite hasta 30 repositorios."
                )
            db.execute(
                "INSERT INTO repositories(id,owner,kind,source,name) VALUES (?,?,?,?,?)",
                (repo_id, OWNER, kind, source, name),
            )
        existing = db.execute(
            "SELECT id FROM snapshots WHERE repo_id=? AND sha=?", (repo_id, sha)
        ).fetchone()
        if existing:
            return self.snapshot(db, existing["id"])
        count = db.execute("SELECT count(*) FROM snapshots").fetchone()[0]
        if count >= 40:
            raise Problem(
                429, "workspace_limit", "El espacio admite hasta 40 snapshots."
            )
        snapshot_id = uid()
        db.execute(
            "INSERT INTO snapshots(id,repo_id,sha) VALUES (?,?,?)",
            (snapshot_id, repo_id, sha),
        )
        db.executemany(
            "INSERT INTO files(snapshot_id,path,text,hash,symbols) VALUES (?,?,?,?,?)",
            [
                (
                    snapshot_id,
                    item["path"],
                    item["text"],
                    item["hash"],
                    json.dumps(item["symbols"], ensure_ascii=False),
                )
                for item in files
            ],
        )
        return self.snapshot(db, snapshot_id)


def prepare_files(files):
    for item in files:
        item["symbols"] = symbols(item["path"], item["text"])
    return files


def backfill_symbols(db):
    patterns = sorted(JS | TS)
    where = " OR ".join("lower(path) LIKE ?" for _ in patterns)
    rows = db.execute(
        "SELECT rowid,path,text FROM files WHERE " + where,
        tuple("%" + extension for extension in patterns),
    )
    while batch := rows.fetchmany(100):
        db.executemany(
            "UPDATE files SET symbols=? WHERE rowid=?",
            [
                (
                    json.dumps(symbols(item["path"], item["text"]), ensure_ascii=False),
                    item["rowid"],
                )
                for item in batch
            ],
        )


def append_event(db, run_id, tool, message):
    db.execute(
        """INSERT INTO events (run_id,seq,tool,message)
           SELECT ?,coalesce(max(seq),0)+1,?,? FROM events WHERE run_id=?""",
        (run_id, tool, message, run_id),
    )


def recover_tests(db, cutoff):
    db.execute(
        """UPDATE patches SET status='failed' WHERE id IN (SELECT patch_id FROM test_runs
                  WHERE status='running' AND created<?)""",
        (cutoff,),
    )
    db.execute(
        """UPDATE test_runs SET status='indeterminate',summary='La prueba quedó interrumpida.'
                  WHERE status='running' AND created<?""",
        (cutoff,),
    )

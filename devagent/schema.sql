CREATE TABLE repositories (
    id TEXT PRIMARY KEY,
    owner TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('demo','local','git')),
    source TEXT NOT NULL,
    name TEXT NOT NULL,
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (owner, kind, source)
);
CREATE TABLE snapshots (
    id TEXT PRIMARY KEY,
    repo_id TEXT NOT NULL REFERENCES repositories(id) ON DELETE CASCADE,
    sha TEXT NOT NULL CHECK (length(sha) = 40),
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (repo_id, sha)
);
CREATE TABLE files (
    snapshot_id TEXT NOT NULL REFERENCES snapshots(id) ON DELETE CASCADE,
    path TEXT NOT NULL,
    text TEXT NOT NULL,
    hash TEXT NOT NULL,
    symbols TEXT NOT NULL,
    PRIMARY KEY (snapshot_id, path)
);
CREATE TABLE runs (
    id TEXT PRIMARY KEY,
    snapshot_id TEXT NOT NULL REFERENCES snapshots(id) ON DELETE CASCADE,
    mode TEXT NOT NULL CHECK (mode IN ('static','chat')),
    goal TEXT NOT NULL,
    steps INTEGER NOT NULL CHECK (steps BETWEEN 1 AND 8),
    status TEXT NOT NULL CHECK (status IN ('queued','running','completed','partial','failed','cancelled')),
    answer TEXT,
    error TEXT,
    model TEXT,
    prompt_version TEXT,
    metrics TEXT,
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    started REAL,
    lease_until REAL,
    attempts INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX runs_queue ON runs(status, created, id);
CREATE INDEX runs_snapshot ON runs(snapshot_id, created);
CREATE TABLE events (
    run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    tool TEXT NOT NULL,
    message TEXT NOT NULL,
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (run_id, seq)
);
CREATE TABLE findings (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    path TEXT NOT NULL,
    start_line INTEGER NOT NULL,
    end_line INTEGER NOT NULL,
    claim TEXT NOT NULL,
    severity TEXT NOT NULL CHECK (severity IN ('high','medium','low','info')),
    evidence TEXT NOT NULL,
    classification TEXT NOT NULL CHECK (classification IN ('evidence','hypothesis')),
    rule TEXT,
    confidence REAL,
    CHECK (start_line > 0 AND end_line >= start_line)
);
CREATE INDEX findings_run ON findings(run_id);
CREATE TABLE patches (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    path TEXT NOT NULL,
    base_sha TEXT NOT NULL,
    base_hash TEXT NOT NULL,
    diff TEXT NOT NULL,
    hash TEXT NOT NULL,
    replacement TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('proposed','approved','rejected','testing','validated','failed')),
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (run_id, hash)
);
CREATE TABLE approvals (
    patch_id TEXT PRIMARY KEY REFERENCES patches(id) ON DELETE CASCADE,
    owner TEXT NOT NULL,
    sha TEXT NOT NULL,
    hash TEXT NOT NULL,
    decision TEXT NOT NULL CHECK (decision IN ('approved','rejected')),
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE test_runs (
    id TEXT PRIMARY KEY,
    patch_id TEXT NOT NULL REFERENCES patches(id) ON DELETE CASCADE,
    status TEXT NOT NULL CHECK (status IN ('running','completed','failed','indeterminate')),
    image TEXT NOT NULL,
    summary TEXT NOT NULL,
    exit_code INTEGER,
    elapsed_ms INTEGER,
    created REAL NOT NULL
);
CREATE INDEX test_runs_patch ON test_runs(patch_id, created);

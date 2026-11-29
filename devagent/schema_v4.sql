CREATE TABLE semantic_indexes (
    snapshot_id TEXT PRIMARY KEY REFERENCES snapshots(id) ON DELETE CASCADE,
    model TEXT NOT NULL,
    digest TEXT NOT NULL,
    dimensions INTEGER NOT NULL,
    chunks INTEGER NOT NULL,
    truncated INTEGER NOT NULL CHECK (truncated IN (0,1)),
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE semantic_chunks (
    snapshot_id TEXT NOT NULL REFERENCES semantic_indexes(snapshot_id) ON DELETE CASCADE,
    path TEXT NOT NULL,
    start_line INTEGER NOT NULL,
    end_line INTEGER NOT NULL,
    vector BLOB NOT NULL,
    PRIMARY KEY (snapshot_id, path, start_line),
    FOREIGN KEY (snapshot_id, path) REFERENCES files(snapshot_id, path) ON DELETE CASCADE
);
CREATE TABLE embedding_slot (
    id INTEGER PRIMARY KEY CHECK (id=1),
    token TEXT NOT NULL,
    lease_until REAL NOT NULL
);
ALTER TABLE runs ADD COLUMN deep_review INTEGER NOT NULL DEFAULT 0 CHECK (deep_review IN (0,1));

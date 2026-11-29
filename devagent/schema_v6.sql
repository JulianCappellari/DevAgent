CREATE TABLE tool_calls (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    attempt INTEGER NOT NULL CHECK (attempt >= 1),
    step_number INTEGER NOT NULL CHECK (step_number BETWEEN 1 AND 8),
    tool TEXT NOT NULL,
    args TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('completed','rejected','failed')),
    summary TEXT NOT NULL,
    duration_ms INTEGER NOT NULL CHECK (duration_ms >= 0),
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (run_id, attempt, step_number)
);
CREATE INDEX tool_calls_run ON tool_calls(run_id, attempt, step_number)

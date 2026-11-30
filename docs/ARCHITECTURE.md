# DevAgent architecture

Browser → FastAPI loopback → authorized services → SQLite. Git is the snapshot source and Ollama is the optional local model. The worker can share the API process or run independently. Each job claim is transactional and fenced by its attempt timestamp. A lease recovers interrupted reads and reviews. Cancellation prevents publishing late results. Model requests already in progress may continue until their timeout.

| Layer | Boundary |
| --- | --- |
| `devagent/git_source.py` | Validates root or exact HTTPS URL, reads committed Git objects in an isolated temporary reader, ignores checkout state and excludes links and common secret paths. |
| `devagent/store.py` | SQLite migrations, ownership-scoped reads, atomic indexing, foreign keys and cascades. |
| `devagent/tools.py` | `ToolRegistry.invoke(name, args)` for the allowlisted `search_code`, `read_file`, `list_symbols` and `run_static_checks`. Arguments use strict schemas; paths are normalized and must exist in the snapshot; reads are capped at 80 lines per range. Excerpts expand to the smallest enclosing Tree-sitter/AST symbol (up to 60 lines). |
| `devagent/worker.py` | Claims scoped reviews and runs the bounded agent loop. Every step (tool or model call) is a persisted `ToolCall` with attempt, step number, arguments, status and duration. Validates final citations and model drafts, persists findings, and retries transient model failures at most twice with backoff. |
| `devagent/api.py` | Session, request limits and Origin/Host checks, line-range patches, approval and report endpoints. |
| `devagent/sandbox.py` | Runs fixed Python unittest and Node profiles against an explicitly trusted snapshot plus its approved edit. The fixture retains its exact built-in correction profile. |
| `devagent/semantic.py` | Embeds bounded code fragments, stores vectors by snapshot, model digest and dimension, and combines lexical and semantic ranks. |
| `devagent/syntax.py` | Uses Tree-sitter for JavaScript and TypeScript symbols and static checking. |
| `devagent/web` | Browser-native workspace, explorer, review, reports and settings, with no third-party runtime asset requests. |

A snapshot is unique on repository and SHA. Each file is unique within its snapshot. Indexed data is immutable. Proposing a patch creates a separate replacement and a diff. Approvals bind to the exact immutable base and diff hash and are single-decision. Running a test persists a separate outcome. A lost container response uses the indeterminate state.

Tracked limits include 25,000 tree entries, up to 1,500 indexed files, 96 KiB per file, 16 MiB indexed content per snapshot, 40 total snapshots and 240 semantic fragments per snapshot. Git import and object reads are time-bound. The imported HTTPS pack can temporarily exceed the indexed size. The private token is sent only for the exact configured HTTPS URL and lives in the Git process environment during that operation. The reader supports regular SHA-1 repositories. Linked worktrees, partial clones requiring remote objects, object alternates and Git SHA-256 repositories are outside the reader profile.

Chat workers and embedding requests coordinate through SQLite leases so a local workspace uses one Ollama operation at a time. The semantic search and review both check the live model digest. Reviews use lexical retrieval if the optional semantic index cannot be queried. Provisional tokens are sent through sequenced SSE events. Reports contain final answers and review events. Docker receives a bounded tar stream with filtered regular files, no host directory mappings and an immutable local image ID. Recovery marks interrupted tests indeterminate instead of automatically rerunning their side effects.

The operator owns all imported objects. The server requires the local code and a strict same-site cookie, verifies the Host and exact Origin for writes, and exposes no generic execution endpoint. API errors carry request IDs, with only error types and identifiers written on unexpected failures. File contents are treated as text in the UI, and model citations are checked against the context delivered to the model. Backups and the underlying local filesystem remain under the workstation operator's controls.

## Agent loop (chat mode)

1. `search_code` with the goal (lexical, fused with semantic ranks when an index exists).
2. `read_file` of symbol-bounded windows around the hits, merged per file within a 12,000-character budget.
3. Model turn. While at least three steps and 40 seconds remain (maximum three rounds), the model may return a `tool_request`. The backend validates it, runs the tool, appends the bounded result to `source_data` and calls the model again. A rejected request (for example `../` or a file outside the snapshot) is recorded as `rejected` and returned to the model as data. The last turn is told that tools are closed.
4. Invalid structured output is retried at most twice. Each retry is a step.
5. Citations outside the delivered excerpts are discarded. Model drafts are discarded when they break Python or JavaScript/TypeScript syntax, remove a `return`, `throw` or `raise` from the replaced lines, or truncate a kept line (for example `.fetchone()` to `.fetchone`). The reason is shown in the timeline.

If the Docker engine does not answer, a test run is recorded as `indeterminate` ("las pruebas no se ejecutaron"), never as a failing suite.

The loop never exceeds `max_steps` (1–8). `GET /v1/agent-runs/{id}/tool-calls` and the report list each step with its arguments. The model never receives shell, SQL or write tools.

## Observability

`python -m devagent` writes one JSON line per HTTP request (`request_id`, method, route template with identifiers replaced, status, duration) and per finished run (`run_id`, attempt, status, steps used, duration, model, prompt version, token counts, first-token latency, findings count). Query strings, file contents, goals and answers are never logged.

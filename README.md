# DevAgent

**A local-first AI code-review agent that cites its evidence and keeps the developer in charge.**

DevAgent indexes a Git commit, explores it with a bounded tool-using agent on a local LLM, cites every claim to exact file lines, proposes a diff, and validates the change in an isolated Docker sandbox. Nothing is applied or executed without explicit human approval. It needs no paid APIs or cloud services, and code never leaves the machine.

![DevAgent diagnosing a duplicate check-in bug with line-level citations](docs/portfolio/05-consulta-ia.png)

<p align="center">
  <em>The agent explains why a QR attendance kiosk flags an afternoon check-in as a duplicate, cites the SQL query at <code>repository.py:16–17</code>, and proposes the minimal fix.</em>
</p>

> The interface is in Spanish (Argentina); code, API and documentation are in English.

---

## The problem

Understanding an unfamiliar repository and reviewing a change take time. AI assistants help, but they also invent file names, cite the wrong lines and suggest edits nobody tested. Sending private code to a hosted model is not always an option either.

DevAgent addresses three things:

- **Evidence over eloquence.** Every finding points to a commit SHA, a file and a line range. The server checks each citation against the code the model actually received and discards any it cannot verify.
- **The human decides.** The model proposes. You approve a specific diff, bound to its base commit and content hash. Tests then run only on a disposable copy.
- **Local and private.** Ollama runs on your GPU. The app listens on loopback only and requires a per-launch access code.

## Highlights

| | |
| --- | --- |
| 🔎 **Immutable snapshots** | Imports a local or allow-listed HTTPS Git repository and reads only committed blobs. It pins the SHA and excludes secrets, dependencies, binaries and symlinks. |
| 🧭 **Code intelligence** | Builds Python AST and Tree-sitter (JS/TS) symbols and a module map, with lexical, semantic (local embeddings) and hybrid search. |
| 🤖 **Bounded agent** | The model may request only `search_code`, `read_file`, `list_symbols` or `run_static_checks`. Each request is validated, executed and recorded as a typed tool call, within an 8-step budget. |
| ✅ **Verified citations** | Excerpts follow symbol boundaries. Citations outside the delivered evidence are dropped, and model output is labeled as a hypothesis. |
| 🩹 **Guarded fixes** | Model drafts are discarded if they break syntax, remove a `return`/`throw`/`raise`, or truncate an existing line. |
| 🔐 **Approval bound to SHA and hash** | Approval is invalidated if the commit or diff changes. No free-form command from the model is ever executed. |
| 🐳 **Isolated test sandbox** | Trusted Python/Node test profiles run in Docker with no network, no host mounts, a read-only root filesystem, an unprivileged user, CPU/memory/PID limits and a timeout. |
| 📄 **Reproducible reports** | Markdown report with commit, findings, each agent step and its arguments, diff hash, test results and limitations. |

## Screenshots

### Explore a pinned commit

![Code explorer with search results, module map and source pinned to commit 0a2b2798](docs/portfolio/03-explorador-codigo.png)

Every view shows the snapshot SHA. Search results jump to the exact line, and the module map links symbols to their files.

<table>
  <tr>
    <td width="50%"><img src="docs/portfolio/04-busqueda-semantica.png" alt="Semantic search over code with local embeddings"></td>
    <td width="50%"><img src="docs/portfolio/02-resumen.png" alt="Workspace overview with indexed repositories"></td>
  </tr>
  <tr>
    <td><em>Semantic and hybrid search using a local embedding model.</em></td>
    <td><em>Workspace overview: indexed repositories and recent reviews.</em></td>
  </tr>
</table>

### Review with a bounded agent

<table>
  <tr>
    <td width="55%"><img src="docs/portfolio/06-pasos-del-agente.png" alt="Agent steps: search, read, model call, each with its duration"></td>
    <td width="45%"><img src="docs/portfolio/08-actividad-de-la-revision.png" alt="Live review timeline streamed over SSE"></td>
  </tr>
  <tr>
    <td><em>Each agent step is a persisted tool call within the step budget.</em></td>
    <td><em>Live timeline streamed over Server-Sent Events.</em></td>
  </tr>
</table>

![A second case: a stock reservation boundary bug in JavaScript](docs/portfolio/09-consulta-ia-inventario.png)

*A second scenario in JavaScript: the agent finds that `item.available <= quantity` rejects a reservation for exactly the available stock.*

### Approve a diff, then validate it in Docker

![Model-proposed diff approved and validated: the test suite passed on a copy of the snapshot](docs/portfolio/07-diff-aprobado-y-validado.png)

The fix above was **proposed by the model**. It was approved against its commit and diff hash, then validated in the sandbox: *"The suite passed on a copy of the approved snapshot · 563 ms."* The original repository is never modified.

<table>
  <tr>
    <td width="50%"><img src="docs/portfolio/10-analisis-estatico.png" alt="Deterministic static analysis finding a mutable default argument"></td>
    <td width="50%"><img src="docs/portfolio/12-configuracion.png" alt="Local services status: Ollama, sandbox, import options"></td>
  </tr>
  <tr>
    <td><em>Deterministic static rules (no LLM) labeled as evidence.</em></td>
    <td><em>Local service status and saved repositories.</em></td>
  </tr>
</table>

### Responsive

<p align="center">
  <img src="docs/portfolio/13-movil-resumen.png" alt="Mobile overview" width="260">
  &nbsp;&nbsp;
  <img src="docs/portfolio/14-movil-revision.png" alt="Mobile review" width="260">
  &nbsp;&nbsp;
  <img src="docs/portfolio/01-acceso.png" alt="Access code login" width="420">
</p>

A full-page capture and a [sample generated report](docs/portfolio/informe-ejemplo.md) are in [`docs/portfolio`](docs/portfolio). There is also a [2-minute walkthrough video](docs/DevAgent-demo.mp4).

## How it works

```mermaid
flowchart LR
    A[Git repo<br/>local or allow-listed HTTPS] -->|read committed blobs,<br/>exclude secrets| B[(Snapshot<br/>pinned SHA)]
    B --> C[Index<br/>AST · Tree-sitter · embeddings]
    C --> D{Review}
    D -->|static rules| F[Findings<br/>evidence]
    D -->|goal| E[Bounded agent<br/>≤ 8 typed tool calls]
    E <-->|structured JSON| L[Ollama<br/>local LLM]
    E -->|citations verified| F2[Findings<br/>hypotheses]
    F2 --> P[Diff proposal]
    P -->|human approval<br/>bound to SHA + hash| S[Docker sandbox<br/>no network · read-only]
    S --> R[Report]
    F --> R
```

**Agent loop.** The agent first searches the snapshot and reads symbol-bounded excerpts, prioritizing files named in the goal. It then calls the model with structured output. While budget remains, the model may ask for one more tool. The backend validates the request against strict schemas and the snapshot's file list, runs it, and feeds the bounded result back as data. Invalid output is retried at most twice, and transient model failures are requeued at most twice with backoff. Every step is stored as a `tool_call` row with attempt, step number, arguments, status and duration.

**Architecture.** A modular monolith: FastAPI API, a separate worker process (or embedded thread) with leases, heartbeats and fencing, SQLite as the source of truth and job queue, and a dependency-free browser UI. See [ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Tech stack

| Layer | Technology |
| --- | --- |
| Backend | Python 3.12, FastAPI, Pydantic (strict schemas), Uvicorn |
| Persistence | SQLite (WAL, foreign keys, versioned migrations), vectors stored with model digest and dimensions |
| Code intelligence | Python `ast`, Tree-sitter (JavaScript, TypeScript, TSX), Git object reader |
| AI | Ollama: `qwen3.5:9b` for reasoning, `qwen3-embedding:0.6b` for semantic search; structured JSON output and streaming |
| Sandbox | Docker (Python `unittest`, Node `node --test` profiles) |
| Frontend | Native HTML/CSS/JavaScript, strict CSP, Server-Sent Events |
| Testing | `unittest`, Playwright (Edge), live acceptance harness, frozen evaluation dataset |

## Results

| Check | Result |
| --- | --- |
| Deterministic test suite | **23 / 23** passing (API, authorization, agent loop, tool policy, migrations, backup) |
| Live acceptance with real Edge, Ollama and Docker | **9 / 9** passing ([cases](docs/ACCEPTANCE_CASES.md), [results](docs/ACCEPTANCE_2026-11-30.json)) |
| Seeded-defect location recall, 3 frozen runs (per-file review) | 18/20 · 18/20 · 17/20, against 10/20 for static rules alone; line precision ≈ 0.85 ([run 1](docs/EVALUATION_V2.json), [2](docs/EVALUATION_V2_run2.json), [3](docs/EVALUATION_V2_run3.json); measured on 2026-11-26, before the current agent loop) |
| Browser flow | Verified at 390, 768, 1024 and 1440 px |

The acceptance cases cover onboarding to a real open-source project (MarkupSafe at a pinned SHA), a SQL duplicate-check bug, a JavaScript boundary bug, model-drafted fixes validated in Docker, and negative cases: anonymous access, path traversal, excluded `.env` files, untrusted repositories and stale approvals.

These results come from specific fixtures on one workstation (RTX 4070 Super, 32 GB RAM). They do not certify general AI accuracy.

## Quick start

**Requirements:** Windows 11 (or Linux/macOS), Python 3.12+, Git. Optional: [Ollama](https://ollama.com) for AI reviews and Docker Desktop for the test sandbox.

```powershell
ollama pull qwen3.5:9b
ollama pull qwen3-embedding:0.6b-q8_0
docker pull python:3.13-slim
docker pull node:24-slim
.\start.ps1 -Sandbox
```

Open **http://127.0.0.1:8765** and enter the **access code printed in the terminal**. A new code is generated on every launch, and there are no user accounts.

Then:

1. Click **Cargar demo** to index the synthetic attendance repository.
2. In **Explorador**, search for `record` and open `attendance.py`.
3. In **Revisiones**, run **Análisis estático**, or choose **Consulta técnica** and ask: *"¿Por qué record comparte estado entre llamadas? Citá las líneas."*
4. Click **Usar corrección demo**, **Aprobar** and **Validar demo** to run the tests in Docker.
5. Download the **Informe** (report).

On other platforms:

```bash
python -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m devagent
```

## Configuration

Copy `.env.example` to `.env`. The main settings:

| Variable | Purpose |
| --- | --- |
| `DEVAGENT_REPO_ROOT` | Folder whose Git repositories may be imported (`.\start.ps1 -RepoRoot C:\repos`). |
| `DEVAGENT_ALLOWED_REMOTES` | Comma-separated list of exact HTTPS Git URLs allowed for import. Redirects are rejected. |
| `DEVAGENT_PRIVATE_REMOTE`, `DEVAGENT_GIT_TOKEN` | A read-only token sent only to that one URL. Keep the token in the process environment, not in files. |
| `DEVAGENT_MODEL`, `DEVAGENT_EMBEDDING_MODEL` | Local Ollama models. |
| `DEVAGENT_MAX_CONTEXT` | Model context (default 8192, minimum 4096). Evidence is sized to fit. Use 4096 when VRAM is tight. |
| `DEVAGENT_TRUSTED_TEST_REPOS` | JSON map of repository path or URL to `python-unittest` or `node-test`. Only these repositories can run tests. |
| `DEVAGENT_TEST_IMAGE`, `DEVAGENT_NODE_TEST_IMAGE` | Local image IDs (`sha256:…`) with the dependencies preinstalled. `start.ps1 -Sandbox` sets them. |

`docker compose up --build` runs a separate containerized workstation with host networking so Ollama stays on loopback. It has no Docker socket and no host repository mounts.

## Security model

- **Loopback only**, with a per-launch access code, an `HttpOnly` + `SameSite=Strict` session cookie, Host/Origin checks on every write, a strict CSP and request size limits.
- **Owner-scoped reads** on every object. Errors carry a `request_id` and never include internal details.
- **Prompt injection.** Source code, README files and tool results are passed as data, never as instructions. Limits and authorization are enforced in code, not in prompts.
- **No arbitrary execution.** The model has no shell, SQL or write tools. Tests run only fixed profiles for explicitly trusted repositories.
- **Secret hygiene.** Indexing skips `.env*`, keys, credentials and token-like content. Logs are structured JSON with route templates and contain no queries, code or answers.

See [ARCHITECTURE.md](docs/ARCHITECTURE.md) for the full threat model and controls.

## Testing

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m unittest tests.test_workbench tests.test_completion tests.test_agent_tools -v
.\.venv\Scripts\python.exe -m tests.browser_workbench
.\.venv\Scripts\python.exe -m tests.acceptance_workflows --python-image <id> --node-image <id>
.\.venv\Scripts\python.exe -m evals.benchmark --deep
.\.venv\Scripts\python.exe -m scripts.capture_portfolio --python-image <id> --node-image <id>
```

The last command regenerates every screenshot in this README from a clean, fully populated workspace.

Backups: `python -m devagent.backup create <file>` and `python -m devagent.backup restore <file> <empty-dir>`. Both check SQLite integrity and foreign keys.

## Limitations

- Single local operator, by design. It is not a multi-tenant service.
- Model answers and drafts are hypotheses, and their quality varies between runs. The sandbox and the human review exist for that reason.
- Static rules cover selected Python, JavaScript and TypeScript patterns.
- Docker isolation suits trusted repositories. Hostile code needs a dedicated VM or a specialized sandbox.
- Global precision targets beyond the seeded fixtures have not been independently measured.

## Documentation

[Product scope](docs/PRODUCT.md) · [Architecture](docs/ARCHITECTURE.md) · [Design](docs/DESIGN.md) · [Verification](docs/VERIFICATION.md) · [Acceptance cases](docs/ACCEPTANCE_CASES.md) · [Original specification (ES)](DevAgent_Especificacion.md)

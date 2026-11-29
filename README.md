# DevAgent

DevAgent is a local code-review workbench. It indexes committed files, helps you inspect evidence, and records review decisions against the exact commit and diff. The interface ships in Spanish.

## Local setup

Run this command from the project folder on Windows.

```powershell
.\start.ps1
```

Open **http://127.0.0.1:8765** and enter the access code printed in the terminal. Select **Cargar demo** to index the synthetic attendance repository. Search for `normalize` or open **Revisiones** and run **Análisis estático**. Use the built-in correction to generate a diff, approve it, and download the report.

The launcher uses Python 3.12+, Git and an isolated `.venv`. After upgrading an existing workspace, run `.\start.ps1 -Install` once to synchronize the pinned dependencies. On other platforms, or if PowerShell blocks scripts, use these commands.

```text
python -m venv .venv
# Windows
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m devagent
# Linux/macOS
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m devagent
```

### Optional integrations

| Capability | Setup |
| --- | --- |
| Import your repositories | Run `.\start.ps1 -RepoRoot 'C:\path\to\repos'`, or set `DEVAGENT_REPO_ROOT` in a local `.env`. Enter a relative path below that root or an absolute path inside it. Commit any changes you want to index to your source repository first. |
| Import from Git HTTPS | Set `DEVAGENT_ALLOWED_REMOTES` to a comma-separated list of exact HTTPS Git URLs. The server rejects other URLs and redirects. |
| Import a private Git repository | Add its exact URL to `DEVAGENT_ALLOWED_REMOTES` and set `DEVAGENT_PRIVATE_REMOTE` to that URL. Supply its read-only token as `DEVAGENT_GIT_TOKEN` in the launching terminal. The default username is `x-access-token`. Set `DEVAGENT_GIT_USERNAME` when your Git provider expects a different username. |
| Ask the local model | Run Ollama and use `ollama list` to verify `qwen3.5:9b`. Install it with `ollama pull qwen3.5:9b` if absent, or set `DEVAGENT_MODEL` to another installed compatible model. The provider uses a loopback URL and structured output. `DEVAGENT_MAX_CONTEXT` (default 8192, minimum 4096) sets the model context; DevAgent sizes the code evidence to fit it. Use 4096 when other GPU workloads leave too little VRAM for Ollama to load the model at 8192. |
| Search by meaning | Install `qwen3-embedding:0.6b-q8_0` in Ollama if absent. Open a snapshot in **Explorador**, choose **Crear índice semántico**, then choose **Semántica** or **Híbrida**. |
| Run tests for a trusted repository | Map its exact HTTPS URL or absolute local path to `python-unittest` or `node-test` in `DEVAGENT_TRUSTED_TEST_REPOS`. Launch with `.\start.ps1 -Sandbox`, approve the diff, and choose **Ejecutar pruebas**. |
| Validate the built-in change in Docker | Start Docker Desktop in Linux-container mode and launch with `.\start.ps1 -DemoSandbox`. Approve the fixture diff and choose **Validar demo**. |

Copy `.env.example` to `.env` to customize settings across restarts. Keep the data directory private and outside directories with cloud synchronization when indexing private repositories. On Windows, for example, use a separate directory under Local AppData by setting its full path in the local `.env`. The default data directory is `.devagent` relative to the launch folder. The launcher prints a new session code per restart.

A Python repository can be authorized by adding these settings to the local `.env`.

```dotenv
DEVAGENT_REPO_ROOT=C:/repos
DEVAGENT_TRUSTED_TEST_REPOS={"C:/repos/attendance":"python-unittest"}
```

The sandbox launcher uses the installed `python:3.13-slim` and `node:24-slim` images. Pull a required image if it is absent. To use a different prebuilt image or run natively on Linux, set `DEVAGENT_TEST_IMAGE` or `DEVAGENT_NODE_TEST_IMAGE` to its local `sha256:…` image ID. The image must already contain required dependencies. The container receives the filtered snapshot and the approved replacement.

The private token belongs in the process environment. Scope it to reading the selected repository. The optional `DEVAGENT_GIT_CA_FILE` configures a custom certificate authority for that private remote.

### Docker Compose

`docker compose up --build` starts a separate workstation and disk volume. It uses host networking so DevAgent and Ollama stay on loopback. On Docker Desktop, enable host networking before using this option. Use the native launch to access existing Windows repositories or validate suites with Docker; the Compose container runs without a Docker socket or host repository mounts.

## Features and architecture

The browser serves a native interface from FastAPI. Git reads committed blobs through a temporary reader workspace. SQLite keeps snapshots, files, symbols, queued runs, events, findings, patches and decisions. A worker runs one model job at a time. Run `python -m devagent.worker` and launch `python -m devagent --external-worker` to run the worker separately. The review timeline supports SSE, with persisted sequence numbers on reconnect.

Chat reviews run a bounded agent: the model can request the allowlisted `search_code`, `read_file`, `list_symbols` and `run_static_checks` tools, which the backend validates against the snapshot before running. Every step is recorded as a tool call with its arguments, shown under **Pasos del agente** and in the report, and the run never exceeds its step budget. Deterministic checks use Python AST and Tree-sitter for JavaScript and TypeScript. The explorer includes a module map, symbol ranges, and lexical, semantic and hybrid search. Chat receives bounded, line-numbered excerpts and shows incoming answer text provisionally. The server checks final citation ranges and treats model observations as hypotheses. Choose **Revisar los archivos por separado** to inspect several files within the step budget.

A diff is built from a line-range replacement, then bound to its snapshot SHA and hash. The original checkout is read-only to DevAgent. Docker runs fixed profiles for explicitly authorized sources. The preloaded Linux image runs as an unprivileged user with network disabled, no host mounts, a read-only root filesystem and a timeout.

## Verification and recovery

Install `requirements-dev.txt` to run the API suite and the browser flow. Edge is the default Playwright channel on Windows. Set `DEVAGENT_BROWSER_CHANNEL=chrome` if using Chrome.

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_workbench tests.test_completion tests.test_agent_tools -v
.\.venv\Scripts\python.exe -m tests.browser_workbench
.\.venv\Scripts\python.exe -m tests.live_integrations --model qwen3.5:9b --semantic
.\.venv\Scripts\python.exe -m evals.benchmark --deep
```

Create a consistent backup with `python -m devagent.backup create <new-file>`. Restore with `python -m devagent.backup restore <backup-file> <empty-data-directory>`, then launch a separate instance against that directory. The copy checks SQLite integrity and foreign keys. The backup contains the indexed source and should be protected like the original.

## Security and limits

The app listens on loopback for a single workstation operator. It authenticates sessions, scopes API data, checks request origins and bounds imports and reviews. Secret filtering excludes common paths and patterns. Inspect repositories before import if they contain sensitive data. Credentials embedded in unusual forms may evade pattern matching. Use a trusted local Git checkout or an authorized URL and keep Git, Docker and your operating system updated.

This edition uses a browser-native UI, FastAPI and SQLite with persisted vector embeddings. It serves one local operator. Test suites requiring excluded binary assets, runtime network access or untrusted code need a separately prepared environment. No service subscription is required. Your hardware, model storage and electricity determine local cost.

See [product scope](docs/PRODUCT.md), [architecture](docs/ARCHITECTURE.md), [verification](docs/VERIFICATION.md), the [2-minute walkthrough](docs/DevAgent-demo.mp4), and the [source specification](DevAgent_Especificacion.md).

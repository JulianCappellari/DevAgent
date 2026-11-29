# DevAgent verification

## Completion run — 2026-11-27

| Requirement | Verified result |
| --- | --- |
| RF-01–03 | Local and public HTTPS import, credential-scoped private HTTPS fixture and exact SHA fetch, secret/link exclusion, and Python, JavaScript and TypeScript source ranges. |
| RF-04–05 | An authorized module map and lexical, semantic and hybrid lookup. Ollama produced 1,024-dimensional vectors from the fixture. Edge built the index and retrieved source using a natural-language query. |
| RF-06–08 | Deterministic Python/JS/TS rules, file-by-file review, validated citation ranges, and real Ollama answer chunks persisted before completion. |
| RF-09–12 | Immutable snapshot patches bound to SHA and diff hash. Real Docker Python and Node suites passed on approved corrections, Node returned a genuine failing result for a bad edit, and an unauthorized source was rejected. The report includes the test profile, exit code and timing. |
| Workstation | Twelve unittest scenarios passed, including migration of an existing workspace. Playwright exercised Edge at 390, 768, 1024 and 1440 px with real Docker and local embeddings. Compose built and passed a smoke test for the loopback server, assets, authentication, Git import and module map inside its container. |

The authenticated Git test used a local HTTPS Git server, a temporary CA and a synthetic read token. A user's actual private remote requires their own repository URL and token. Docker's Python fixture verified nonroot execution, loopback-only networking inside the container, absence of the Docker socket and token, and a copied rather than mounted project directory.

The [live results](LIVE_COMPLETION.json) record a 9.188 s time to first token, 17.269 s wall time for the review and model edit, 5.378 s to build the three-fragment semantic index and 130 ms for semantic lookup on this machine. The [Docker outcomes](SANDBOX_COMPLETION.json) contain success, test failure and rejection cases. These are small-fixture measurements.

In the final isolated Edge run, the repository list had a 23.808 ms p95 across 30 HTTP calls. The browser recorded LCP of 272 ms and CLS of 0 at 1440 × 900. A separate concurrent test measured 976.536 ms p95, so this small-fixture result does not establish performance under load. [Browser measurements](visual-review/browser-metrics.json).

Three file-by-file runs matched **18, 18 and 17 of 20** seeded defect locations, compared with **10 of 20** in the earlier local-model run. Precision by location was **85.7%, 85.7% and 85.0%**, respectively. Reviewing the claims found examples where the model cited the right lines but described the wrong behavior. Independent semantic precision remains a separate unverified acceptance gate. All measured review groups stayed within eight steps. [Run 1](EVALUATION_V2.json) · [Run 2](EVALUATION_V2_run2.json) · [Run 3](EVALUATION_V2_run3.json).

### Reproduce the completion run

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_workbench tests.test_completion -v
.\.venv\Scripts\python.exe -m tests.live_integrations --semantic --output docs/LIVE_COMPLETION.json
.\.venv\Scripts\python.exe -m evals.benchmark --deep --output docs/EVALUATION_V2.json
$imagePython = docker --context desktop-linux image inspect python:3.13-slim --format '{{.Id}}'
$imageNode = docker --context desktop-linux image inspect node:24-slim --format '{{.Id}}'
.\.venv\Scripts\python.exe -m tests.live_sandbox --python-image $imagePython --node-image $imageNode
.\.venv\Scripts\python.exe -m tests.browser_workbench --semantic --docker-image $imagePython
docker compose config --quiet
docker compose build
```

The Compose smoke verified loopback inside the image. Access to the Compose server from a Windows host with host networking disabled was outside the test. Native Windows remains the verified route for local repositories and the Docker test profiles.

## Initial delivery evidence

## Reproduce

```powershell
.\.venv\Scripts\ruff.exe check devagent tests evals scripts
.\.venv\Scripts\python.exe -m unittest tests.test_workbench -v
$devagentImage = docker --context desktop-linux image inspect python:3.13-slim --format '{{.Id}}'
.\.venv\Scripts\python.exe -m tests.browser_workbench --captures docs/visual-review --docker-image $devagentImage
.\.venv\Scripts\python.exe -m tests.live_integrations --remote https://github.com/octocat/Hello-World.git --output docs/LIVE_INTEGRATION.json
.\.venv\Scripts\python.exe -m evals.benchmark --output docs/EVALUATION.json
.\.venv\Scripts\python.exe scripts/render_demo.py
```

The browser and live integration use temporary workspaces. Use `requirements-dev.txt` for Playwright, HTTPX and Ruff. The video uses FFmpeg and FFprobe already available on the workstation. The isolated profile uses the local Python 3.13 Slim image and validates only the synthetic fixture. Edge and the live model were exercised on the Windows workstation, which reported an NVIDIA RTX 4070 SUPER with 12,282 MiB VRAM.

## Functional coverage

| Area | Evidence |
| --- | --- |
| Authentication, request boundaries and ownership | API tests cover an unauthenticated caller, hostile origin, wrong Host, oversized body, unknown and foreign objects, logout, and filtering list results by owner. |
| Git snapshots, search and evidence | API tests use real commits, expect committed-only reads, verify symbols and search, reject an out-of-root repository and unauthorized remote, and exclude a synthetic credential and a Git symlink. One authorized HTTPS fixture imported successfully in the live integration. |
| Review and persistence | Tests cover concurrent deduplication, step limits, invalid citations, claim classification, interrupted leases, stale worker fencing, cancellation, and SSE replay. |
| Proposed edits, approval and reporting | Checks cover different hashes and SHAs, simultaneous approval requests, a rejected test request before approval, report contents, the real-model draft, and unchanged source snapshots. |
| Regression test and recovery | Edge exercised the Docker path and the three approved fixture tests. API tests verify a restored backup and deletion of derived records. |
| Dependencies | `pip_audit --no-deps --disable-pip -r requirements.txt` reported no known advisories for the pinned runtime set during the run. This result is bounded to the advisory data queried. |

## Sidebar and responsive review

| Before | After | Why |
| --- | --- | --- |
| Static navigation and a generic status card | The desktop rail lists real repository names and selected SHAs, with a compact session control in the footer. | The rail carries context that matters throughout a review. |
| Rounded active navigation tiles | A thin page marker on desktop and underlined navigation on mobile. | Direction stays visible in a compact band. |
| The onboarding hero occupied the same space after the first import | The summary shrinks once it has real repositories. | Saved work sits higher in the viewport. |
| Generic transitions | Immediate navigation and 110 ms press feedback on pointer-driven rail controls. | Repeated actions stay quick, with reduced-motion support. |

The browser suite validates the focus-return behavior of the import dialog, keyboard activation of the Git index, the 422 import error, viewport widths 390, 768, 1024 and 1440, and the report download. The desktop and mobile captures are in [visual-review](visual-review/). Dedicated screen-reader and physical touch-device testing remain pending.

## Evaluation and performance

The [frozen dataset](../evals/dataset.json) has 20 synthetic defects and five clean controls. This one-run comparison measured file and line overlap. The static baseline found **9/20**. The Qwen3.5 route found **10/20** with **10/11 line-matching citations (90.9%)**. All measured runs stayed within the step budget. The model fell short of the specification's 75% recall target. Line matching does not establish claim correctness. Independent semantic scoring and repeated runs remain pending. See [evaluation results](EVALUATION.json).

The [live integration](LIVE_INTEGRATION.json) independently exercised the documented demo. The model cited the relevant lines, the draft passed the path, range and Python syntax checks, and the service retained the proposal for human inspection. The workstation took about 21.1 seconds in that execution, including the start of a cold model and the draft request. The model build was Q4_K_M, digest prefix `56671c2ab938`, under Apache 2.0. [Ollama model entry](https://ollama.com/library/qwen3.5:9b).

The [browser measurements](visual-review/browser-metrics.json) contain a local Edge lab run at 1440 × 900 and the p95 of 30 HTTP calls against a small test workspace. Values are illustrative for this machine and fixture. INP, time to first token, sustained load, peak RAM and VRAM, and RPO/RTO targets are unverified.

# DevAgent product contract

DevAgent helps a developer understand and review an authorized repository from verifiable evidence. The local operator imports a Git commit, browses indexed files, runs a defensive review and, when desired, approves a proposed change and reports its validation status.

| Spec | Acceptance |
| --- | --- |
| RF-01–03 | Import the synthetic fixture, allowed local paths, or exact HTTPS remotes with optional read-only authentication. Record the commit and omit worktree edits, links, dependencies, oversized files and detected secrets. |
| RF-04–05 | Browse the module map and symbols, search literal text or meaning, and open exact lines on the selected SHA. |
| RF-06–08 | Run AST and Tree-sitter rules or use an individual or file-by-file Ollama review. Stream the provisional answer, bound work, and record hypotheses with verified citation ranges. |
| RF-09–10 | Preview a replacement as a unified diff and approve its content hash and base SHA. Never write to the original repository. |
| RF-11–12 | Run Python or Node tests for explicitly trusted repositories after approval. Export the commit, findings, test profile, result and limitations. |

The application runs on loopback for one authenticated workstation operator. The data directory belongs to that operator and contains indexed source. Default budgets cap file count, file size, indexed bytes, concurrent jobs and model context. The interface shows pending, error, empty and terminal states. Performance targets and real-model evaluations from the source specification require separate measurements.

The native edition uses FastAPI, Git, Ollama, Python AST and Tree-sitter. SQLite stores both relational data and commit-scoped vector embeddings. Browser-native HTML, CSS and JavaScript serve a local operator without a database daemon or frontend build. PostgreSQL/pgvector and a frontend framework remain alternate architecture choices if operator count, corpus or deployment needs grow. Docker Compose packages a separate local workstation.

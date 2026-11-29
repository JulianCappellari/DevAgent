"""Exercise configured Ollama plus an optional authorized HTTPS repository."""

import argparse
import json
import tempfile
import threading
import time
from pathlib import Path
from statistics import quantiles

from devagent.config import Settings
from devagent.git_source import index_source
from devagent.ollama import Ollama
from devagent.semantic import build_index, semantic_search
from devagent.store import Store, append_event, prepare_files, uid
from devagent.worker import ReviewWorker


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default="qwen3.5:9b")
    parser.add_argument("--remote")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--semantic", action="store_true")
    args = parser.parse_args()

    with tempfile.TemporaryDirectory(prefix="devagent-live-") as folder:
        settings = Settings(
            Path(folder),
            remotes=(args.remote,) if args.remote else (),
            model=args.model,
        )
        provider = Ollama(settings)
        health = provider.health()
        if health["state"] != "ready":
            raise SystemExit(f"Ollama model state: {health['state']}")
        store = Store(settings.data)
        sha, files = index_source(settings, "demo", "", None)
        with store.connect(write=True) as db:
            snap = store.publish(
                db, "demo", "", "attendance-lab", sha, prepare_files(files)
            )
            run_id = uid()
            goal = (
                "Identificá el defecto de estado compartido en la función record de attendance.py. "
                "Citá las líneas exactas donde se define registry y proponé una corrección."
            )
            db.execute(
                "INSERT INTO runs(id,snapshot_id,mode,goal,steps,want_fix,status) VALUES (?,?, 'chat',?,8,1,'queued')",
                (run_id, snap["id"], goal),
            )
            append_event(db, run_id, "queue", "Caso sintético de integración local.")
        semantic = None
        if args.semantic:
            before = time.perf_counter()
            index = build_index(store, provider, snap["id"])
            index_ms = round((time.perf_counter() - before) * 1000)
            before = time.perf_counter()
            with store.embedding_slot():
                evidence = semantic_search(
                    store,
                    provider,
                    snap["id"],
                    "How do we prevent duplicate attendance?",
                    3,
                )
            assert any(item["path"] == "attendance.py" for item in evidence), evidence
            semantic = {
                "index": index,
                "indexed_ms": index_ms,
                "search_ms": round((time.perf_counter() - before) * 1000),
                "hits": [item["path"] for item in evidence],
            }
        worker = ReviewWorker(store, provider)
        before = time.perf_counter()
        thread = threading.Thread(target=worker.tick, daemon=True)
        thread.start()
        visible_before_completion = False
        while thread.is_alive():
            with store.connect() as db:
                if db.execute(
                    """SELECT 1 FROM events e JOIN runs r ON r.id=e.run_id
                                  WHERE r.id=? AND r.status='running' AND e.tool='model_delta'""",
                    (run_id,),
                ).fetchone():
                    visible_before_completion = True
            thread.join(0.1)
        model_ms = round((time.perf_counter() - before) * 1000)
        with store.connect() as db:
            run = store.run(db, run_id)
            findings = [
                dict(row)
                for row in db.execute(
                    "SELECT path,start_line,end_line,claim,classification FROM findings WHERE run_id=?",
                    (run_id,),
                )
            ]
        samples = []
        for _ in range(40):
            before = time.perf_counter()
            with store.connect() as db:
                store.repositories(db)
            samples.append((time.perf_counter() - before) * 1000)
        output = {
            "model": args.model,
            "prompt": run["prompt_version"],
            "snapshot_sha": sha,
            "status": run["status"],
            "error": run["error"],
            "findings": findings,
            "has_edit": bool(run["suggestion"]),
            "streamed_before_completion": visible_before_completion,
            "semantic": semantic,
            "model_wall_ms": model_ms,
            "model_metrics": json.loads(run["metrics"]) if run["metrics"] else None,
            "sqlite_repository_list_p95_ms": round(quantiles(samples, n=20)[-1], 3),
            "sqlite_samples": len(samples),
        }
        if args.remote:
            remote_sha, remote_files = index_source(settings, "git", args.remote, None)
            output["remote"] = {"sha": remote_sha, "files": len(remote_files)}
        data = json.dumps(output, indent=2, ensure_ascii=False)
        if args.output:
            args.output.write_text(data + "\n", encoding="utf-8")
        print(data)
        if run["status"] != "completed" or not any(
            f["path"] == "attendance.py" and f["start_line"] <= 4 <= f["end_line"]
            for f in findings
        ):
            raise SystemExit(1)
        if not visible_before_completion:
            raise SystemExit("No answer delta was published before completion")


if __name__ == "__main__":
    main()

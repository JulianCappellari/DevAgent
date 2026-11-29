"""Run one recorded pass over a frozen synthetic defensiveness and correctness corpus."""

import argparse
import hashlib
import json
import os
import tempfile
import time
from pathlib import Path

from devagent.config import Settings
from devagent.git_source import git, index_source
from devagent.ollama import Ollama
from devagent.store import Store, prepare_files, uid
from devagent.worker import ReviewWorker

DATASET = Path(__file__).with_name("dataset.json")


def create_group(root, number, cases):
    folder = root / f"group-{number}"
    folder.mkdir()
    git(folder, "init", "--initial-branch=main", "--quiet", "--template=")
    for case in cases:
        (folder / case["path"]).write_bytes(case["source"].encode())
    git(folder, "-c", "core.autocrlf=false", "add", "--", "*.py")
    git(
        folder,
        "-c",
        "core.hooksPath=" + os.devnull,
        "-c",
        "user.name=DevAgent Fixture",
        "-c",
        "user.email=fixture@example.invalid",
        "commit",
        "-qm",
        f"Synthetic evaluation group {number}",
    )
    return folder


def score(cases, findings):
    expected = {
        case["path"]: case["expected_line"]
        for case in cases
        if case["expected_line"] is not None
    }
    hit = set()
    for finding in findings:
        path = finding["path"]
        if (
            path in expected
            and finding["start_line"] <= expected[path] <= finding["end_line"]
        ):
            hit.add(path)
    return len(hit), len(findings), len(expected)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default="qwen3.5:9b")
    parser.add_argument("--mode", choices=["static", "both"], default="both")
    parser.add_argument("--output", type=Path)
    parser.add_argument(
        "--deep", action="store_true", help="Use the file-by-file review mode"
    )
    args = parser.parse_args()
    dataset = DATASET.read_bytes()
    groups = json.loads(dataset)["groups"]
    modes = ["static", "chat"] if args.mode == "both" else ["static"]
    with tempfile.TemporaryDirectory(prefix="devagent-eval-") as folder:
        root = Path(folder).resolve()
        settings = Settings(root / "db", repo_root=root, model=args.model)
        provider = Ollama(settings)
        digest = None
        if "chat" in modes:
            tags = provider.request("/api/tags")["models"]
            digest = next(
                entry["digest"] for entry in tags if entry["name"] == args.model
            )
        store = Store(settings.data)
        worker = ReviewWorker(store, provider)
        records = []
        for number, cases in enumerate(groups, 1):
            repo = create_group(root, number, cases)
            sha, files = index_source(settings, "local", str(repo), None)
            with store.connect(write=True) as db:
                snapshot = store.publish(
                    db,
                    "local",
                    str(number),
                    f"group-{number}",
                    sha,
                    prepare_files(files),
                )
            for mode in modes:
                goal = (
                    "Revisá estos cinco módulos de Python. Identificá defectos de comportamiento reales, "
                    "ignorá detalles de estilo y citá una vez por problema. "
                    + ", ".join(case["path"] for case in cases)
                )
                run_id = uid()
                with store.connect(write=True) as db:
                    db.execute(
                        "INSERT INTO runs(id,snapshot_id,mode,goal,steps,deep_review,status) VALUES (?,?,?,?,8,?,'queued')",
                        (
                            run_id,
                            snapshot["id"],
                            mode,
                            goal,
                            args.deep and mode == "chat",
                        ),
                    )
                before = time.perf_counter()
                worker.tick()
                elapsed = round((time.perf_counter() - before) * 1000)
                with store.connect() as db:
                    run = store.run(db, run_id)
                    findings = [
                        dict(finding)
                        for finding in db.execute(
                            "SELECT path,start_line,end_line,claim FROM findings WHERE run_id=? ORDER BY rowid",
                            (run_id,),
                        )
                    ]
                    steps = db.execute(
                        "SELECT count(*) FROM events WHERE run_id=? AND tool IN "
                        "('run_static_checks','search_code','read_file','ollama')",
                        (run_id,),
                    ).fetchone()[0]
                hits, found, expected = score(cases, findings)
                records.append(
                    {
                        "group": number,
                        "mode": mode,
                        "status": run["status"],
                        "error": run["error"],
                        "duration_ms": elapsed,
                        "steps": steps,
                        "expected": expected,
                        "matched": hits,
                        "findings": found,
                        "citations": findings,
                    }
                )
        summary = {}
        for mode in modes:
            rows = [row for row in records if row["mode"] == mode]
            found = sum(row["findings"] for row in rows)
            hits = sum(row["matched"] for row in rows)
            summary[mode] = {
                "expected_defects": sum(row["expected"] for row in rows),
                "findings": found,
                "line_matches": hits,
                "line_precision": round(hits / max(found, 1), 3),
                "recall": round(hits / sum(row["expected"] for row in rows), 3),
                "within_step_budget": all(row["steps"] <= 8 for row in rows),
            }
        output = {
            "dataset_sha256": hashlib.sha256(dataset).hexdigest(),
            "model": args.model if digest else None,
            "model_digest": digest,
            "repetitions": 1,
            "matching": "unique defect file and reference-line overlap",
            "deep_review": args.deep,
            "summary": summary,
            "runs": records,
        }
        if args.output:
            args.output.write_text(
                json.dumps(output, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
        print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()

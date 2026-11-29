"""Copy a consistent SQLite workspace backup or recover into a fresh data directory."""

import argparse
import os
import sqlite3
from contextlib import closing
from pathlib import Path

from .config import Settings


def copy_workspace(source: Path, destination: Path) -> None:
    if not source.is_file():
        raise ValueError("The source workspace database does not exist.")
    if source.resolve() == destination.resolve():
        raise ValueError("Use a destination different from the source.")
    with closing(
        sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)
    ) as original:
        if original.execute("PRAGMA user_version").fetchone()[0] not in (
            1,
            2,
            3,
            4,
            5,
            6,
        ):
            raise ValueError("The source is not a supported DevAgent workspace.")
        destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        descriptor = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.close(descriptor)
        try:
            with closing(sqlite3.connect(destination)) as copied:
                original.backup(copied)
                if copied.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise ValueError(
                        "The copied workspace failed integrity validation."
                    )
                if copied.execute("PRAGMA foreign_key_check").fetchone() is not None:
                    raise ValueError(
                        "The copied workspace contains invalid references."
                    )
        except BaseException:
            destination.unlink()
            raise


def main():
    parser = argparse.ArgumentParser(description="DevAgent workspace backup")
    actions = parser.add_subparsers(dest="action", required=True)
    backup = actions.add_parser("create")
    backup.add_argument("file", type=Path)
    restore = actions.add_parser("restore")
    restore.add_argument("file", type=Path)
    restore.add_argument("new_data_dir", type=Path)
    args = parser.parse_args()
    if args.action == "create":
        copy_workspace(Settings.from_env().data / "workspace.sqlite3", args.file)
    else:
        if args.new_data_dir.exists() and any(args.new_data_dir.iterdir()):
            parser.error("Restore into an empty directory.")
        copy_workspace(args.file, args.new_data_dir / "workspace.sqlite3")
    print("Verified workspace copy created.")


if __name__ == "__main__":
    main()

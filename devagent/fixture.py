"""A deterministic synthetic Git repository for the guided workflow."""

from pathlib import Path

FILES = {
    "README.md": "# Attendance Lab\n\nSynthetic attendance service. The scheduler calls attendance.record().\n"
    "Run the regression tests from the repository root with python -m unittest discover -s tests.\n",
    "attendance.py": '''"""Record workshop participants."""


def record(participant, registry=[]):
    """Record a participant once per registry."""
    if participant not in registry:
        registry.append(participant)
    return registry


def normalize(participant):
    """Normalize workshop badge identifiers."""
    return participant.strip().casefold()
''',
    "tests/test_attendance.py": """import unittest

from attendance import normalize, record


class AttendanceTests(unittest.TestCase):
    def test_new_registry_does_not_share_attendance(self):
        self.assertEqual(record("alice"), ["alice"])
        self.assertEqual(record("bob"), ["bob"])

    def test_explicit_registry_rejects_duplicate(self):
        existing = ["alice"]
        self.assertEqual(record("alice", existing), ["alice"])

    def test_normalize(self):
        self.assertEqual(normalize(" B-102 "), "b-102")
""",
}


def create_fixture(folder: Path) -> Path:
    from .git_source import git

    folder.mkdir()
    git(folder, "init", "--quiet", "--initial-branch=main", "--template=")
    for name, text in FILES.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
    git(folder, "-c", "core.autocrlf=false", "add", "--", *FILES)
    tree = git(folder, "write-tree").decode("ascii").strip()
    commit = (
        f"tree {tree}\n"
        "author DevAgent Fixture <fixture@example.invalid> 1704067200 +0000\n"
        "committer DevAgent Fixture <fixture@example.invalid> 1704067200 +0000\n\n"
        "Synthetic attendance fixture\n"
    )
    revision = (
        git(
            folder,
            "hash-object",
            "-t",
            "commit",
            "-w",
            "--stdin",
            payload=commit.encode(),
        )
        .decode("ascii")
        .strip()
    )
    git(folder, "update-ref", "refs/heads/main", revision)
    return folder

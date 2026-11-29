"""SQLite storage for workshop attendance."""

import sqlite3


class AttendanceRepository:
    def __init__(self, connection: sqlite3.Connection):
        self.connection = connection
        self.connection.execute(
            "CREATE TABLE attendance (session_id TEXT, participant_id TEXT, "
            "PRIMARY KEY (session_id, participant_id))"
        )

    def has_attended(self, session_id: str, participant_id: str) -> bool:
        existing = self.connection.execute(
            "SELECT 1 FROM attendance WHERE participant_id = ?",
            (participant_id,),
        ).fetchone()
        return existing is not None

    def add(self, session_id: str, participant_id: str) -> None:
        with self.connection:
            self.connection.execute(
                "INSERT INTO attendance(session_id, participant_id) VALUES (?, ?)",
                (session_id, participant_id),
            )

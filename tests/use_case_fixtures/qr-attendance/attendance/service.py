"""Kiosk-facing check-in operation."""

from .repository import AttendanceRepository


class CheckInService:
    def __init__(self, repository: AttendanceRepository, open_sessions: set[str]):
        self.repository = repository
        self.open_sessions = open_sessions

    def scan(self, session_id: str, participant_id: str) -> str:
        if session_id not in self.open_sessions:
            return "closed"
        if self.repository.has_attended(session_id, participant_id):
            return "duplicate"
        self.repository.add(session_id, participant_id)
        return "accepted"

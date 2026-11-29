# Workshop attendance

The workshop offers morning and afternoon sessions on the same date. Each person may check in once for each open session. Repeat scans for the same person and session are idempotent. A closed session accepts no new check-ins.

The kiosk invokes `CheckInService.scan` with a session code and an opaque participant identifier. Attendance is persisted through the SQLite repository. Run the regression suite with `python -m unittest discover -s tests`.

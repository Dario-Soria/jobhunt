"""Estados de oportunidad y transiciones con historial."""
from __future__ import annotations

import sqlite3

from jobhunt.db import now_iso

STATES = (
    "new",
    "discarded",
    "qualified",
    "prepared",
    "manual",
    "sent",
    "followup_sent",
    "replied",
    "closed",
)

# Estados desde los que una oportunidad sigue "abierta" para el pipeline.
OPEN_STATES = ("new", "qualified", "prepared", "manual", "sent", "followup_sent")


class InvalidState(ValueError):
    pass


def transition(conn: sqlite3.Connection, job_id: int, to_state: str, reason: str = "") -> None:
    if to_state not in STATES:
        raise InvalidState(to_state)
    row = conn.execute("SELECT state FROM jobs WHERE id = ?", (job_id,)).fetchone()
    if row is None:
        raise KeyError(job_id)
    from_state = row["state"]
    if from_state == to_state and not reason:
        return
    at = now_iso()
    conn.execute("UPDATE jobs SET state = ?, state_reason = ? WHERE id = ?", (to_state, reason, job_id))
    conn.execute(
        "INSERT INTO job_events(job_id, from_state, to_state, reason, at) VALUES (?, ?, ?, ?, ?)",
        (job_id, from_state, to_state, reason, at),
    )
    conn.commit()


def history(conn: sqlite3.Connection, job_id: int) -> list[dict]:
    return [
        dict(r)
        for r in conn.execute(
            "SELECT from_state, to_state, reason, at FROM job_events WHERE job_id = ? ORDER BY id", (job_id,)
        )
    ]

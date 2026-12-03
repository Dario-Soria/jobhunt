"""Envío de emails desde la cuenta del candidato (spec outreach-delivery)."""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Optional

from jobhunt.db import dumps, now_iso


def split_email(material: str) -> tuple[str, str]:
    if material.startswith("Subject:"):
        head, _, body = material.partition("\n\n")
        return head.removeprefix("Subject:").strip(), body.strip()
    return "", material.strip()


def record_delivery(conn: sqlite3.Connection, job: dict, channel: str, status: str, *, recipient: str = "",
                    payload: Optional[dict] = None, thread_id: str = "", screenshot: str = "", reason: str = "") -> int:
    cur = conn.execute(
        """INSERT INTO deliveries(job_id, company_norm, channel, status, recipient, payload, thread_id, screenshot, reason, at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (job["id"], job["company_norm"], channel, status, recipient or None, dumps(payload or {}),
         thread_id or None, screenshot or None, reason or None, now_iso()),
    )
    conn.commit()
    return cur.lastrowid


def send_email(conn: sqlite3.Connection, job: dict, mailer, *, to: str, material: str, shadow: bool,
               attachments: Optional[list[Path]] = None, channel: str = "email", thread_id: str = "",
               in_reply_to: str = "") -> dict:
    subject, body = split_email(material)
    if channel == "followup" and not subject:
        subject = "Re: " + (job.get("_original_subject") or job["title"])
    payload = {"to": to, "subject": subject, "body": body, "attachments": [str(a) for a in attachments or []]}
    if shadow:
        record_delivery(conn, job, channel, "shadow", recipient=to, payload=payload, thread_id=thread_id)
        return {"status": "shadow"}
    if mailer is None:
        raise RuntimeError("Gmail no configurado")
    res = mailer.send(to, subject, body, thread_id=thread_id or None, in_reply_to=in_reply_to or None, attachments=attachments)
    payload["message_id"] = res.get("message_id")
    record_delivery(conn, job, channel, "sent", recipient=to, payload=payload, thread_id=res.get("thread_id") or "")
    return {"status": "sent", **res}

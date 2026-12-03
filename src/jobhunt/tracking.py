"""Detección de respuestas y seguimiento único (spec pipeline-tracking)."""
from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta, timezone
from email.utils import parseaddr
from typing import Optional

from jobhunt.config import Config
from jobhunt.db import loads
from jobhunt.deliver import gate
from jobhunt.deliver.email_send import send_email
from jobhunt.llm import LLM
from jobhunt.prepare import writer
from jobhunt.prepare.judge import generate_with_judge, judge
from jobhunt.prepare.pipeline import save_material
from jobhunt.profile import Profile
from jobhunt.state import transition


def business_days_between(start: date, end: date) -> int:
    days, d = 0, start
    while d < end:
        d += timedelta(days=1)
        if d.weekday() < 5:
            days += 1
    return days


def check_replies(conn: sqlite3.Connection, mailer, sender: str) -> int:
    if mailer is None:
        return 0
    me = parseaddr(sender)[1].lower()
    replied = 0
    rows = conn.execute(
        """SELECT DISTINCT d.job_id, d.thread_id FROM deliveries d JOIN jobs j ON j.id = d.job_id
           WHERE d.channel IN ('email', 'followup') AND d.status = 'sent' AND d.thread_id IS NOT NULL
             AND j.state IN ('sent', 'followup_sent', 'manual', 'prepared')"""
    ).fetchall()
    for r in rows:
        try:
            senders = mailer.thread_senders(r["thread_id"])
        except Exception:
            continue
        others = [s for s in senders if parseaddr(s)[1].lower() not in ("", me)]
        if others:
            transition(conn, r["job_id"], "replied", f"respuesta de {parseaddr(others[0])[1]}")
            replied += 1
    return replied


def due_followups(conn: sqlite3.Connection, cfg: Config, today: Optional[date] = None) -> list[dict]:
    today = today or datetime.now().date()
    wait = int(cfg.get("limits.followup_business_days", 6))
    max_f = int(cfg.get("limits.max_followups", 1))
    out = []
    rows = conn.execute(
        """SELECT d.*, j.state, j.title, j.company, j.company_norm, j.description, j.url, j.location
           FROM deliveries d JOIN jobs j ON j.id = d.job_id
           WHERE d.channel = 'email' AND d.status IN ('sent', 'shadow') AND j.state IN ('sent', 'prepared', 'manual')"""
    ).fetchall()
    for r in rows:
        r = dict(r)
        n = conn.execute(
            "SELECT COUNT(*) AS n FROM deliveries WHERE job_id = ? AND channel = 'followup' AND status IN ('sent', 'shadow')",
            (r["job_id"],),
        ).fetchone()["n"]
        if n >= max_f:
            continue
        # En modo sombra sólo se simula el seguimiento de envíos simulados, y viceversa.
        sent_day = datetime.fromisoformat(r["at"]).astimezone().date()
        if business_days_between(sent_day, today) >= wait:
            out.append(r)
    return out


def send_followups(conn: sqlite3.Connection, cfg: Config, profile: Profile, llm: Optional[LLM], mailer) -> dict:
    stats = {"sent": 0, "shadow": 0, "blocked": 0, "skipped_no_llm": 0}
    for d in due_followups(conn, cfg):
        job = dict(conn.execute("SELECT j.*, s.score FROM jobs j LEFT JOIN scores s ON s.job_id = j.id WHERE j.id = ?", (d["job_id"],)).fetchone())
        if job["state"] in ("closed", "replied"):
            continue
        payload = loads(d["payload"], {})
        if llm is None or not llm.available():
            stats["skipped_no_llm"] += 1
            continue
        original = f"Subject: {payload.get('subject', '')}\n\n{payload.get('body', '')}"
        text, v, attempts = generate_with_judge(
            lambda fb: writer.write_followup(llm, profile, job, original, fb)["message"],
            lambda t: judge(llm, profile, job, "followup", t, d.get("recipient") or ""),
            "followup",
        )
        save_material(conn, job["id"], "followup", text, v, attempts, target=d.get("recipient") or "")
        g = gate.check(conn, cfg, job, "followup", score=job.get("score"), judge_ok=v.approved, recipient_status="published")
        # El seguimiento va al mismo destinatario ya validado en el primer envío.
        if not g.allowed:
            stats["blocked"] += 1
            continue
        shadow = g.shadow or d["status"] == "shadow"
        job["_original_subject"] = payload.get("subject") or job["title"]
        res = send_email(conn, job, mailer, to=d["recipient"], material=text, shadow=shadow, channel="followup",
                         thread_id=d.get("thread_id") or "", in_reply_to=payload.get("message_id") or "")
        stats[res["status"]] += 1
        if res["status"] == "sent":
            transition(conn, job["id"], "followup_sent", "seguimiento enviado")
    return stats

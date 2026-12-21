"""Digest diario (design D12, spec pipeline-tracking)."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from jinja2 import Environment, FileSystemLoader, select_autoescape

from jobhunt.config import Config
from jobhunt.db import loads, now_iso
from jobhunt.llm import spent_today
from jobhunt.qualify.segments import priority_key

TEMPLATES = Path(__file__).parent / "templates"


def _since(conn: sqlite3.Connection) -> str:
    row = conn.execute("SELECT value FROM meta WHERE key = 'last_digest_at'").fetchone()
    if row and row["value"]:
        return row["value"]
    return (datetime.now(timezone.utc) - timedelta(days=1)).replace(microsecond=0).isoformat()


def collect(conn: sqlite3.Connection, cfg: Config, run_stats: Optional[dict] = None, notes: Optional[list[str]] = None) -> dict:
    since = _since(conn)
    q = lambda sql, p=(): [dict(r) for r in conn.execute(sql, p)]  # noqa: E731

    replies = q(
        """SELECT j.company, j.title, j.url, e.at FROM job_events e JOIN jobs j ON j.id = e.job_id
           WHERE e.to_state = 'replied' AND e.at >= ? ORDER BY e.at DESC""",
        (since,),
    )
    deliveries = q(
        """SELECT d.*, j.company, j.title, j.url FROM deliveries d JOIN jobs j ON j.id = d.job_id
           WHERE d.at >= ? AND d.status IN ('sent', 'shadow', 'uncertain') ORDER BY d.at""",
        (since,),
    )
    for d in deliveries:
        p = loads(d.get("payload"), {}) or {}
        preview = p.get("body") or ""
        if not preview and p.get("fields"):
            preview = "\n".join(f"{k}: {v}" for k, v in list(p["fields"].items())[:25])
        d["preview"] = (f"Asunto: {p['subject']}\n\n" if p.get("subject") else "") + preview[:3000]

    # Solo lo que entró a la cola desde el mail anterior: lo de pasadas viejas que quedó sin hacer no se repite
    # (sigue en la página de pendientes y en `jobhunt queue`).
    manual = q(
        """SELECT m.*, j.company, j.title, j.segment, COALESCE(s.score, '') AS score FROM manual_queue m
           JOIN jobs j ON j.id = m.job_id LEFT JOIN scores s ON s.job_id = j.id
           WHERE m.resolved = 0 AND j.state != 'closed' AND m.created_at >= ?""",
        (since,),
    )
    manual.sort(key=lambda m: priority_key(m["segment"], m["score"] if isinstance(m["score"], int) else 0))

    linkedin = q(
        """SELECT m.kind, m.content, m.target, j.company, j.title, c.profile_url FROM materials m
           JOIN jobs j ON j.id = m.job_id
           LEFT JOIN contacts c ON c.job_id = m.job_id AND c.kind = 'referral' AND (c.name = m.target)
           WHERE m.kind IN ('linkedin_referral', 'linkedin_note') AND m.created_at >= ? AND m.judge_ok = 1
           AND j.state NOT IN ('closed', 'discarded')""",
        (since,),
    )
    qualified = q(
        """SELECT j.*, s.score, s.justification FROM jobs j JOIN scores s ON s.job_id = j.id
           JOIN job_events e ON e.job_id = j.id AND e.to_state = 'qualified' AND e.at >= ?""",
        (since,),
    )
    for x in qualified:
        x["flags"] = loads(x["flags"], [])
        x["sources"] = loads(x["sources"], [])
    qualified.sort(key=lambda x: priority_key(x["segment"], x["score"]))
    # Pasaron las reglas pero esperan puntaje (p.ej. sin credenciales de Claude o tope de gasto alcanzado).
    pending = q("SELECT * FROM jobs WHERE state = 'new' AND state_reason = 'pendiente de LLM' ORDER BY id DESC LIMIT 60")
    for x in pending:
        x["flags"] = loads(x["flags"], [])
        x["sources"] = loads(x["sources"], [])
    proposed = q("SELECT * FROM companies WHERE status = 'proposed' ORDER BY created_at DESC")
    from jobhunt.discovery import recent_auto_companies

    auto_companies = recent_auto_companies(conn, since)
    last_run = conn.execute("SELECT id FROM runs ORDER BY id DESC LIMIT 1").fetchone()
    sources = q("SELECT source, fetched, error FROM source_runs WHERE run_id = ?", (last_run["id"],)) if last_run else []

    rs = run_stats or {}
    disc, qual = rs.get("discovery", {}), rs.get("qualify", {})
    metrics = {
        "seen": disc.get("seen", 0), "new": disc.get("new", 0), "closed": disc.get("closed", 0),
        "rules_discarded": qual.get("rules_discarded", 0), "below_threshold": qual.get("below_threshold", 0),
        "pending_llm": qual.get("pending_llm", 0), "scored": qual.get("scored", 0), "qualified": qual.get("qualified", 0),
        "llm_cost_today": spent_today(conn), "llm_budget": float(cfg.get("llm.daily_budget_usd", 3.0)),
    }
    shadow_channels = [c for c in ("email", "ats") if cfg.shadow(c)]
    data = dict(
        since=since, until=now_iso(), replies=replies, deliveries=deliveries, manual=manual, linkedin=linkedin,
        qualified=qualified, pending=pending, proposed=proposed, auto_companies=auto_companies, sources=sources, metrics=metrics, notes=notes or [],
        shadow_any=bool(shadow_channels), shadow_channels=shadow_channels, stop_active=cfg.path("stop_file").exists(),
    )
    n_attention = len(replies) + len(manual)
    pend = f" · {len(pending)} sin puntuar" if pending else ""
    data["subject"] = f"[jobhunt] {datetime.now().strftime('%d/%m')} · {len(qualified)} nuevas{pend} · {len(deliveries)} {'simuladas' if shadow_channels else 'enviadas'} · {n_attention} para vos"
    return data


def render(data: dict) -> str:
    env = Environment(loader=FileSystemLoader(str(TEMPLATES)), autoescape=select_autoescape(["html", "j2"]))
    return env.get_template("digest.html.j2").render(**data)


def to_text(data: dict) -> str:
    lines = [data["subject"], ""]
    for r in data["replies"]:
        lines.append(f"RESPUESTA: {r['company']} — {r['title']} {r['url']}")
    lines.append(f"Para hacer a mano (de esta pasada): {len(data['manual'])}")
    for m in data["manual"]:
        lines.append(f"  #{m['id']} {m['company']} — {m['title']} [{m['reason']}] {m['link']}")
    lines.append(f"Calificadas nuevas: {len(data['qualified'])}")
    for x in data["qualified"]:
        lines.append(f"  [{x['score']}] seg{x['segment']} {x['company']} — {x['title']} {x['url']}")
    if data.get("pending"):
        lines.append(f"Sin puntuar (pasaron los filtros): {len(data['pending'])}")
        for x in data["pending"]:
            lines.append(f"  {x['company']} — {x['title']} {x['url']}")
    return "\n".join(lines)


def write_and_send(conn: sqlite3.Connection, cfg: Config, mailer=None, run_stats: Optional[dict] = None,
                   notes: Optional[list[str]] = None, send: bool = True) -> dict:
    data = collect(conn, cfg, run_stats, notes)
    html = render(data)
    out_dir = cfg.data_dir / "digests"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{datetime.now().strftime('%Y-%m-%d_%H%M')}.html"
    path.write_text(html, encoding="utf-8")
    sent = False
    to = cfg.get("gmail.digest_to") or cfg.get("gmail.sender")
    if send and mailer is not None and to:
        mailer.send(to, data["subject"], to_text(data), html=html)
        sent = True
    # Se avanza la ventana sólo si el digest llegó a algún lado (mail, o archivo cuando no hay Gmail).
    if sent or (send and mailer is None):
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('last_digest_at', ?)", (data["until"],))
        conn.commit()
    return {"path": str(path), "sent": sent, "subject": data["subject"]}

"""Resumen diario por mail y avisos de falla (spec pipeline-tracking: "Resumen nocturno" y "Aviso de fallas").

El candidato se tiene que enterar todos los días de lo que el agente hizo y de lo que no pudo hacer, incluso
cuando una corrida falla. El mail sale por SMTP de Gmail con una contraseña de aplicación guardada en el
Administrador de credenciales de Windows (`jobhunt mail-setup`); si además está autorizada la API de Gmail,
se usa esa como respaldo.
"""
from __future__ import annotations

import logging
import smtplib
import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Optional

from jinja2 import Environment, FileSystemLoader, select_autoescape

from jobhunt.config import Config
from jobhunt.db import loads
from jobhunt.gmail import build_message

log = logging.getLogger("jobhunt")
TEMPLATES = Path(__file__).parent / "templates"
SMTP_KEYRING_SERVICE = "jobhunt-smtp"
DEFAULT_RUN_TIMES = ["09:00"]
MAX_WINDOW_DAYS = 7


# ------------------------------------------------------------------ envío

class SmtpMailer:
    """Gmail por SMTP con contraseña de aplicación (solo para mails al propio candidato)."""

    host, port = "smtp.gmail.com", 465

    def __init__(self, sender: str, password: Optional[str] = None):
        if not sender:
            raise ValueError("falta gmail.sender en config.yaml")
        if password is None:
            import keyring

            password = keyring.get_password(SMTP_KEYRING_SERVICE, sender)
        if not password:
            raise ValueError("falta la contraseña de aplicación: corré `jobhunt mail-setup`")
        self.sender, self._password = sender, password

    def send(self, to: str, subject: str, body: str, *, html: Optional[str] = None, **_) -> dict:
        msg = build_message(self.sender, to, subject, body, html=html)
        with smtplib.SMTP_SSL(self.host, self.port, timeout=60) as s:
            s.login(self.sender, self._password)
            s.send_message(msg)
        return {"id": msg.get("Message-ID", "")}


def report_to(cfg: Config) -> str:
    return cfg.get("report.to") or cfg.get("gmail.digest_to") or cfg.get("gmail.sender") or ""


def report_mailer(cfg: Config):
    """SMTP con contraseña de aplicación; si no está, la API de Gmail; si tampoco, None."""
    sender = cfg.get("gmail.sender", "")
    try:
        return SmtpMailer(sender)
    except Exception as e:
        log.info("SMTP no disponible para el resumen: %s", e)
    try:
        from jobhunt.gmail import get_mailer

        return get_mailer(cfg)
    except Exception:
        return None


# ------------------------------------------------------------------ armado

def _local(iso: str) -> datetime:
    return datetime.fromisoformat(iso).astimezone()


def _meta(conn: sqlite3.Connection, key: str) -> str:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row and row["value"] else ""


def _set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)", (key, value))
    conn.commit()


def report_window(conn: sqlite3.Connection, now: datetime) -> datetime:
    """Desde el último resumen enviado (cubre días con la PC apagada), como mucho 7 días; si nunca hubo, desde las 00:00."""
    last = _meta(conn, "last_report_at")
    start = datetime.combine(now.date(), time.min).astimezone()
    if last:
        start = min(start, _local(last))
    return max(start, now - timedelta(days=MAX_WINDOW_DAYS))


@dataclass
class RunInfo:
    started: datetime
    status: str                  # ok | errores | falló | en curso
    detail: list[str] = field(default_factory=list)
    stats: dict = field(default_factory=dict)


def _runs(conn: sqlite3.Connection, since: datetime, now: datetime) -> list[RunInfo]:
    out = []
    for r in conn.execute("SELECT * FROM runs WHERE started_at >= ? ORDER BY started_at",
                          (since.astimezone(timezone.utc).isoformat(timespec="seconds"),)):
        st = loads(r["stats"], {}) or {}
        errs = [f"{e.get('stage', '?')}: {e.get('error', '')}" for e in st.get("errors", [])]
        started = _local(r["started_at"])
        if st.get("failed"):
            status = "falló"
        elif not r["finished_at"]:
            # Corridas viejas que se cortaron no dejaban detalle; una de hace menos de 2 h puede seguir andando.
            status = "en curso" if now - started < timedelta(hours=2) else "falló"
            if status == "falló" and not errs:
                errs = ["se cortó sin terminar (ver data/logs)"]
        else:
            status = "errores" if errs else "ok"
        out.append(RunInfo(started, status, errs, st))
    return out


def _slots(cfg: Config, since: datetime, now: datetime) -> list[datetime]:
    times = cfg.get("report.expected_runs") or DEFAULT_RUN_TIMES
    out, d = [], since.date()
    while d <= now.date():
        for t in times:
            hh, mm = (int(x) for x in str(t).split(":"))
            slot = datetime.combine(d, time(hh, mm)).astimezone()
            if since <= slot <= now:
                out.append(slot)
        d += timedelta(days=1)
    return out


def _match_slots(slots: list[datetime], runs: list[RunInfo]) -> list[dict]:
    """Cada horario programado con la corrida que le tocó (o "no corrió"). Las corridas manuales van aparte."""
    rows, used = [], set()
    for i, slot in enumerate(slots):
        end = slots[i + 1] if i + 1 < len(slots) else slot + timedelta(hours=4)
        run = next((k for k, r in enumerate(runs) if k not in used and slot <= r.started < end), None)
        if run is None:
            rows.append({"when": slot, "status": "no corrió", "detail": ["la PC estaba apagada o la tarea no arrancó"]})
        else:
            used.add(run)
            r = runs[run]
            rows.append({"when": slot, "status": r.status, "detail": r.detail, "started": r.started})
    extra = [{"when": r.started, "status": r.status, "detail": r.detail, "manual": True}
             for k, r in enumerate(runs) if k not in used]
    return sorted(rows + extra, key=lambda x: x["when"])


def collect(conn: sqlite3.Connection, cfg: Config, now: Optional[datetime] = None) -> dict:
    now = (now or datetime.now()).astimezone()
    since = report_window(conn, now)
    since_utc = since.astimezone(timezone.utc).isoformat(timespec="seconds")
    q = lambda sql, p=(): [dict(r) for r in conn.execute(sql, p)]  # noqa: E731

    runs = _runs(conn, since, now)
    run_rows = _match_slots(_slots(cfg, since, now), runs)
    totals = {"seen": 0, "new": 0, "rules_discarded": 0, "scored": 0, "below_threshold": 0, "prepared": 0}
    for r in runs:
        st = r.stats
        totals["seen"] = max(totals["seen"], (st.get("discovery") or {}).get("seen", 0))
        totals["new"] += (st.get("discovery") or {}).get("new", 0)
        for k in ("rules_discarded", "scored", "below_threshold"):
            totals[k] += (st.get("qualify") or {}).get(k, 0)
        totals["prepared"] += (st.get("prepare") or {}).get("prepared", 0)

    qualified = q(
        """SELECT DISTINCT j.id, j.company, j.title, j.url, j.state, j.state_reason, s.score FROM job_events e
           JOIN jobs j ON j.id = e.job_id LEFT JOIN scores s ON s.job_id = j.id
           WHERE e.to_state = 'qualified' AND e.from_state != 'qualified' AND e.at >= ? ORDER BY s.score DESC""",
        (since_utc,))
    stuck = q(
        """SELECT j.id, j.company, j.title, j.url, j.state_reason, s.score FROM jobs j LEFT JOIN scores s ON s.job_id = j.id
           WHERE j.state = 'qualified' ORDER BY s.score DESC""")
    deliveries = q(
        """SELECT d.channel, d.status, d.at, j.company, j.title, j.url FROM deliveries d JOIN jobs j ON j.id = d.job_id
           WHERE d.at >= ? ORDER BY d.at""", (since_utc,))
    replies = q(
        """SELECT j.company, j.title, j.url FROM job_events e JOIN jobs j ON j.id = e.job_id
           WHERE e.to_state = 'replied' AND e.at >= ?""", (since_utc,))
    # Solo lo que entró a la cola en este período: lo de resúmenes anteriores que quedó sin hacer no se repite
    # (sigue en la página de pendientes y en `jobhunt queue`).
    manual = q(
        """SELECT m.id, m.reason, m.link, m.created_at, j.company, j.title, COALESCE(s.score, '') AS score FROM manual_queue m
           JOIN jobs j ON j.id = m.job_id LEFT JOIN scores s ON s.job_id = j.id
           WHERE m.resolved = 0 AND j.state != 'closed' AND m.created_at >= ? ORDER BY m.created_at""", (since_utc,))
    for m in manual:
        m["days"] = (now.date() - _local(m["created_at"]).date()).days
    pending_llm = conn.execute("SELECT COUNT(*) FROM jobs WHERE state = 'new' AND state_reason = 'pendiente de LLM'").fetchone()[0]
    cost = conn.execute("SELECT COALESCE(SUM(cost_usd), 0) FROM llm_costs WHERE at >= ?", (since_utc,)).fetchone()[0]
    last_run = conn.execute("SELECT id FROM runs ORDER BY id DESC LIMIT 1").fetchone()
    source_errors = q("SELECT source, error FROM source_runs WHERE run_id = ? AND error IS NOT NULL AND error != ''",
                      (last_run["id"],)) if last_run else []

    from jobhunt.discovery import recent_auto_companies

    auto_companies = recent_auto_companies(conn, since_utc)

    setup = []
    if not (cfg.data_dir / "Connections.csv").exists():
        setup.append("Falta data/Connections.csv: no hay detección de referidos de LinkedIn.")
    if cfg.shadow("ats") or cfg.shadow("email"):
        setup.append("Modo sombra activo: no se envía nada real a empresas; solo se simula.")
    if cfg.path("stop_file").exists():
        setup.append("Interruptor STOP activo: no se envía nada.")

    problems = [r for r in run_rows if r["status"] in ("falló", "errores", "no corrió")]
    if any(r["status"] in ("falló", "no corrió") for r in run_rows) or not runs:
        headline, level = "❌ Hubo corridas que no se hicieron", "bad"
    elif problems or source_errors:
        headline, level = "⚠️ Corrió, pero con errores", "warn"
    else:
        headline, level = "✅ Todo anduvo", "ok"
    for m in manual:
        # "ATS sin adaptador (getonbrd) — no encontré..." → título corto + detalle.
        head, _, rest = m["reason"].partition(" — ")
        m["reason_short"], m["reason_detail"] = head, rest
    n_for_you = len(manual) + len(replies)
    subject = (f"[jobhunt] {now:%d/%m} · {headline.split(' ', 1)[1]} · {len(qualified)} calificadas · "
               f"{len(deliveries)} {'simuladas' if cfg.shadow('ats') else 'enviadas'} · {n_for_you} para vos")
    return dict(
        now=now, since=since, headline=headline, headline_text=headline.split(" ", 1)[1], level=level,
        shadow=cfg.shadow("ats"), n_for_you=n_for_you, subject=subject, runs=run_rows, totals=totals, qualified=qualified,
        stuck=stuck, deliveries=deliveries, replies=replies, manual=manual, pending_llm=pending_llm, cost=cost,
        budget=float(cfg.get("llm.daily_budget_usd", 3.0)), source_errors=source_errors, setup=setup, auto_companies=auto_companies,
        report_hour=cfg.get("report.time", "13:00"),
    )


def _fmt_run(r: dict) -> str:
    tag = " (manual)" if r.get("manual") else ""
    line = f"  {r['when']:%d/%m %H:%M}{tag}: {r['status']}"
    return line + "".join(f"\n      - {d}" for d in r["detail"])


def to_text(d: dict) -> str:
    t = d["totals"]
    L = [d["headline"], f"Período: {d['since']:%d/%m %H:%M} a {d['now']:%d/%m %H:%M}", "", "CORRIDAS"]
    L += [_fmt_run(r) for r in d["runs"]] or ["  ninguna"]
    L += ["", "LO QUE HICE",
          f"  Avisos nuevos: {t['new']} (de {t['seen']} vistos) · descartados por reglas: {t['rules_discarded']}",
          f"  Puntuados: {t['scored']} · debajo del umbral: {t['below_threshold']} · calificados: {len(d['qualified'])}"]
    L += [f"    [{x['score']}] {x['company']} — {x['title']} {x['url']}" for x in d["qualified"]]
    L.append(f"  Materiales preparados: {t['prepared']}")
    if d["auto_companies"]:
        L.append(f"  Empresas que sumé al registro: {len(d['auto_companies'])}")
        L += [f"    {c['name']} ({c['ats']}/{c['slug']}): {c['note']}" for c in d["auto_companies"]]
    L.append(f"  Envíos: {len(d['deliveries'])}")
    L += [f"    {x['status']}: {x['company']} — {x['title']} ({x['channel']})" for x in d["deliveries"]]
    L += [f"  RESPUESTA: {x['company']} — {x['title']} {x['url']}" for x in d["replies"]]
    L += ["", "LO QUE NO HICE / QUEDÓ PENDIENTE"]
    for x in d["stuck"]:
        L.append(f"  Calificado sin preparar: [{x['score']}] {x['company']} — {x['title']}" + (f" ({x['state_reason']})" if x["state_reason"] else ""))
    if d["pending_llm"]:
        L.append(f"  Sin puntuar (falta LLM o se llegó al tope): {d['pending_llm']}")
    L += [f"  Fuente con error: {x['source']}: {x['error'][:150]}" for x in d["source_errors"]]
    L.append(f"  Para hacer a mano (salieron en este período): {len(d['manual'])}")
    L += [f"    #{m['id']} {m['company']} — {m['title']} [{m['reason']}] hace {m['days']} días {m['link']}" for m in d["manual"]]
    L += [f"  {s}" for s in d["setup"]]
    L += ["", f"Costo de IA en el período: USD {d['cost']:.2f} (tope diario USD {d['budget']:.2f})", "",
          f"Si un día no te llega este resumen a las {d['report_hour']}, la PC estaba apagada o falló el envío: mirá data/logs."]
    return "\n".join(L)


def render(d: dict) -> str:
    env = Environment(loader=FileSystemLoader(str(TEMPLATES)), autoescape=select_autoescape(["html", "j2"]))
    return env.get_template("report.html.j2").render(**d)


def send_report(conn: sqlite3.Connection, cfg: Config, mailer=None, *, send: bool = True,
                now: Optional[datetime] = None, sample: bool = False) -> dict:
    """Arma el resumen, lo guarda en data/reports y lo manda. Nunca tira excepción: devuelve qué pasó.

    Con `sample` el asunto lleva "[ejemplo]" y no se mueve el período del próximo resumen."""
    d = collect(conn, cfg, now)
    if sample:
        d["subject"] = d["subject"].replace("[jobhunt]", "[jobhunt] [ejemplo]", 1)
    html, text = render(d), to_text(d)
    out_dir = cfg.data_dir / "reports"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{d['now']:%Y-%m-%d_%H%M}.html"
    path.write_text(html, encoding="utf-8")
    res = {"path": str(path), "subject": d["subject"], "sent": False, "error": ""}
    if not send:
        return res
    to = report_to(cfg)
    mailer = mailer or report_mailer(cfg)
    if mailer is None or not to:
        res["error"] = "no hay forma de mandar mail: corré `jobhunt mail-setup`"
        log.error("resumen diario NO enviado: %s (quedó en %s)", res["error"], path)
        return res
    try:
        mailer.send(to, d["subject"], text, html=html)
    except Exception as e:
        res["error"] = str(e)
        log.error("resumen diario NO enviado: %s (quedó en %s)", e, path)
        return res
    res["sent"] = True
    if sample:
        return res
    _set_meta(conn, "last_report_at", d["now"].astimezone(timezone.utc).isoformat(timespec="seconds"))
    log.info("resumen diario enviado a %s: %s", to, d["subject"])
    return res


def send_alert(conn: sqlite3.Connection, cfg: Config, errors: list[dict], mailer=None,
               today: Optional[date] = None) -> bool:
    """Aviso inmediato de falla, uno por día como mucho (el resto va en el resumen diario)."""
    today = today or date.today()
    if _meta(conn, "last_alert_date") == today.isoformat():
        return False
    to = report_to(cfg)
    mailer = mailer or report_mailer(cfg)
    if mailer is None or not to:
        log.warning("hubo una falla y no hay mail configurado para avisarte (`jobhunt mail-setup`)")
        return False
    lines = [f"- {e.get('stage', '?')}: {e.get('error', '')}" for e in errors]
    body = ("Falló algo en la corrida de las " + datetime.now().strftime("%H:%M") + ":\n\n" + "\n".join(lines) +
            "\n\nLas demás etapas siguieron. Si vuelve a pasar hoy no te mando otro aviso: el detalle va en el resumen de las 13:00."
            "\nLog completo: data/logs")
    mailer.send(to, f"[jobhunt] ⚠️ Falló una corrida ({datetime.now():%d/%m %H:%M})", body)
    _set_meta(conn, "last_alert_date", today.isoformat())
    return True

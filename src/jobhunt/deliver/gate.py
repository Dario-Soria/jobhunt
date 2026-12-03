"""Gate único de barandas antes de cada envío (design D11)."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

from jobhunt.config import Config

# Canal de envío -> grupo para modo sombra y topes.
CHANNEL_GROUP = {"ats": "ats", "email": "email", "followup": "email"}


@dataclass
class GateResult:
    allowed: bool
    shadow: bool
    reason: str = ""
    code: str = ""      # stop | score | judge | cap | cooldown | recipient | ok


def local_day_start_utc() -> str:
    now_local = datetime.now().astimezone()
    start = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
    return start.astimezone(timezone.utc).replace(microsecond=0).isoformat()


def deliveries_today(conn: sqlite3.Connection, group: str) -> int:
    channels = [c for c, g in CHANNEL_GROUP.items() if g == group]
    marks = ",".join("?" for _ in channels)
    row = conn.execute(
        f"SELECT COUNT(*) AS n FROM deliveries WHERE channel IN ({marks}) AND status IN ('sent', 'shadow', 'uncertain') AND at >= ?",
        (*channels, local_day_start_utc()),
    ).fetchone()
    return int(row["n"])


def recent_company_contact(conn: sqlite3.Connection, company_norm: str, job_id: int, days: int) -> Optional[dict]:
    """Un contacto por empresa cada N días. Los envíos de la MISMA oportunidad (ATS + email + seguimiento)
    cuentan como un único contacto."""
    since = (datetime.now(timezone.utc) - timedelta(days=days)).replace(microsecond=0).isoformat()
    r = conn.execute(
        """SELECT * FROM deliveries WHERE company_norm = ? AND job_id != ? AND status IN ('sent', 'shadow', 'uncertain')
           AND at >= ? ORDER BY at DESC LIMIT 1""",
        (company_norm, job_id, since),
    ).fetchone()
    return dict(r) if r else None


def check(conn: sqlite3.Connection, cfg: Config, job: dict, channel: str, *, score: Optional[int],
          judge_ok: bool, recipient_status: Optional[str] = None) -> GateResult:
    group = CHANNEL_GROUP[channel]
    shadow = cfg.shadow(group)
    if cfg.path("stop_file").exists():
        return GateResult(False, shadow, "interruptor de emergencia (STOP) activo", "stop")
    min_score = int(cfg.get("thresholds.min_score", 75))
    if score is None or score < min_score:
        return GateResult(False, shadow, f"puntaje {score} bajo umbral {min_score}", "score")
    if not judge_ok:
        return GateResult(False, shadow, "material no aprobado por el juez", "judge")
    cap_key = "limits.applications_per_day" if group == "ats" else "limits.emails_per_day"
    cap = int(cfg.get(cap_key, 10))
    if deliveries_today(conn, group) >= cap:
        return GateResult(False, shadow, f"tope diario de {group} alcanzado ({cap})", "cap")
    days = int(cfg.get("limits.company_cooldown_days", 30))
    recent = recent_company_contact(conn, job["company_norm"], job["id"], days)
    if recent:
        return GateResult(False, shadow, f"la empresa recibió un envío el {recent['at'][:10]} (espera {days} días)", "cooldown")
    if group == "email" and recipient_status not in ("published", "verified"):
        return GateResult(False, shadow, f"destinatario no verificado ({recipient_status})", "recipient")
    return GateResult(True, shadow, "ok", "ok")

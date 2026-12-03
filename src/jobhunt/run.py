"""Corrida completa: perfil -> registro -> recolección -> calificación -> preparación -> envío -> seguimiento -> digest."""
from __future__ import annotations

import logging
import traceback
from datetime import datetime
from typing import Optional

from jobhunt.config import Config
from jobhunt.connections import import_connections
from jobhunt.db import connect
from jobhunt.discovery import active_companies, finish_run, run_discovery, start_run, sync_registry
from jobhunt.http import Http
from jobhunt.llm import LLM
from jobhunt.lock import RunLock, RunLocked
from jobhunt.profile import ProfileError, load_profile
from jobhunt.sources import SourceContext, enabled_sources

log = logging.getLogger("jobhunt")


def setup_logging(cfg: Config) -> None:
    log_dir = cfg.data_dir / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    if not log.handlers:
        fh = logging.FileHandler(log_dir / f"{datetime.now():%Y-%m}.log", encoding="utf-8")
        fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        log.addHandler(fh)
        sh = logging.StreamHandler()
        sh.setFormatter(logging.Formatter("%(message)s"))
        log.addHandler(sh)
    log.setLevel(logging.INFO)


def run(cfg: Config, *, stages: Optional[set[str]] = None, send_digest: bool = True, llm_client=None,
        mailer=None, filler=None, http: Optional[Http] = None) -> dict:
    stages = stages or {"collect", "qualify", "prepare", "deliver", "track", "digest"}
    setup_logging(cfg)
    lock = RunLock(cfg.data_dir / "run.lock")
    try:
        lock.acquire()
    except RunLocked as e:
        log.warning("corrida omitida: %s", e)
        return {"skipped": str(e)}
    conn = connect(cfg.db_path)
    stats: dict = {"notes": []}
    try:
        try:
            profile = load_profile(cfg.data_dir / "profile.yaml")
        except ProfileError as e:
            log.error("perfil inválido: %s", e)
            stats["notes"].append(f"Corrida abortada: {e}")
            if "digest" in stages:
                from jobhunt import digest

                digest.write_and_send(conn, cfg, mailer, stats, stats["notes"], send=send_digest)
            return {"aborted": str(e)}

        n_conn = import_connections(conn, cfg.data_dir / "Connections.csv")
        if n_conn == 0:
            stats["notes"].append("Sin Connections.csv: no hay detección de referidos (ver README).")
        sync_registry(conn, cfg.root / "companies.yaml")
        http = http or Http(cache_dir=cfg.data_dir / "http_cache")
        llm = LLM(cfg, conn, client=llm_client)
        if not llm.available():
            stats["notes"].append("LLM no configurado: se recolecta y filtra por reglas, pero no se puntúa ni se prepara nada.")
        if mailer is None and ("deliver" in stages or "track" in stages or "digest" in stages):
            from jobhunt.gmail import get_mailer

            mailer = get_mailer(cfg)
        if mailer is None:
            stats["notes"].append("Gmail no configurado: el digest queda en data/digests y los emails van a la cola manual.")
        if cfg.path("stop_file").exists():
            stats["notes"].append("Interruptor STOP activo: no se envía nada.")

        run_id = start_run(conn)
        if "collect" in stages:
            ctx = SourceContext(http=http, cfg=cfg, companies=active_companies(conn))
            stats["discovery"] = run_discovery(conn, ctx, enabled_sources(cfg), run_id)
            log.info("recolección: %s nuevos de %s vistos, %s cerrados", stats["discovery"]["new"], stats["discovery"]["seen"], stats["discovery"]["closed"])
        if "qualify" in stages:
            from jobhunt.qualify.pipeline import qualify_new_jobs

            stats["qualify"] = qualify_new_jobs(conn, cfg, profile, llm)
            log.info("calificación: %s", {k: v for k, v in stats["qualify"].items() if k != "discard_reasons"})
        if "prepare" in stages:
            from jobhunt.prepare.pipeline import prepare_qualified

            stats["prepare"] = prepare_qualified(conn, cfg, profile, llm, http)
            log.info("preparación: %s", stats["prepare"])
        if "deliver" in stages:
            from jobhunt.deliver.pipeline import deliver_prepared

            stats["deliver"] = deliver_prepared(conn, cfg, profile, llm, mailer, filler, http=http)
            log.info("envío: %s", stats["deliver"])
        if "track" in stages:
            from jobhunt.tracking import check_replies, send_followups

            stats["replies"] = check_replies(conn, mailer, cfg.get("gmail.sender", ""))
            stats["followups"] = send_followups(conn, cfg, profile, llm, mailer)
        try:
            from jobhunt.pending import write_page

            stats["pending_page"] = str(write_page(conn, cfg, profile))
        except Exception as e:  # la página es una comodidad: no frena la corrida
            log.warning("no pude generar la página de pendientes: %s", e)
        finish_run(conn, run_id, {k: v for k, v in stats.items() if k != "notes"})
        if "digest" in stages and _digest_due(conn, cfg):
            from jobhunt import digest

            stats["digest"] = digest.write_and_send(conn, cfg, mailer, stats, stats["notes"], send=send_digest)
            log.info("digest: %s", stats["digest"])
        return stats
    except Exception:
        log.error("error en la corrida:\n%s", traceback.format_exc())
        raise
    finally:
        conn.close()
        lock.release()


def _digest_due(conn, cfg: Config) -> bool:
    """Un digest por día: en la primera corrida a partir de `digest.hour` (hora local)."""
    hour = int(cfg.get("digest.hour", 15))
    now = datetime.now()
    if now.hour < hour:
        return bool(cfg.get("digest.every_run", False))
    row = conn.execute("SELECT value FROM meta WHERE key = 'last_digest_at'").fetchone()
    if not row or not row["value"]:
        return True
    last_local = datetime.fromisoformat(row["value"]).astimezone()
    return last_local.date() < now.date() or last_local.hour < hour

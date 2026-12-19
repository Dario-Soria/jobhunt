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
        mailer=None, filler=None, http: Optional[Http] = None, alert: bool = True, scheduled: bool = False,
        now: Optional[datetime] = None) -> dict:
    stages = stages or {"collect", "qualify", "prepare", "deliver", "track", "digest"}
    setup_logging(cfg)
    if scheduled and past_daily_cutoff(cfg, now):
        # La tarea "ejecuta en cuanto sea posible": si la PC estuvo apagada, una corrida de la mañana
        # arrancaría tarde. Después del resumen del día no se hace nada más hasta el día siguiente.
        msg = f"corrida programada omitida: ya pasó la hora del resumen ({cfg.get('report.time', '13:00')})"
        log.info(msg)
        return {"skipped": msg}
    lock = RunLock(cfg.data_dir / "run.lock")
    try:
        lock.acquire()
    except RunLocked as e:
        log.warning("corrida omitida: %s", e)
        return {"skipped": str(e)}
    conn = connect(cfg.db_path)
    stats: dict = {"notes": []}
    run_id = None
    try:
        try:
            profile = load_profile(cfg.data_dir / "profile.yaml")
        except ProfileError as e:
            log.error("perfil inválido: %s", e)
            stats["notes"].append(f"Corrida abortada: {e}")
            if "digest" in stages:
                from jobhunt import digest

                digest.write_and_send(conn, cfg, mailer, stats, stats["notes"], send=send_digest)
            err = [{"stage": "perfil", "error": _first_line(e)}]
            finish_run(conn, start_run(conn), {"errors": err, "failed": True})
            if alert:
                _alert(conn, cfg, err, mailer)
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
        stage = lambda name, fn: _stage(stats, name, fn)  # noqa: E731
        if "collect" in stages:
            ctx = SourceContext(http=http, cfg=cfg, companies=active_companies(conn))
            res = stage("recolección", lambda: run_discovery(conn, ctx, enabled_sources(cfg), run_id))
            if res is not None:
                stats["discovery"] = res
                log.info("recolección: %s nuevos de %s vistos, %s cerrados", res["new"], res["seen"], res["closed"])
        if "qualify" in stages:
            from jobhunt.qualify.pipeline import qualify_new_jobs

            res = stage("calificación", lambda: qualify_new_jobs(conn, cfg, profile, llm, http))
            if res is not None:
                stats["qualify"] = res
                log.info("calificación: %s", {k: v for k, v in res.items() if k != "discard_reasons"})
        if "prepare" in stages:
            from jobhunt.prepare.pipeline import prepare_qualified

            res = stage("preparación", lambda: prepare_qualified(conn, cfg, profile, llm, http))
            if res is not None:
                stats["prepare"] = res
                log.info("preparación: %s", res)
                for f in res.get("failed", []):
                    stats.setdefault("errors", []).append({"stage": "preparación", "error": f})
        if "deliver" in stages:
            from jobhunt.deliver.pipeline import deliver_prepared

            res = stage("envío", lambda: deliver_prepared(conn, cfg, profile, llm, mailer, filler, http=http))
            if res is not None:
                stats["deliver"] = res
                log.info("envío: %s", res)
                for f in res.get("failed", []):
                    stats.setdefault("errors", []).append({"stage": "envío", "error": f})
        if "track" in stages:
            from jobhunt.tracking import check_replies, send_followups

            res = stage("respuestas", lambda: check_replies(conn, mailer, cfg.get("gmail.sender", "")))
            if res is not None:
                stats["replies"] = res
            res = stage("seguimientos", lambda: send_followups(conn, cfg, profile, llm, mailer))
            if res is not None:
                stats["followups"] = res
        try:
            from jobhunt.pending import write_page

            stats["pending_page"] = str(write_page(conn, cfg, profile))
        except Exception as e:  # la página es una comodidad: no frena la corrida
            log.warning("no pude generar la página de pendientes: %s", e)
        if "digest" in stages and _digest_due(conn, cfg):
            from jobhunt import digest

            res = stage("digest", lambda: digest.write_and_send(conn, cfg, mailer, stats, stats["notes"], send=send_digest))
            if res is not None:
                stats["digest"] = res
                log.info("digest: %s", res)
        finish_run(conn, run_id, {k: v for k, v in stats.items() if k != "notes"})
        if stats.get("errors") and alert:
            _alert(conn, cfg, stats["errors"], mailer)
        return stats
    except Exception as e:
        log.error("error en la corrida:\n%s", traceback.format_exc())
        err = [{"stage": "corrida", "error": _first_line(e)}]
        try:
            if run_id is None:
                run_id = start_run(conn)
            finish_run(conn, run_id, {"errors": err, "failed": True})
        except Exception:
            pass
        if alert:
            _alert(conn, cfg, err, mailer)
        raise
    finally:
        conn.close()
        lock.release()


def _first_line(e: BaseException) -> str:
    return (str(e).strip().splitlines() or [type(e).__name__])[0][:500]


def _stage(stats: dict, name: str, fn):
    """Corre una etapa; si falla, lo anota y la corrida sigue con las demás (el resumen diario lo cuenta)."""
    try:
        return fn()
    except Exception as e:
        log.error("falló la etapa %s: %s\n%s", name, _first_line(e), traceback.format_exc())
        stats.setdefault("errors", []).append({"stage": name, "error": _first_line(e)})
        return None


def _alert(conn, cfg: Config, errors: list[dict], mailer=None) -> None:
    """Aviso inmediato por mail cuando algo falla (uno por día; el detalle va en el resumen diario)."""
    try:
        from jobhunt.report import report_mailer, send_alert

        send_alert(conn, cfg, errors, mailer=report_mailer(cfg) or mailer)
    except Exception as e:
        log.warning("no pude mandar el aviso de falla: %s", e)


def past_daily_cutoff(cfg: Config, now: Optional[datetime] = None) -> bool:
    """True si ya pasó la hora del resumen diario (report.time): desde ahí no corre nada programado hasta mañana."""
    hh, mm = (int(x) for x in str(cfg.get("report.time", "13:00")).split(":"))
    now = now or datetime.now()
    return (now.hour, now.minute) >= (hh, mm)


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

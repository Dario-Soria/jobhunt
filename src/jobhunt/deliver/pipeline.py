"""Envío de oportunidades preparadas por ATS y email, pasando siempre por el gate."""
from __future__ import annotations

import json
import logging
import re
import sqlite3
import traceback
from pathlib import Path
from typing import Optional

from jobhunt.config import Config
from jobhunt.contacts import best_email_contact
from jobhunt.db import loads
from jobhunt.deliver import gate
from jobhunt.deliver.ats_forms import SUPPORTED_ATS, FormFiller
from jobhunt.deliver.browser import has_open_tab, reconcile_tabs, record_open_tab
from jobhunt.deliver.resolve import resolve_to_company_ats, resolved_location_problem
from jobhunt.deliver.email_send import record_delivery, send_email
from jobhunt.llm import LLM, BudgetExceeded
from jobhunt.prepare import cv as cvmod
from jobhunt.prepare import writer
from jobhunt.prepare.judge import generate_with_judge, judge
from jobhunt.prepare.pipeline import enqueue_manual
from jobhunt.profile import Profile
from jobhunt.qualify.rules import role_in_argentina_scope
from jobhunt.qualify.segments import priority_key
from jobhunt.state import transition

log = logging.getLogger("jobhunt")

# Sitios que cobran al candidato por postular. Si el aviso no está también en el portal de la empresa, se descarta.
PAID_TO_APPLY = {"weworkremotely": "We Work Remotely cobra por postular (WWR Pro)"}


def _material(conn, job_id: int, kind: str) -> Optional[dict]:
    r = conn.execute("SELECT * FROM materials WHERE job_id = ? AND kind = ? ORDER BY id DESC LIMIT 1", (job_id, kind)).fetchone()
    return dict(r) if r else None


def _already(conn, job_id: int, channel: str, statuses=("sent", "uncertain")) -> bool:
    marks = ",".join("?" for _ in statuses)
    return conn.execute(
        f"SELECT 1 FROM deliveries WHERE job_id = ? AND channel = ? AND status IN ({marks})", (job_id, channel, *statuses)
    ).fetchone() is not None


def _shadowed(conn, job_id: int, channel: str) -> bool:
    return _already(conn, job_id, channel, ("shadow",))


def deliver_ats(conn, cfg: Config, profile: Profile, llm: Optional[LLM], job: dict, filler: FormFiller, http=None) -> str:
    """Devuelve sent | shadow | manual | uncertain | blocked:<code> | skip."""
    if _already(conn, job["id"], "ats") or has_open_tab(conn, job["id"]):
        return "skip"
    ats = job.get("ats") or ""
    link = job.get("apply_url") or job.get("url") or ""
    extra_reason = ""
    if ats not in SUPPORTED_ATS and http is not None:
        # Aviso de agregador: se busca el mismo aviso en el portal ATS de la empresa.
        res = resolve_to_company_ats(conn, http, job)
        problem = resolved_location_problem(res)
        if problem:
            transition(conn, job["id"], "discarded", problem[:300])
            return "discarded"
        if res.status == "resolved":
            job = {**job, "ats": res.ats, "apply_url": res.apply_url}
            ats, link = res.ats, res.apply_url
        else:
            extra_reason = f" — {res.reason}"
    if ats in PAID_TO_APPLY:
        # Avisos que quedaron en la base de una fuente que se dejó de leer: no se manda a nadie a un sitio de pago.
        transition(conn, job["id"], "discarded", f"{PAID_TO_APPLY[ats]}{extra_reason}"[:300])
        return "discarded"
    if ats not in SUPPORTED_ATS:
        reason = {"linkedin": "solo acepta Easy Apply de LinkedIn",
                  "indeed": "se postula dentro de Indeed (con tu cuenta de Indeed)"}.get(ats, f"ATS sin adaptador ({ats or 'desconocido'})")
        enqueue_manual(conn, job["id"], "ats", reason + extra_reason, link, "CV listo en data/cvs")
        return "manual"
    cv = _material(conn, job["id"], "cv")
    if not cv or not cv.get("path") or not cv.get("judge_ok"):
        return "blocked:judge"
    if not cvmod.is_current(cv):
        return "blocked:cv_format"  # CV de un formato anterior: no se envía; la etapa de preparación lo regenera
    ans_m = _material(conn, job["id"], "answers")
    answers = {}
    if ans_m and ans_m.get("judge_ok"):
        answers = {a["question"]: a["answer"] for a in json.loads(ans_m["content"] or "[]")}
    g = gate.check(conn, cfg, job, "ats", score=job.get("score"), judge_ok=True)
    if not g.allowed:
        return f"blocked:{g.code}"
    if g.shadow and _shadowed(conn, job["id"], "ats"):
        return "skip"

    def answer_open(label: str) -> Optional[str]:
        if llm is None or not llm.available():
            return None
        def gen(feedback: str) -> str:
            return writer.write_answers(llm, profile, job, [label], feedback)["answers"][0]["answer"]
        text, v, _ = generate_with_judge(gen, lambda t: judge(llm, profile, job, "answers", f"Q: {label}\nA: {t}"), "answers")
        return text if v.approved else None

    shot = cfg.data_dir / "screenshots" / f"{job['id']}_{re.sub(r'[^A-Za-z0-9]+', '_', job['company'])[:30]}.png"
    in_scope = role_in_argentina_scope(job.get("location") or "", loads(job.get("extra"), {}), job.get("primary_source") or "")
    out = filler.run(link, Path(cv["path"]), answers, shot, submit=not g.shadow, answer_open=answer_open,
                     role_in_ar_scope=in_scope, job=job)
    payload = {"fields": out.fields, "reasons": out.reasons, "url": link}
    if out.tab_target:
        record_open_tab(conn, job["id"], out.tab_target, link)
        where = f"Pestaña abierta en Chrome: [JH {job['id']}]."
    else:
        where = "No quedó una pestaña abierta: abrí el link."
    if out.status == "manual":
        enqueue_manual(conn, job["id"], "ats", "; ".join(out.reasons)[:300], link,
                       f"{where} Precargado: {len(out.fields)} campos. Captura: {out.screenshot}")
        return "manual"
    if out.status == "uncertain":
        record_delivery(conn, job, "ats", "uncertain", payload=payload, screenshot=out.screenshot, reason="sin confirmación")
        enqueue_manual(conn, job["id"], "ats", "envío incierto: no apareció confirmación", link,
                       f"{where} Captura: {out.screenshot}")
        return "uncertain"
    record_delivery(conn, job, "ats", out.status, payload=payload, screenshot=out.screenshot)
    return out.status


def deliver_email(conn, cfg: Config, job: dict, mailer) -> str:
    if _already(conn, job["id"], "email"):
        return "skip"
    m = _material(conn, job["id"], "email")
    if not m:
        return "none"
    contact = best_email_contact(conn, job["id"])
    if not contact:
        return "none"
    g = gate.check(conn, cfg, job, "email", score=job.get("score"), judge_ok=bool(m.get("judge_ok")),
                   recipient_status=contact.get("email_status"))
    if not g.allowed:
        return f"blocked:{g.code}"
    if g.shadow and _shadowed(conn, job["id"], "email"):
        return "skip"
    if not g.shadow and mailer is None:
        enqueue_manual(conn, job["id"], "email", "Gmail no configurado", f"mailto:{contact['email']}", m["content"][:500])
        return "manual"
    cv = _material(conn, job["id"], "cv")
    if cv and cv.get("path") and not cvmod.is_current(cv):
        return "blocked:cv_format"  # nunca se adjunta un CV de un formato anterior
    attachments = [Path(cv["path"])] if cv and cv.get("path") and Path(cv["path"]).exists() else []
    res = send_email(conn, job, mailer, to=contact["email"], material=m["content"], shadow=g.shadow, attachments=attachments)
    return res["status"]


def deliver_prepared(conn: sqlite3.Connection, cfg: Config, profile: Profile, llm: Optional[LLM], mailer,
                     filler: Optional[FormFiller] = None, http=None) -> dict:
    stats: dict = {"sent": 0, "shadow": 0, "manual": 0, "uncertain": 0, "blocked": {}, "stopped": False}
    if cfg.path("stop_file").exists():
        stats["stopped"] = True
        return stats
    try:
        # Antes de enviar nada: postulaciones que el candidato terminó en las pestañas que le dejamos.
        stats["tabs"] = reconcile_tabs(conn, cfg)
    except Exception as e:  # no frena la corrida
        stats["tabs"] = {"error": str(e).splitlines()[0][:200]}
    filler = filler or FormFiller(cfg, profile)
    jobs = [dict(r) for r in conn.execute(
        "SELECT j.*, s.score FROM jobs j JOIN scores s ON s.job_id = j.id WHERE j.state IN ('prepared', 'manual')")]
    jobs.sort(key=lambda j: priority_key(j["segment"], j["score"]))
    for job in jobs:
        results = []
        if job["state"] == "prepared":
            if stats.get("budget_hit"):
                continue
            try:
                r = deliver_ats(conn, cfg, profile, llm, job, filler, http=http)
            except BudgetExceeded:
                # Una pregunta abierta del formulario necesitaba al LLM y se llegó al tope: el aviso queda preparado
                # (sin email, para no marcarlo enviado a medias) y sale en la próxima corrida. Los de la cola manual
                # siguen mandando su email, que ya está redactado.
                stats["budget_hit"] = True
                continue
            except Exception as e:
                # Un formulario que falla no frena el envío de los demás: va a la cola manual y queda en el resumen.
                msg = (str(e).strip().splitlines() or [type(e).__name__])[0][:200]
                log.error("error enviando %s — %s: %s\n%s", job["company"], job["title"], msg, traceback.format_exc())
                enqueue_manual(conn, job["id"], "ats", f"error al llenar el formulario: {msg}",
                               job.get("apply_url") or job.get("url") or "", "CV listo en data/cvs")
                transition(conn, job["id"], "manual", f"error al llenar el formulario: {msg}"[:300])
                stats.setdefault("failed", []).append(f"{job['company']} — {job['title']}: {msg}"[:300])
                continue
            if r == "discarded":
                stats["discarded"] = stats.get("discarded", 0) + 1
                continue
            results.append(r)
        results.append(deliver_email(conn, cfg, job, mailer))
        for r in results:
            if r.startswith("blocked:"):
                code = r.split(":", 1)[1]
                stats["blocked"][code] = stats["blocked"].get(code, 0) + 1
                if code == "stop":
                    stats["stopped"] = True
            elif r in stats:
                stats[r] += 1
        if stats["stopped"]:
            break
        if "sent" in results or "uncertain" in results:
            transition(conn, job["id"], "sent", "enviado (" + ", ".join(r for r in results if r in ("sent", "uncertain")) + ")")
        elif "manual" in results and job["state"] == "prepared":
            transition(conn, job["id"], "manual", "derivado a la cola manual")
    return stats

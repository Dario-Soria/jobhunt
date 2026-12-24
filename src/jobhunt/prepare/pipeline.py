"""Prepara materiales para oportunidades calificadas: contactos, CV, respuestas, email, LinkedIn."""
from __future__ import annotations

import json
import logging
import sqlite3
import traceback
from typing import Optional

from jobhunt.config import Config
from jobhunt.contacts import best_email_contact, discover_contacts
from jobhunt.db import dumps, loads, now_iso
from jobhunt.forms import decide_field
from jobhunt.http import Http
from jobhunt.llm import LLM, BudgetExceeded
from jobhunt.prepare import cv as cvmod
from jobhunt.prepare import writer
from jobhunt.prepare.judge import Verdict, generate_with_judge, hard_checks, judge
from jobhunt.profile import Profile
from jobhunt.qualify.segments import priority_key
from jobhunt.state import transition

log = logging.getLogger("jobhunt")
MAX_PREPARE_ATTEMPTS = 3  # después de tantos errores seguidos, el aviso pasa a la cola manual
DEFAULT_MAX_PREPARE_AGE_DAYS = 14  # no se gasta en preparar avisos publicados hace más que esto (0 = sin límite)


def save_material(conn, job_id: int, kind: str, content: str, verdict: Optional[Verdict], attempts: int,
                  path: str = "", target: str = "") -> int:
    cur = conn.execute(
        """INSERT INTO materials(job_id, kind, content, path, judge_ok, judge_notes, attempts, target, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (job_id, kind, content, path or None, None if verdict is None else int(verdict.approved),
         None if verdict is None else verdict.notes, attempts, target or None, now_iso()),
    )
    conn.commit()
    return cur.lastrowid


def enqueue_manual(conn, job_id: int, channel: str, reason: str, link: str, details: str = "") -> None:
    """Un solo ítem pendiente por postulación y canal: un motivo nuevo se suma al que ya estaba."""
    cur = conn.execute(
        "SELECT * FROM manual_queue WHERE job_id = ? AND channel = ? AND resolved = 0 ORDER BY id LIMIT 1", (job_id, channel)
    ).fetchone()
    if cur is None:
        conn.execute(
            "INSERT INTO manual_queue(job_id, channel, reason, link, details, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (job_id, channel, reason, link, details[:2000], now_iso()),
        )
        conn.commit()
        return
    if reason in (cur["reason"] or ""):
        return
    merged_reason = f"{reason}; {cur['reason']}" if cur["reason"] else reason
    merged_details = " | ".join(d for d in (details, cur["details"] or "") if d)
    conn.execute("UPDATE manual_queue SET reason = ?, link = ?, details = ? WHERE id = ?",
                 (merged_reason[:1000], link or cur["link"], merged_details[:2000], cur["id"]))
    conn.commit()


def greenhouse_questions(http: Http, job: dict) -> list[dict]:
    extra = loads(job["extra"], {})
    board, jid = extra.get("board"), extra.get("job_id")
    if job.get("ats") != "greenhouse" or not board or not jid:
        return []
    d = http.get_json(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{jid}?questions=true")
    out = []
    for q in d.get("questions") or []:
        types = [f.get("type") for f in q.get("fields") or []]
        out.append({"label": q.get("label", ""), "required": bool(q.get("required")), "types": types})
    return out


def open_text_questions(profile: Profile, questions: list[dict]) -> list[str]:
    out = []
    for q in questions:
        is_text = any(t in ("textarea", "input_text") for t in q["types"])
        d = decide_field(profile, q["label"], is_open_text="textarea" in q["types"])
        if is_text and d.kind == "open":
            out.append(q["label"])
    return out


def prepare_cv(conn: sqlite3.Connection, cfg: Config, profile: Profile, llm: LLM, job: dict) -> bool:
    """Genera, juzga y compila el CV de una página. Si no queda aprobado, lo deja en la cola manual. Devuelve si sirve."""
    cv_data_box: dict = {}

    def gen_cv(feedback: str) -> str:
        sel = cvmod.select_content(llm, profile, job, feedback)
        data = cvmod.build_cv_data(profile, sel, job["company"])
        cv_data_box["data"] = data
        cv_data_box["selection_problems"] = cvmod.selection_problems(profile, sel)
        return cvmod.cv_text(data)

    cv_text, cv_v, cv_attempts = generate_with_judge(gen_cv, lambda text: judge(llm, profile, job, "cv", text), "cv")
    data = cv_data_box["data"]
    det = cvmod.unsupported_cv_facts(profile, data) + cv_data_box["selection_problems"]
    if det:
        cv_v = Verdict(False, cv_v.problems + det, cv_v.unsupported)
    pdf_path, cv_reason = "", "CV rechazado por el juez"
    if cv_v.approved:
        # Una sola página, comprobada sobre el documento compilado; si sobra, se recorta lo menos relevante.
        pdf, data, pages = cvmod.render_one_page(profile, data, cfg.data_dir / "cvs" / cvmod.cv_filename(profile, job))
        if pdf is None:
            cv_reason = "el CV no entra en una página"
            cv_v = Verdict(False, cv_v.problems + [f"{cv_reason}: ocupa {pages} páginas después de todos los recortes"],
                           cv_v.unsupported)
        else:
            pdf_path = str(pdf)
    save_material(conn, job["id"], "cv", json.dumps(data, ensure_ascii=False), cv_v, cv_attempts, path=pdf_path)
    if not cv_v.approved:
        enqueue_manual(conn, job["id"], "ats", cv_reason, job.get("apply_url") or job.get("url"), cv_v.notes)
    return cv_v.approved


def stale_cv_jobs(conn: sqlite3.Connection) -> list[dict]:
    """Postulaciones todavía sin enviar cuyo CV guardado es de un formato anterior (design D11)."""
    rows = conn.execute(
        """SELECT j.*, s.score FROM jobs j LEFT JOIN scores s ON s.job_id = j.id
           WHERE j.state = 'prepared'
              OR (j.state = 'manual' AND EXISTS (SELECT 1 FROM manual_queue q WHERE q.job_id = j.id AND q.resolved = 0))""")
    out = []
    for r in rows:
        m = conn.execute("SELECT content FROM materials WHERE job_id = ? AND kind = 'cv' ORDER BY id DESC LIMIT 1",
                         (r["id"],)).fetchone()
        if m is not None and not cvmod.is_current(dict(m)):
            out.append(dict(r))
    return out


def refresh_stale_cvs(conn: sqlite3.Connection, cfg: Config, profile: Profile, llm: LLM, jobs: list[dict]) -> dict:
    """Vuelve a generar, con el formato vigente, el CV de las postulaciones pendientes que tenían uno anterior."""
    out = {"refreshed": 0, "rejected": 0, "failed": []}
    for job in jobs:
        try:
            ok = prepare_cv(conn, cfg, profile, llm, job)
        except BudgetExceeded:
            break
        except Exception as e:  # una que falla no frena a las demás; el CV viejo sigue sin poder usarse
            msg = str(e).splitlines()[0] if str(e) else type(e).__name__
            log.error("error regenerando el CV de %s — %s: %s\n%s", job["company"], job["title"], msg, traceback.format_exc())
            out["failed"].append(f"{job['company']} — {job['title']}: {msg}"[:300])
            continue
        if ok:
            out["refreshed"] += 1
        else:
            out["rejected"] += 1
            if job["state"] == "prepared":
                transition(conn, job["id"], "manual", "CV regenerado y rechazado")
    return out


def prepare_job(conn: sqlite3.Connection, cfg: Config, profile: Profile, llm: LLM, http: Http, job: dict) -> str:
    """Devuelve el nuevo estado: prepared | manual."""
    review = lambda kind, recipient="": (lambda text: judge(llm, profile, job, kind, text, recipient))  # noqa: E731

    # 1) Contactos (referidos + quien contrata).
    contacts = discover_contacts(conn, http, job, verify_smtp=bool(cfg.get("contacts.verify_smtp", True)))

    # 2) CV adaptado.
    if not prepare_cv(conn, cfg, profile, llm, job):
        return "manual"

    # 3) Respuestas: solo a las preguntas abiertas reales del formulario (Greenhouse publica las suyas). Sin
    # preguntas conocidas no se escribe nada acá: unas genéricas casi nunca coinciden con el formulario, y las
    # preguntas reales de Lever/Ashby se responden al llenarlo (deliver.answer_open).
    try:
        questions = open_text_questions(profile, greenhouse_questions(http, job))
    except Exception:
        questions = []
    if questions:
        def gen_answers(feedback: str) -> str:
            return json.dumps(writer.write_answers(llm, profile, job, questions, feedback)["answers"], ensure_ascii=False)

        ans_text, ans_v, ans_attempts = generate_with_judge(gen_answers, review("answers"), "answers")
        save_material(conn, job["id"], "answers", ans_text, ans_v, ans_attempts)
        if not ans_v.approved:
            enqueue_manual(conn, job["id"], "ats", "respuestas rechazadas por el juez", job.get("apply_url") or job.get("url"),
                           ans_v.notes)

    # 4) Email a quien contrata (si hay contacto con email).
    contact = best_email_contact(conn, job["id"])
    if contact:
        def gen_email(feedback: str) -> str:
            e = writer.write_email(llm, profile, job, contact, feedback)
            return f"Subject: {e['subject']}\n\n{e['body']}"

        em_text, em_v, em_attempts = generate_with_judge(gen_email, review("email", contact.get("email") or ""), "email")
        save_material(conn, job["id"], "email", em_text, em_v, em_attempts, target=contact["email"])
        if not em_v.approved:
            enqueue_manual(conn, job["id"], "email", "email rechazado por el juez", f"mailto:{contact['email']}", em_v.notes)
        elif contact.get("email_status") == "unverified":
            enqueue_manual(conn, job["id"], "email", "email no verificado", f"mailto:{contact['email']}",
                           f"{contact.get('name') or ''} — {contact['email']} (deducido por patrón)")

    # 5) Borradores de LinkedIn (siempre manuales).
    lang = cfg.get("writing.referral_language", "es")
    for ref in contacts["referrals"][:3]:
        def gen_ref(feedback: str, ref=ref) -> str:
            return writer.write_linkedin_referral(llm, profile, job, ref, lang, feedback)["message"]

        t, v, a = generate_with_judge(gen_ref, review("linkedin_referral", ref["name"]), "linkedin_referral")
        save_material(conn, job["id"], "linkedin_referral", t, v, a, target=ref["name"])
    hiring_people = [dict(r) for r in conn.execute(
        "SELECT * FROM contacts WHERE job_id = ? AND kind = 'hiring' AND name IS NOT NULL AND profile_url LIKE '%linkedin.com%'", (job["id"],))]
    for hp in hiring_people[:1]:
        def gen_note(feedback: str, hp=hp) -> str:
            return writer.write_linkedin_note(llm, profile, job, hp, feedback)["message"]

        t, v, a = generate_with_judge(gen_note, review("linkedin_note", hp["name"]), "linkedin_note")
        save_material(conn, job["id"], "linkedin_note", t, v, a, target=hp["name"])
    return "prepared"


def resolve_before_preparing(conn: sqlite3.Connection, http: Optional[Http], job: dict) -> str:
    """Aviso de agregador: busca el mismo aviso en el portal ATS de la empresa ANTES de gastar en prepararlo.
    Así las preguntas reales de Greenhouse se responden bien y un puesto que en el portal real es de otro país
    ("Anywhere" en el agregador, "Sweden (Remote)" en Greenhouse) se descarta sin gastar. Devuelve el motivo para
    descartarlo, o ""."""
    from jobhunt.deliver.ats_forms import SUPPORTED_ATS
    from jobhunt.deliver.resolve import resolve_to_company_ats, resolved_location_problem

    if http is None or (job.get("ats") or "") in SUPPORTED_ATS:
        return ""
    try:
        res = resolve_to_company_ats(conn, http, job)
    except Exception as e:  # red: se prepara igual y el envío vuelve a intentar
        log.info("no pude buscar el portal de %s: %s", job["company"], e)
        return ""
    if res.status == "resolved":
        job.update(dict(conn.execute("SELECT ats, apply_url, extra FROM jobs WHERE id = ?", (job["id"],)).fetchone()))
    return resolved_location_problem(res)


def prepare_qualified(conn: sqlite3.Connection, cfg: Config, profile: Profile, llm: Optional[LLM], http: Http) -> dict:
    from jobhunt.deliver.gate import recent_company_contact
    from jobhunt.qualify.pipeline import evergreen_companies, is_too_old

    stats = {"prepared": 0, "manual": 0, "skipped_no_llm": 0, "errors": 0, "waiting_cooldown": 0, "too_old": 0,
             "discarded_location": 0}
    jobs = [dict(r) for r in conn.execute(
        "SELECT j.*, s.score FROM jobs j JOIN scores s ON s.job_id = j.id WHERE j.state = 'qualified'")]
    # Preparar cuesta ~USD 0.30 por aviso: no se gasta en avisos viejos (pueden haber quedado calificados de antes,
    # o esperando que pase el plazo entre contactos con la misma empresa).
    max_days = float(cfg.get("limits.max_prepare_age_days", DEFAULT_MAX_PREPARE_AGE_DAYS) or 0)
    evergreen = evergreen_companies(cfg)      # intermediarias: sus avisos siguen abiertos aunque sean viejos
    fresh = []
    for j in jobs:
        if is_too_old(j, max_days * 24) and j["company_norm"] not in evergreen:
            transition(conn, j["id"], "discarded", f"aviso publicado hace más de {max_days:g} días: no se prepara")
            stats["too_old"] += 1
        else:
            fresh.append(j)
    jobs = fresh
    # Si a la empresa ya se le escribió hace poco, el envío no va a salir: no se gasta en preparar. El aviso queda
    # calificado y se prepara cuando termine la espera (si sigue publicado).
    days = int(cfg.get("limits.company_cooldown_days", 30))
    waiting = [j for j in jobs if recent_company_contact(conn, j["company_norm"], j["id"], days)]
    stats["waiting_cooldown"] = len(waiting)
    jobs = [j for j in jobs if j not in waiting]
    stale = stale_cv_jobs(conn)
    if not jobs and not stale:
        return stats
    if llm is None or not llm.available():
        stats["skipped_no_llm"] = len(jobs)
        if stale:
            stats["cv_stale_pending"] = len(stale)
        return stats
    # Antes de gastar en el LLM: si el CV no se puede compilar (falta Typst o la fuente), la etapa falla con un
    # mensaje claro y se avisa, en vez de fallar aviso por aviso.
    cvmod.check_toolchain(profile)
    if stale:
        res = refresh_stale_cvs(conn, cfg, profile, llm, stale)
        stats["cv_refreshed"], stats["cv_refresh_rejected"] = res["refreshed"], res["rejected"]
        if res["failed"]:
            stats["errors"] += len(res["failed"])
            stats.setdefault("failed", []).extend(res["failed"])
    jobs.sort(key=lambda j: priority_key(j["segment"], j["score"]))
    cap = int(cfg.get("limits.prepare_per_run", 0)) or 2 * int(cfg.get("limits.applications_per_day", 10))
    # Preparar con el modelo grande cuesta ~USD 0.30 por aviso: se deja una reserva para que el envío pueda
    # responder las preguntas abiertas de los formularios de lo que ya está preparado.
    reserve = float(cfg.get("llm.delivery_reserve_usd", 0.5))
    for job in jobs[:cap]:
        if llm.budget_left() < reserve:
            stats["budget_reserved"] = True
            break
        problem = resolve_before_preparing(conn, http, job)
        if problem:
            transition(conn, job["id"], "discarded", problem[:300])
            stats["discarded_location"] += 1
            continue
        try:
            new_state = prepare_job(conn, cfg, profile, llm, http, job)
        except BudgetExceeded:
            break
        except Exception as e:  # un aviso que falla no frena a los demás ni al resto de la corrida
            stats["errors"] += 1
            msg = str(e).splitlines()[0] if str(e) else type(e).__name__
            log.error("error preparando %s — %s: %s\n%s", job["company"], job["title"], msg, traceback.format_exc())
            fails = conn.execute(
                "SELECT COUNT(*) FROM job_events WHERE job_id = ? AND to_state = 'qualified' AND reason LIKE 'error preparando%'",
                (job["id"],)).fetchone()[0] + 1
            stats.setdefault("failed", []).append(f"{job['company']} — {job['title']}: {msg}"[:300])
            if fails >= MAX_PREPARE_ATTEMPTS:
                # Se deja de reintentar (cada intento gasta LLM): queda para hacerlo a mano.
                enqueue_manual(conn, job["id"], "ats", f"no pude preparar los materiales ({fails} intentos)",
                               job.get("apply_url") or job.get("url"), msg[:500])
                transition(conn, job["id"], "manual", f"error preparando ({fails} intentos): {msg}"[:300])
                stats["manual"] += 1
            else:
                transition(conn, job["id"], "qualified", f"error preparando (intento {fails}): {msg}"[:300])
            continue
        transition(conn, job["id"], new_state, "materiales listos" if new_state == "prepared" else "materiales rechazados")
        stats[new_state] += 1
    return stats

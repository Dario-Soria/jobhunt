"""Orquesta la calificación: reglas -> LLM (elegibilidad ambigua + puntaje) -> segmento."""
from __future__ import annotations

import hashlib
import logging
import re
import sqlite3
from datetime import datetime, timedelta, timezone

from jobhunt.config import Config
from jobhunt.db import dumps, loads, now_iso
from jobhunt.discovery import propose_company
from jobhunt.llm import LLM, BudgetExceeded, LLMRefusal, LLMUnavailable
from jobhunt.profile import Profile
from jobhunt.qualify.fulltext import MAX_FETCH_ATTEMPTS, MIN_DESC, fetch_description, needs_description
from jobhunt.qualify.rules import apply_rules
from jobhunt.qualify.scoring import SCORE_SYSTEM, classify_eligibility, score_job
from jobhunt.qualify.segments import assign_segment
from jobhunt.state import transition
from jobhunt.text import norm_company

log = logging.getLogger(__name__)

PROPOSABLE_SOURCES = {"hn", "yc", "getro"}
DEFAULT_MIN_SCORE = 70
RECONSIDER_DAYS = 14   # solo se revisan descartados que alguna fuente mostró en estas dos semanas (siguen abiertos)
DEFAULT_MAX_AGE_HOURS = 36   # solo se califican avisos publicados en las últimas N horas (0 = sin límite). Más de 24:
                             # si un día no corre la tarea, lo publicado ese día se califica al siguiente
DEFAULT_BACKLOG_DAYS = 14    # ventana de antigüedad para los avisos de una empresa recién incorporada al registro
NEW_COMPANY_DAYS = 3         # "recién incorporada": su alta tiene menos de N días
DEFAULT_REVIEW_BAND = 8      # puntajes entre el umbral y umbral+N-1 se confirman con un modelo mejor antes de preparar
DEFAULT_RESCUE_BAND = 10     # puntajes entre umbral-N y umbral-1 también: el modelo chico no descarta solo lo que quedó cerca
# Descartes que hicieron las reglas solas (sin LLM): si las reglas cambian, se vuelven a mirar.
_AGE_REASON = re.compile(r"^aviso publicado hace más de [\d.]+ hs$")   # el corte de la calificación, no el de preparar
_RULE_REASON = re.compile(r"^(rol|seniority)$|^idioma: |^no elegible: ubicación \((?!LLM:)")


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def profile_hash(profile: Profile) -> str:
    """Con qué se puntuó: los datos del perfil y el criterio. Si cambia cualquiera de los dos, se vuelve a puntuar."""
    return _hash(profile.facts_text() + "\n" + SCORE_SYSTEM)


def desc_hash(description: str | None) -> str:
    return _hash(re.sub(r"\s+", " ", description or "").strip().lower())


def post_age_hours(job: dict, now: datetime | None = None) -> float | None:
    """Horas desde que se publicó el aviso. Sin fecha de la fuente (p. ej. YC), desde que lo vimos por primera vez."""
    now = now or datetime.now(timezone.utc)
    for key in ("posted_at", "first_seen"):
        value = str(job.get(key) or "").strip()
        if not value:
            continue
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            continue
        if len(value) == 10:          # solo fecha: se cuenta desde el final de ese día
            dt = dt + timedelta(days=1)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return (now - dt).total_seconds() / 3600
    return None


def is_too_old(job: dict, max_age_hours: float, now: datetime | None = None) -> bool:
    if not max_age_hours:
        return False
    age = post_age_hours(job, now)
    return age is not None and age > max_age_hours


def new_companies(conn: sqlite3.Connection, now: datetime | None = None) -> set[str]:
    """Empresas activas incorporadas al registro en los últimos días (sembradas o dadas de alta solas)."""
    since = ((now or datetime.now(timezone.utc)) - timedelta(days=NEW_COMPANY_DAYS)).replace(microsecond=0).isoformat()
    return {r["norm_name"] for r in conn.execute(
        "SELECT norm_name FROM companies WHERE status = 'active' AND created_at >= ?", (since,))}


def in_first_read(job: dict, fresh: set[str], backlog_hours: float) -> bool:
    """Primera lectura de una empresa recién incorporada: sus avisos se califican aunque tengan hasta `backlog_hours`."""
    return job["company_norm"] in fresh and not is_too_old(job, backlog_hours)


def evergreen_companies(cfg: Config) -> set[str]:
    """Empresas a las que no se les corta por antigüedad: intermediarias que dejan los avisos abiertos durante meses,
    así que la fecha de publicación no dice si el puesto sigue vigente (si lo cierran, sale de su portal)."""
    return {norm_company(n) for n in (cfg.get("limits.no_age_limit_companies") or []) if n}


def within_age(job: dict, max_age_hours: float, fresh: set[str] = frozenset(), backlog_hours: float = 0,
               evergreen: set[str] = frozenset()) -> bool:
    """True si el aviso se califica: es reciente, es de una empresa sin corte por antigüedad, o entra en la
    primera lectura de una empresa recién incorporada."""
    if not is_too_old(job, max_age_hours) or job["company_norm"] in evergreen:
        return True
    return bool(fresh) and in_first_read(job, fresh, backlog_hours)


def register_from_board(conn: sqlite3.Connection, http, job: dict) -> tuple[str, bool]:
    """Aviso elegible visto fuera del portal de la empresa, de una empresa que no está en el registro: si el mismo
    aviso está en su portal Greenhouse/Lever/Ashby, la empresa entra sola al registro y el aviso pasa a apuntar al
    portal (spec job-discovery). Devuelve (motivo para descartar el aviso o "", hubo alta)."""
    from jobhunt.deliver.resolve import SUPPORTED, resolve_to_company_ats, resolved_location_problem

    if http is None or (job.get("ats") or "") in SUPPORTED or not job.get("company_norm"):
        return "", False
    if conn.execute("SELECT 1 FROM companies WHERE norm_name = ?", (job["company_norm"],)).fetchone():
        return "", False        # ya se sabe de ella: activa, propuesta, rechazada o sin portal
    try:
        res = resolve_to_company_ats(conn, http, job)
    except Exception as e:      # red: no cambia nada; al preparar el aviso se vuelve a buscar el portal
        log.info("no pude buscar el portal de %s: %s", job["company"], e)
        return "", False
    if res.status == "resolved":
        job.update(dict(conn.execute("SELECT ats, apply_url, extra FROM jobs WHERE id = ?", (job["id"],)).fetchone()))
    return resolved_location_problem(res), res.registered


def _company_segment(conn: sqlite3.Connection, company_norm: str):
    r = conn.execute("SELECT segment, status FROM companies WHERE norm_name = ?", (company_norm,)).fetchone()
    return (r["segment"], r["status"]) if r else (None, None)


def _add_flags(conn, job_id: int, flags: list[str]) -> None:
    cur = loads(conn.execute("SELECT flags FROM jobs WHERE id = ?", (job_id,)).fetchone()["flags"], [])
    for f in flags:
        if f not in cur:
            cur.append(f)
    conn.execute("UPDATE jobs SET flags = ? WHERE id = ?", (dumps(cur), job_id))


def recheck_qualified(conn: sqlite3.Connection) -> int:
    """Vuelve a pasar las reglas a los calificados que todavía no se prepararon: si las reglas mejoraron
    (p.ej. un patrón nuevo de "solo EE. UU."), no se gasta en preparar algo que hoy se descartaría."""
    n = 0
    for job in [dict(r) for r in conn.execute("SELECT * FROM jobs WHERE state = 'qualified'")]:
        remote = None if job["remote"] is None else bool(job["remote"])
        extra = loads(job["extra"], {})
        rr = apply_rules(job["title"], job["location"] or "", remote, job["description"] or "",
                         extra, job["primary_source"] or "")
        if rr.decision == "discard":
            transition(conn, job["id"], "discarded", f"{rr.reason} [revisión de calificados]")
            n += 1
        elif rr.decision == "ambiguous" and "eligibility_llm" not in extra:
            # Pasó como elegible con reglas viejas: antes de gastar en prepararlo, que el LLM mire la ubicación.
            transition(conn, job["id"], "new", f"se vuelve a calificar: falta confirmar la ubicación ({rr.reason})"[:300])
            n += 1
    return n


def reconsider_discarded(conn: sqlite3.Connection, profile: Profile, min_score: int, max_age_hours: float = 0,
                         fresh: set[str] = frozenset(), backlog_hours: float = 0, evergreen: set[str] = frozenset()) -> dict:
    """Vuelve a mirar los descartados que siguen publicados, sin gastar LLM en esta etapa:
    - puntuados con nota que hoy alcanza el umbral (el umbral bajó) -> calificados;
    - puntuados con otro perfil, otro criterio de puntaje u otra versión del aviso -> 'new', para puntuarlos de nuevo;
    - descartados por las reglas solas que con las reglas de hoy pasan -> 'new';
    - descartados por antigüedad que hoy ya no se cortan (la empresa pasó a no tener corte) -> 'new'."""
    out = {"threshold": 0, "rescore_profile": 0, "rescore_description": 0, "rules": 0, "age": 0}
    since = (datetime.now(timezone.utc) - timedelta(days=RECONSIDER_DAYS)).isoformat()
    current = profile_hash(profile)
    rows = conn.execute(
        """SELECT j.*, s.score, s.profile_hash, s.desc_hash FROM jobs j LEFT JOIN scores s ON s.job_id = j.id
           WHERE j.state = 'discarded' AND j.last_seen >= ?""", (since,)).fetchall()
    for r in rows:
        if not within_age(dict(r), max_age_hours, fresh, backlog_hours, evergreen):
            continue   # fuera de la ventana de avisos recientes: no se vuelve a mirar
        reason = r["state_reason"] or ""
        if _AGE_REASON.search(reason):
            transition(conn, r["id"], "new", "se vuelve a calificar: ya no se corta por antigüedad")
            out["age"] += 1
        elif reason.startswith("puntaje ") and r["score"] is not None:
            if r["profile_hash"] and r["profile_hash"] != current:
                transition(conn, r["id"], "new", "se vuelve a puntuar: cambió el perfil o el criterio de puntaje")
                out["rescore_profile"] += 1
            elif r["desc_hash"] and r["desc_hash"] != desc_hash(r["description"]):
                transition(conn, r["id"], "new", "se vuelve a puntuar: cambió el aviso")
                out["rescore_description"] += 1
            elif r["score"] >= min_score:
                extra = loads(r["extra"], {})
                rr = apply_rules(r["title"], r["location"] or "", None if r["remote"] is None else bool(r["remote"]),
                                 r["description"] or "", extra, r["primary_source"] or "")
                if rr.decision == "discard":
                    continue   # con las reglas de hoy no corresponde (p. ej. la ubicación)
                if needs_description(dict(r), extra) or (rr.decision == "ambiguous" and "eligibility_llm" not in extra):
                    # Se puntuó sin el texto completo o sin confirmar la ubicación: se hace bien antes de preparar.
                    transition(conn, r["id"], "new", "se vuelve a calificar: alcanza el umbral, falta confirmar texto o ubicación")
                    out["rescore_description"] += 1
                    continue
                transition(conn, r["id"], "qualified", f"puntaje {r['score']} (alcanza el umbral actual de {min_score})")
                out["threshold"] += 1
        elif _RULE_REASON.search(reason):
            rr = apply_rules(r["title"], r["location"] or "", None if r["remote"] is None else bool(r["remote"]),
                             r["description"] or "", loads(r["extra"], {}), r["primary_source"] or "")
            if rr.decision != "discard":
                transition(conn, r["id"], "new", f"se vuelve a calificar: con las reglas de hoy no se descarta ({reason[:80]})")
                out["rules"] += 1
    return out


def _ensure_description(conn: sqlite3.Connection, http, job: dict, extra: dict) -> str:
    """'ok' si hay texto para puntuar; 'retry' si hay que volver a intentar en otra corrida; 'give_up' si no hay caso."""
    if not needs_description(job, extra):
        return "ok"
    if http is None:      # sin cliente HTTP (pruebas, etapa suelta) se puntúa con lo que hay
        return "ok"
    text = ""
    try:
        text = fetch_description(http, job.get("url") or job.get("apply_url") or "")
    except Exception as e:  # red, 403, 404: se reintenta en la próxima corrida
        log.info("no pude leer el aviso %s (%s): %s", job["id"], job.get("url"), e)
    if len(text.strip()) >= MIN_DESC:
        job["description"] = text.strip()
        extra["full_description"] = True
        extra.pop("description_attempts", None)
        conn.execute("UPDATE jobs SET description = ?, extra = ? WHERE id = ?", (job["description"], dumps(extra), job["id"]))
        conn.commit()
        return "ok"
    if job.get("primary_source") == "yc" and len((job.get("description") or "").strip()) >= 120:
        return "ok"   # YC: si la página no responde, alcanza con el resumen del listado (trae ubicación, visa, experiencia)
    extra["description_attempts"] = int(extra.get("description_attempts", 0)) + 1
    conn.execute("UPDATE jobs SET extra = ? WHERE id = ?", (dumps(extra), job["id"]))
    conn.commit()
    return "give_up" if extra["description_attempts"] >= MAX_FETCH_ATTEMPTS else "retry"


def qualify_new_jobs(conn: sqlite3.Connection, cfg: Config, profile: Profile, llm: LLM | None, http=None) -> dict:
    stats = {"rules_discarded": 0, "pending_llm": 0, "scored": 0, "qualified": 0, "below_threshold": 0,
             "proposed_companies": 0, "auto_companies": 0, "llm_errors": 0, "no_description": 0, "reviewed": 0, "review_dropped": 0,
             "review_rescued": 0,
             "discard_reasons": {}}
    stats["rechecked_discarded"] = recheck_qualified(conn)
    min_score = int(cfg.get("thresholds.min_score", DEFAULT_MIN_SCORE))
    review_band = int(cfg.get("thresholds.review_band", DEFAULT_REVIEW_BAND) or 0)
    rescue_band = int(cfg.get("thresholds.rescue_band", DEFAULT_RESCUE_BAND) or 0)
    max_age = float(cfg.get("limits.max_post_age_hours", DEFAULT_MAX_AGE_HOURS) or 0)
    backlog = float(cfg.get("limits.new_company_backlog_days", DEFAULT_BACKLOG_DAYS) or 0) * 24
    fresh = new_companies(conn) if max_age and backlog > max_age else set()
    stats["too_old"] = 0
    evergreen = evergreen_companies(cfg)
    stats["reconsidered"] = reconsider_discarded(conn, profile, min_score, max_age, fresh, backlog, evergreen)
    stats["qualified"] += stats["reconsidered"]["threshold"]
    p_hash = profile_hash(profile)
    llm_ok = llm is not None and llm.available()
    budget_hit = False

    jobs = [dict(r) for r in conn.execute("SELECT * FROM jobs WHERE state = 'new' ORDER BY id")]
    for job in jobs:
        if not within_age(job, max_age, fresh, backlog, evergreen):
            # Se descarta antes de las reglas y del LLM: no se gasta nada en avisos viejos.
            transition(conn, job["id"], "discarded", f"aviso publicado hace más de {max_age:g} hs")
            stats["too_old"] += 1
            key = f"más de {max_age:g} hs"
            stats["discard_reasons"][key] = stats["discard_reasons"].get(key, 0) + 1
            continue
        extra = loads(job["extra"], {})
        remote = None if job["remote"] is None else bool(job["remote"])
        rr = apply_rules(job["title"], job["location"] or "", remote, job["description"] or "", extra, job["primary_source"] or "")
        if rr.decision == "discard":
            transition(conn, job["id"], "discarded", rr.reason)
            stats["rules_discarded"] += 1
            key = rr.reason.split(" (")[0]
            stats["discard_reasons"][key] = stats["discard_reasons"].get(key, 0) + 1
            continue
        _add_flags(conn, job["id"], rr.flags)
        conn.commit()

        got = _ensure_description(conn, http, job, extra)
        if got == "give_up":
            transition(conn, job["id"], "discarded", "sin descripción: no pude leer el aviso completo")
            stats["no_description"] += 1
            continue
        if got == "retry":
            stats["no_description"] += 1
            reason = "sin descripción: se reintenta en la próxima corrida"
            if job["state_reason"] != reason:
                conn.execute("UPDATE jobs SET state_reason = ? WHERE id = ?", (reason, job["id"]))
                conn.commit()
            continue
        if extra.get("full_description"):
            # Con el texto completo las reglas pueden ver cosas nuevas (p. ej. "solo EE. UU.").
            rr = apply_rules(job["title"], job["location"] or "", remote, job["description"] or "", extra, job["primary_source"] or "")
            if rr.decision == "discard":
                transition(conn, job["id"], "discarded", rr.reason)
                stats["rules_discarded"] += 1
                continue

        if not llm_ok or budget_hit:
            stats["pending_llm"] += 1
            if job["state_reason"] != "pendiente de LLM":
                conn.execute("UPDATE jobs SET state_reason = 'pendiente de LLM' WHERE id = ?", (job["id"],))
                conn.commit()
            continue

        try:
            if rr.decision == "ambiguous":
                el = classify_eligibility(llm, job)
                extra["eligibility_llm"] = el
                conn.execute("UPDATE jobs SET extra = ? WHERE id = ?", (dumps(extra), job["id"]))
                if not el["eligible"]:
                    transition(conn, job["id"], "discarded", f"no elegible: ubicación (LLM: {el['reason']})")
                    stats["rules_discarded"] += 1
                    continue
            # Elegible por ubicación: si la empresa no está en el registro, se busca el aviso en su portal.
            job["extra"] = dumps(extra)      # lo que esta corrida ya anotó (texto completo, elegibilidad)
            problem, added = register_from_board(conn, http, job)
            stats["auto_companies"] += int(added)
            if problem:
                transition(conn, job["id"], "discarded", problem[:300])
                stats["rules_discarded"] += 1
                continue
            extra = loads(job["extra"], {})
            sc = score_job(llm, profile, job)
            model = llm.small
            first = sc["score"]
            if ((review_band and min_score <= first < min_score + review_band)
                    or (rescue_band and min_score - rescue_band <= first < min_score)):
                # Cerca del umbral, de cualquiera de los dos lados, decide un modelo mejor. Arriba: preparar cuesta
                # ~USD 0.30 y una segunda opinión ~USD 0.02. Abajo: el modelo chico no descarta solo un aviso dudoso.
                sc = score_job(llm, profile, job, tier="medium")
                model = llm.medium
                sc["justification"] = f"{sc['justification']} [segunda opinión: {sc['score']}; el modelo chico le dio {first}]"
                stats["reviewed"] += 1
                stats["review_dropped"] += int(first >= min_score > sc["score"])
                stats["review_rescued"] += int(first < min_score <= sc["score"])
        except BudgetExceeded:
            budget_hit = True
            stats["pending_llm"] += 1
            continue
        except (LLMRefusal, LLMUnavailable, ValueError) as e:
            stats["llm_errors"] += 1
            conn.execute("UPDATE jobs SET state_reason = ? WHERE id = ?", (f"error LLM: {e}"[:300], job["id"]))
            conn.commit()
            continue

        conn.execute(
            """INSERT OR REPLACE INTO scores(job_id, score, justification, matches, gaps, model, at, profile_hash, desc_hash)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (job["id"], sc["score"], sc["justification"], dumps(sc["matches"]), dumps(sc["gaps"]), model, now_iso(),
             p_hash, desc_hash(job["description"])),
        )
        stats["scored"] += 1
        comp_seg, comp_status = _company_segment(conn, job["company_norm"])
        segment = assign_segment(comp_seg if comp_status == "active" else None, job["title"], job["description"] or "", job["primary_source"] or "", extra)
        if segment == 0 and sc.get("segment"):
            segment = int(sc["segment"])
        conn.execute("UPDATE jobs SET segment = ? WHERE id = ?", (segment, job["id"]))
        if not sc.get("seniority_ok", True):
            _add_flags(conn, job["id"], ["seniority dudosa"])

        if sc["score"] >= min_score:
            transition(conn, job["id"], "qualified", f"puntaje {sc['score']}")
            stats["qualified"] += 1
            if job["primary_source"] in PROPOSABLE_SOURCES and comp_status in (None, "unlisted"):
                if propose_company(conn, job["company"], segment, job["primary_source"], note=f"{job['title']} ({sc['score']})"):
                    stats["proposed_companies"] += 1
        else:
            transition(conn, job["id"], "discarded", f"puntaje {sc['score']} bajo umbral {min_score}")
            stats["below_threshold"] += 1
        conn.commit()
    stats["llm_available"] = llm_ok
    stats["budget_hit"] = budget_hit
    return stats

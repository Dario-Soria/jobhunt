"""Orquesta la calificación: reglas -> LLM (elegibilidad ambigua + puntaje) -> segmento."""
from __future__ import annotations

import sqlite3

from jobhunt.config import Config
from jobhunt.db import dumps, loads, now_iso
from jobhunt.discovery import propose_company
from jobhunt.llm import LLM, BudgetExceeded, LLMRefusal, LLMUnavailable
from jobhunt.profile import Profile
from jobhunt.qualify.rules import apply_rules
from jobhunt.qualify.scoring import classify_eligibility, score_job
from jobhunt.qualify.segments import assign_segment
from jobhunt.state import transition

PROPOSABLE_SOURCES = {"hn", "yc", "getro"}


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
        rr = apply_rules(job["title"], job["location"] or "", remote, job["description"] or "",
                         loads(job["extra"], {}), job["primary_source"] or "")
        if rr.decision == "discard":
            transition(conn, job["id"], "discarded", f"{rr.reason} [revisión de calificados]")
            n += 1
    return n


def qualify_new_jobs(conn: sqlite3.Connection, cfg: Config, profile: Profile, llm: LLM | None) -> dict:
    stats = {"rules_discarded": 0, "pending_llm": 0, "scored": 0, "qualified": 0, "below_threshold": 0,
             "proposed_companies": 0, "llm_errors": 0, "discard_reasons": {}}
    stats["rechecked_discarded"] = recheck_qualified(conn)
    min_score = int(cfg.get("thresholds.min_score", 75))
    llm_ok = llm is not None and llm.available()
    budget_hit = False

    jobs = [dict(r) for r in conn.execute("SELECT * FROM jobs WHERE state = 'new' ORDER BY id")]
    for job in jobs:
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
            sc = score_job(llm, profile, job)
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
            "INSERT OR REPLACE INTO scores(job_id, score, justification, matches, gaps, model, at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (job["id"], sc["score"], sc["justification"], dumps(sc["matches"]), dumps(sc["gaps"]), llm.small, now_iso()),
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
            if job["primary_source"] in PROPOSABLE_SOURCES and comp_status is None:
                if propose_company(conn, job["company"], segment, job["primary_source"], note=f"{job['title']} ({sc['score']})"):
                    stats["proposed_companies"] += 1
        else:
            transition(conn, job["id"], "discarded", f"puntaje {sc['score']} bajo umbral {min_score}")
            stats["below_threshold"] += 1
        conn.commit()
    stats["llm_available"] = llm_ok
    stats["budget_hit"] = budget_hit
    return stats

"""Umbral 70, título que no descarta, WWR 'Anywhere', texto completo antes de puntuar y revisión de descartados."""
import json
import sqlite3

from jobhunt.db import connect, dumps, loads
from jobhunt.discovery import start_run, upsert_job
from jobhunt.http import Http
from jobhunt.llm import LLM
from jobhunt.models import RawJob
from jobhunt.qualify.pipeline import desc_hash, profile_hash, qualify_new_jobs
from jobhunt.qualify.rules import apply_rules
from jobhunt.state import transition
from tests.conftest import FakeClaude, default_responder, make_transport

LONG = "We build AI agents for customer support teams. " * 20


def _add(conn, **kw):
    base = dict(source="ashby", source_id=kw.pop("sid", "1"), company="Vapi", title="Solutions Engineer",
                location="Remote - LATAM", remote=True, description=LONG)
    base.update(kw)
    return upsert_job(conn, RawJob(**base), start_run(conn))[0]


def _scorer(score):
    return FakeClaude(lambda s, p, k: {**default_responder(s, p, k), "score": score} if "recruiter" in s.lower()
                      else default_responder(s, p, k))


def _state(conn, jid):
    return conn.execute("SELECT state, state_reason FROM jobs WHERE id = ?", (jid,)).fetchone()


# ------------------------------------------------------------------ reglas

def test_unlisted_title_goes_to_scoring_when_location_fits():
    r = apply_rules("Tech Product Owner | Inteligencia Artificial", "Remote - LATAM", True, "", {}, "greenhouse")
    assert r.decision == "pass" and "título fuera de la lista" in r.flags
    # Las exclusiones claras siguen: junior y funciones que no son las del candidato.
    assert apply_rules("Account Executive", "Remote - LATAM", True, "", {}, "ashby").reason == "rol"
    assert apply_rules("Associate Forward Deployed Engineer", "Remote - LATAM", True, "", {}, "ashby").reason == "seniority"
    # Y la ubicación sigue mandando.
    assert apply_rules("AI Enablement Lead", "San Francisco, CA", False, "", {}, "greenhouse").decision == "discard"


def test_wwr_anywhere_is_not_trusted():
    r = apply_rules("Forward Deployed Engineer", "Anywhere in the World", True,
                    "Headquarters: Remote - Massachusetts, USA. We build agents.", {}, "weworkremotely")
    assert r.decision == "ambiguous"
    r = apply_rules("Forward Deployed Engineer", "Anywhere in the World", True, "We hire across Latin America.", {}, "weworkremotely")
    assert r.decision == "pass"
    # En otras fuentes "Anywhere" sigue valiendo.
    assert apply_rules("Forward Deployed Engineer", "Anywhere", True, "", {}, "remoteok").decision == "pass"


# ------------------------------------------------------------------ umbral

def test_default_threshold_is_70(cfg, conn, profile):
    cfg.raw.setdefault("thresholds", {}).pop("min_score", None)
    jid = _add(conn)
    qualify_new_jobs(conn, cfg, profile, LLM(cfg, conn, client=_scorer(72)))
    assert _state(conn, jid)["state"] == "qualified"


def test_lower_threshold_requalifies_without_llm(cfg, conn, profile):
    cfg.raw.setdefault("thresholds", {})["min_score"] = 75
    jid = _add(conn)
    qualify_new_jobs(conn, cfg, profile, LLM(cfg, conn, client=_scorer(72)))
    assert _state(conn, jid)["state"] == "discarded"
    cfg.raw["thresholds"]["min_score"] = 70
    claude = _scorer(72)
    stats = qualify_new_jobs(conn, cfg, profile, LLM(cfg, conn, client=claude))
    assert _state(conn, jid)["state"] == "qualified"
    assert stats["reconsidered"]["threshold"] == 1 and claude.calls == []


# ------------------------------------------------------------------ repuntuar

def test_scoring_criteria_change_rescores(cfg, conn, profile, monkeypatch):
    """El puntaje guarda con qué criterio se hizo: si el criterio cambia, lo descartado por puntaje se puntúa otra vez."""
    jid = _add(conn)
    qualify_new_jobs(conn, cfg, profile, LLM(cfg, conn, client=_scorer(50)))
    assert _state(conn, jid)["state"] == "discarded"
    monkeypatch.setattr("jobhunt.qualify.pipeline.SCORE_SYSTEM", "You are a precise technical recruiter. Score with new criteria.")
    stats = qualify_new_jobs(conn, cfg, profile, LLM(cfg, conn, client=_scorer(80)))
    assert stats["reconsidered"]["rescore_profile"] == 1 and _state(conn, jid)["state"] == "qualified"
    reasons = [r[0] for r in conn.execute("SELECT reason FROM job_events WHERE job_id = ? AND to_state = 'new'", (jid,))]
    assert any("criterio de puntaje" in (x or "") for x in reasons)
    # Con el mismo criterio no se vuelve a gastar.
    claude = _scorer(80)
    qualify_new_jobs(conn, cfg, profile, LLM(cfg, conn, client=claude))
    assert claude.calls == []


def test_profile_change_rescores(cfg, conn, profile):
    jid = _add(conn)
    qualify_new_jobs(conn, cfg, profile, LLM(cfg, conn, client=_scorer(60)))
    assert _state(conn, jid)["state"] == "discarded"
    # Sin cambios no se vuelve a gastar.
    claude = _scorer(60)
    qualify_new_jobs(conn, cfg, profile, LLM(cfg, conn, client=claude))
    assert claude.calls == []
    profile.skills.append("RAG with LangChain")
    stats = qualify_new_jobs(conn, cfg, profile, LLM(cfg, conn, client=_scorer(80)))
    assert stats["reconsidered"]["rescore_profile"] == 1
    assert _state(conn, jid)["state"] == "qualified"
    row = conn.execute("SELECT score, profile_hash FROM scores WHERE job_id = ?", (jid,)).fetchone()
    assert row["score"] == 80 and row["profile_hash"] == profile_hash(profile)


def test_changed_posting_rescores(cfg, conn, profile):
    jid = _add(conn)
    qualify_new_jobs(conn, cfg, profile, LLM(cfg, conn, client=_scorer(60)))
    _add(conn, description=LONG + " Now hiring in Argentina, with Python and voice agents.")
    stats = qualify_new_jobs(conn, cfg, profile, LLM(cfg, conn, client=_scorer(78)))
    assert stats["reconsidered"]["rescore_description"] == 1
    assert _state(conn, jid)["state"] == "qualified"


def test_rule_discards_are_reviewed_but_llm_discards_are_not(cfg, conn, profile):
    a = _add(conn, sid="a", title="AI Enablement Lead")
    b = _add(conn, sid="b", title="GTM AI Systems", location="Remote")
    transition(conn, a, "discarded", "rol")                                         # regla vieja de título
    transition(conn, b, "discarded", "no elegible: ubicación (LLM: solo EE. UU.)")  # lo decidió el LLM
    stats = qualify_new_jobs(conn, cfg, profile, LLM(cfg, conn, client=_scorer(72)))
    assert stats["reconsidered"]["rules"] == 1
    assert _state(conn, a)["state"] == "qualified"
    assert _state(conn, b)["state"] == "discarded"


def test_old_discards_not_seen_lately_are_left_alone(cfg, conn, profile):
    a = _add(conn, title="AI Enablement Lead")
    transition(conn, a, "discarded", "rol")
    conn.execute("UPDATE jobs SET last_seen = '2026-01-01T00:00:00+00:00' WHERE id = ?", (a,))
    stats = qualify_new_jobs(conn, cfg, profile, LLM(cfg, conn, client=_scorer(72)))
    assert stats["reconsidered"]["rules"] == 0 and _state(conn, a)["state"] == "discarded"


# ------------------------------------------------------------------ texto completo

GH_JOB = json.dumps({"id": 123, "title": "Forward Deployed Engineer", "content": "&lt;p&gt;" + LONG + "&lt;/p&gt;"})


def _getro(conn, url, sid="g1"):
    return _add(conn, sid=sid, source="getro", company="Rwazi", title="Forward Deployed Engineer",
                location="Remote", description="", url=url, apply_url=url)


def test_empty_description_is_fetched_before_scoring(cfg, conn, profile):
    http = Http(transport=make_transport({"boards-api.greenhouse.io/v1/boards/rwazi/jobs/123": (200, GH_JOB, "application/json")}))
    jid = _getro(conn, "https://job-boards.greenhouse.io/rwazi/jobs/123")
    claude = _scorer(80)
    qualify_new_jobs(conn, cfg, profile, LLM(cfg, conn, client=claude), http)
    row = conn.execute("SELECT state, description, extra FROM jobs WHERE id = ?", (jid,)).fetchone()
    assert row["state"] == "qualified" and "customer support" in row["description"]
    assert loads(row["extra"])["full_description"] is True
    score_prompt = [c for c in claude.calls if "recruiter. score" in c["system"].lower()][0]["messages"][0]["content"]
    assert "customer support" in score_prompt
    # La próxima corrida no pisa el texto completo con la descripción vacía de Getro.
    _getro(conn, "https://job-boards.greenhouse.io/rwazi/jobs/123")
    assert "customer support" in conn.execute("SELECT description FROM jobs WHERE id = ?", (jid,)).fetchone()[0]


def test_job_page_json_ld_is_used(cfg, conn, profile):
    page = ('<html><head><script type="application/ld+json">'
            + json.dumps({"@type": "JobPosting", "description": "<p>" + LONG + "</p>"}) + "</script></head><body>menu</body></html>")
    http = Http(transport=make_transport({"acme.teamtailor.com": (200, page, "text/html")}))
    jid = _getro(conn, "https://acme.teamtailor.com/jobs/1-fde")
    qualify_new_jobs(conn, cfg, profile, LLM(cfg, conn, client=_scorer(80)), http)
    assert "customer support" in conn.execute("SELECT description FROM jobs WHERE id = ?", (jid,)).fetchone()[0]


def test_unreadable_posting_is_not_scored_and_gives_up_after_three_runs(cfg, conn, profile):
    http = Http(transport=make_transport({"acme.example": (404, "not found", "text/html")}))
    jid = _getro(conn, "https://acme.example/jobs/1")
    claude = _scorer(80)
    for _ in range(2):
        stats = qualify_new_jobs(conn, cfg, profile, LLM(cfg, conn, client=claude), http)
        assert stats["no_description"] == 1
        assert _state(conn, jid)["state"] == "new"
    qualify_new_jobs(conn, cfg, profile, LLM(cfg, conn, client=claude), http)
    st = _state(conn, jid)
    assert st["state"] == "discarded" and st["state_reason"].startswith("sin descripción")
    assert not [c for c in claude.calls if "recruiter. score" in c["system"].lower()]


def test_full_text_can_reveal_location_restriction(cfg, conn, profile):
    body = json.dumps({"id": 123, "content": LONG + " This role is US-only."})
    http = Http(transport=make_transport({"boards-api.greenhouse.io/v1/boards/rwazi/jobs/123": (200, body, "application/json")}))
    jid = _getro(conn, "https://job-boards.greenhouse.io/rwazi/jobs/123")
    claude = _scorer(80)
    qualify_new_jobs(conn, cfg, profile, LLM(cfg, conn, client=claude), http)
    assert _state(conn, jid)["state"] == "discarded" and claude.calls == []


# ------------------------------------------------------------------ base existente

def test_old_scores_table_gets_hash_columns(tmp_path):
    path = tmp_path / "old.db"
    raw = sqlite3.connect(path)
    raw.execute("CREATE TABLE scores (job_id INTEGER PRIMARY KEY, score INTEGER NOT NULL, justification TEXT, "
                "matches TEXT, gaps TEXT, model TEXT, at TEXT NOT NULL)")
    raw.execute("INSERT INTO scores VALUES (1, 72, 'x', '[]', '[]', 'm', '2026-12-01')")
    raw.commit()
    raw.close()
    conn = connect(path)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(scores)")}
    assert {"profile_hash", "desc_hash"} <= cols
    assert conn.execute("SELECT profile_hash FROM scores").fetchone()[0] is None
    assert desc_hash("A  b\n") == desc_hash("a b")
    assert dumps({"a": 1})

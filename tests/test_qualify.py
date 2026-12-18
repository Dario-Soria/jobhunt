"""Grupo 4: calificación (spec job-qualification)."""
import pytest

from jobhunt.db import loads
from jobhunt.discovery import start_run, upsert_job
from jobhunt.llm import LLM, BudgetExceeded
from jobhunt.models import RawJob
from jobhunt.qualify.pipeline import qualify_new_jobs
from jobhunt.qualify.rules import apply_rules, requires_degree
from jobhunt.qualify.segments import assign_segment
from tests.conftest import FakeClaude, default_responder


@pytest.mark.parametrize("title,location,remote,desc,extra,source,decision,reason", [
    ("Solutions Engineer", "Remote (US only)", True, "", {}, "ashby", "discard", "no elegible"),
    ("Solutions Engineer", "Remote", True, "Must be authorized to work in the United States.", {}, "greenhouse", "discard", "no elegible"),
    ("Forward Deployed Engineer", "Remote - LATAM", True, "", {}, "ashby", "pass", ""),
    ("Forward Deployed Engineer - Argentina", "Argentina", None, "", {}, "ashby", "pass", ""),
    ("Sales Engineer", "Remote", True, "We are a distributed team.", {}, "greenhouse", "ambiguous", ""),
    ("Sales Engineer", "Mexico City", False, "", {}, "ashby", "ambiguous", ""),
    ("Forward Deployed Engineer", "Seoul, South Korea", True, "global company", {}, "ashby", "discard", "no elegible"),
    ("Solutions Engineer", "San Francisco, CA", False, "", {}, "greenhouse", "discard", "no elegible"),
    ("Junior Solutions Engineer", "Remote - LATAM", True, "", {}, "ashby", "discard", "seniority"),
    ("Technical Recruiter (FDE), LATAM", "Argentina", None, "", {}, "ashby", "discard", "rol"),
    ("Account Executive", "Remote - LATAM", True, "", {}, "ashby", "discard", "rol"),
    ("Implementation Engineer, Conversational AI", "Remote, Global", True, "", {}, "ashby", "pass", ""),
    ("Solutions Engineer", "Anywhere", True, "", {"location_restrictions": ["United States"], "timezone_restrictions": []}, "himalayas", "discard", "no elegible"),
    ("Solutions Engineer", "Anywhere", True, "", {"location_restrictions": ["Argentina", "Brazil"], "timezone_restrictions": [-3]}, "himalayas", "pass", ""),
    # Aviso de WWR con país cargado: la región genérica no lo hace global.
    ("Sales Engineer - SoCal", "United States of America", True, "", {"region": "Anywhere in the World"}, "weworkremotely", "discard", "no elegible"),
    # Sin país en el feed, pero la descripción trae la línea de ubicación del ATS.
    ("Enterprise Sales Engineer", "Anywhere in the World", True, "Location: Illinois, USA, Remote; Minnesota, USA, Remote",
     {}, "weworkremotely", "discard", "Estados Unidos"),
    ("Forward Deployed Engineer", "Anywhere in the World", True, "Remote, California, United States, AMER", {}, "weworkremotely", "discard", "Estados Unidos"),
    # Caso Tebra (10/12/2026): guion en vez de coma.
    ("AI Senior Forward Deployed Engineer", "Anywhere in the World", True, "Locations: United States - Remote", {}, "weworkremotely", "discard", "Estados Unidos"),
    ("Forward Deployed Engineer", "Anywhere in the World", True, "Location: United States - Remote or Argentina - Remote", {}, "weworkremotely", "pass", ""),
    ("Forward Deployed Engineer", "Anywhere in the World", True, "Remote, New York, United States; Remote, Buenos Aires, Argentina",
     {}, "weworkremotely", "pass", ""),
])
def test_rules_table(title, location, remote, desc, extra, source, decision, reason):
    r = apply_rules(title, location, remote, desc, extra, source)
    assert r.decision == decision, r
    assert reason in r.reason


def test_adjacent_role_is_flagged():
    r = apply_rules("Implementation Engineer, Conversational AI", "Remote, Global", True, "", {}, "ashby")
    assert "rol adyacente" in r.flags


def test_degree_flag_without_discarding():
    assert requires_degree("Requirements: Bachelor's degree in Computer Science required.")
    assert not requires_degree("Bachelor's degree in Computer Science or equivalent practical experience.")
    r = apply_rules("Solutions Engineer", "Remote - LATAM", True, "Bachelor's degree is required.", {}, "ashby")
    assert r.decision == "pass" and "requiere título" in r.flags


@pytest.mark.parametrize("company_seg,title,desc,source,extra,expected", [
    (None, "Solutions Engineer", "Build AI agents for customer support teams.", "ashby", {}, 1),
    (None, "Solutions Engineer", "Our voice AI platform powers phone agents.", "ashby", {}, 2),
    (None, "Solutions Engineer", "Agentic automation and workflow automation platform.", "greenhouse", {}, 3),
    (None, "Founding Solutions Engineer", "Seed-stage startup.", "yc", {}, 4),
    (None, "Solutions Engineer (Contract)", "Data platform.", "getonbrd", {"employment_type": "Contract"}, 5),
    (0, "Solutions Engineer", "Database company.", "ashby", {}, 0),
    (2, "Solutions Engineer", "Customer support AI agents.", "ashby", {}, 1),
])
def test_segments(company_seg, title, desc, source, extra, expected):
    assert assign_segment(company_seg, title, desc, source, extra) == expected


def _add(conn, **kw):
    base = dict(source="ashby", source_id=kw.pop("sid", "1"), company="Vapi", title="Solutions Engineer",
                location="Remote - LATAM", remote=True, description="Build AI agents for customer support.")
    base.update(kw)
    return upsert_job(conn, RawJob(**base), start_run(conn))[0]


def test_qualify_scores_and_qualifies(cfg, conn, profile, fake_claude):
    jid = _add(conn)
    stats = qualify_new_jobs(conn, cfg, profile, LLM(cfg, conn, client=fake_claude))
    assert stats["qualified"] == 1
    row = conn.execute("SELECT j.state, j.segment, s.score, s.justification FROM jobs j JOIN scores s ON s.job_id = j.id WHERE j.id = ?", (jid,)).fetchone()
    assert row["state"] == "qualified" and row["score"] == 88 and row["justification"] and row["segment"] == 1


def test_below_threshold_is_discarded_without_materials(cfg, conn, profile):
    claude = FakeClaude(lambda s, p, k: {**default_responder(s, p, k), "score": 40} if "recruiter" in s.lower() else default_responder(s, p, k))
    jid = _add(conn)
    stats = qualify_new_jobs(conn, cfg, profile, LLM(cfg, conn, client=claude))
    assert stats["below_threshold"] == 1
    assert conn.execute("SELECT state FROM jobs WHERE id = ?", (jid,)).fetchone()["state"] == "discarded"
    assert conn.execute("SELECT COUNT(*) FROM materials").fetchone()[0] == 0


def test_ambiguous_location_uses_llm_with_justification(cfg, conn, profile):
    claude = FakeClaude(lambda s, p, k: {"eligible": False, "confidence": "high", "reason": "solo EE. UU."}
                        if "decide whether" in s.lower() else default_responder(s, p, k))
    jid = _add(conn, location="Remote", description="A distributed team.")
    qualify_new_jobs(conn, cfg, profile, LLM(cfg, conn, client=claude))
    row = conn.execute("SELECT state, state_reason, extra FROM jobs WHERE id = ?", (jid,)).fetchone()
    assert row["state"] == "discarded" and "LLM" in row["state_reason"]
    assert loads(row["extra"])["eligibility_llm"]["reason"] == "solo EE. UU."


def test_without_llm_jobs_stay_pending(cfg, conn, profile, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr("jobhunt.llm.credentials_present", lambda: False)
    jid = _add(conn)
    stats = qualify_new_jobs(conn, cfg, profile, LLM(cfg, conn))
    assert stats["pending_llm"] == 1
    assert conn.execute("SELECT state FROM jobs WHERE id = ?", (jid,)).fetchone()["state"] == "new"


def test_llm_cost_is_recorded_and_budget_enforced(cfg, conn, profile, fake_claude):
    from jobhunt.config import load_config

    tight = load_config(root=cfg.root, overrides={**cfg.raw, "llm": {**cfg.raw["llm"], "daily_budget_usd": 0.0003}})
    llm = LLM(tight, conn, client=fake_claude)
    _add(conn, sid="1")
    _add(conn, sid="2", title="Forward Deployed Engineer")
    _add(conn, sid="3", title="Sales Engineer")
    stats = qualify_new_jobs(conn, tight, profile, llm)
    cost = conn.execute("SELECT SUM(cost_usd) FROM llm_costs").fetchone()[0]
    assert cost > 0  # 1000 in + 200 out de haiku = 0.0002 por llamada
    assert stats["budget_hit"] and stats["pending_llm"] >= 1
    with pytest.raises(BudgetExceeded):
        llm.json("small", "s", "p", {"type": "object", "properties": {}, "required": [], "additionalProperties": False}, "x")


def test_large_model_uses_server_side_fallback(cfg, conn, fake_claude):
    llm = LLM(cfg, conn, client=fake_claude)
    llm.json("large", "You are a strict reviewer", "x", {"type": "object"}, "judge_x")
    call = fake_claude.calls[-1]
    assert call["model"] == "claude-opus-5-5" and call["fallbacks"] == "default"
    assert call["output_config"]["format"]["type"] == "json_schema"


def test_company_from_hn_is_proposed(cfg, conn, profile, fake_claude):
    _add(conn, source="hn", company="Acme Voice", title="Forward Deployed Engineer", location="REMOTE (Americas)",
         extra={"header": "Acme Voice | FDE | REMOTE (Americas)"})
    stats = qualify_new_jobs(conn, cfg, profile, LLM(cfg, conn, client=fake_claude))
    assert stats["proposed_companies"] == 1
    assert conn.execute("SELECT status FROM companies WHERE norm_name = 'acme voice'").fetchone()["status"] == "proposed"


# Casos reales del 18/12/2026: avisos solo para EE. UU./Canadá que pasaban como "global" sin pasar por el LLM.
@pytest.mark.parametrize("location,desc,source,expected", [
    ("Anywhere, US", "", "greenhouse", "ambiguous"),
    ("Global (USA)", "", "greenhouse", "ambiguous"),
    ("Anywhere (United States)", "", "ashby", "ambiguous"),
    ("Americas / EMEA (United States)", "", "ashby", "ambiguous"),
    ("Remote, AMER", "", "ashby", "ambiguous"),
    ("Home Based - Americas", "", "greenhouse", "ambiguous"),
    # Caso Netomi: "Remote" y la palabra "global" en el texto no alcanzan para darlo por elegible.
    ("Remote", "Netomi is a global leader in agentic AI for customer experience.", "lever", "ambiguous"),
    # Lo que sí sigue pasando directo.
    ("Remote, Global", "", "ashby", "eligible"),
    ("Home based - Worldwide", "", "greenhouse", "eligible"),
    ("LATAM (Remote), US (Remote)", "", "greenhouse", "eligible"),
    ("REMOTE (Worldwide: US / Canada / Europe / UK / LATAM)", "", "hn", "eligible"),
    ("Argentina", "", "ashby", "eligible"),
])
def test_geo_us_canada_needs_llm(location, desc, source, expected):
    from jobhunt.qualify.rules import geo_check
    assert geo_check(location, True, desc, {}, source)[0] == expected


def test_recheck_sends_unconfirmed_qualified_back_to_llm(cfg, conn, profile, fake_claude):
    jid = _add(conn, source="greenhouse", company="Acme", title="Solutions Engineer", location="Anywhere, US")
    conn.execute("UPDATE jobs SET state = 'qualified' WHERE id = ?", (jid,))
    conn.commit()
    from jobhunt.qualify.pipeline import recheck_qualified
    assert recheck_qualified(conn) == 1
    assert conn.execute("SELECT state FROM jobs WHERE id = ?", (jid,)).fetchone()["state"] == "new"


def test_old_posts_are_discarded_without_llm(cfg, conn, profile, fake_claude):
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    old = _add(conn, sid="old", posted_at=(now - timedelta(hours=30)).isoformat())
    fresh = _add(conn, sid="fresh", company="Retell", url="u-fresh", posted_at=(now - timedelta(hours=3)).isoformat())
    stats = qualify_new_jobs(conn, cfg, profile, LLM(cfg, conn, client=fake_claude))
    assert stats["too_old"] == 1 and stats["scored"] == 1
    states = {r["id"]: (r["state"], r["state_reason"]) for r in conn.execute("SELECT id, state, state_reason FROM jobs")}
    assert states[old][0] == "discarded" and "más de 24 hs" in states[old][1]
    assert states[fresh][0] == "qualified"
    assert conn.execute("SELECT COUNT(*) FROM llm_costs").fetchone()[0] == 1   # solo se puntuó el reciente


def test_post_age_falls_back_to_first_seen_and_handles_formats():
    from datetime import datetime, timezone
    from jobhunt.qualify.pipeline import is_too_old, post_age_hours
    now = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)
    assert round(post_age_hours({"posted_at": "2026-12-19T09:00:00.000Z"}, now)) == 3
    assert round(post_age_hours({"posted_at": "2026-12-18T20:00:00-05:00"}, now)) == 11
    assert round(post_age_hours({"posted_at": "", "first_seen": "2026-12-18T10:00:00+00:00"}, now)) == 26   # YC sin fecha
    assert not is_too_old({"posted_at": "2026-12-18"}, 24, now)   # solo fecha: cuenta desde el final del día
    assert is_too_old({"posted_at": "2026-12-17"}, 24, now)
    assert not is_too_old({"posted_at": "2020-01-01T00:00:00+00:00"}, 0, now)   # 0 = sin límite

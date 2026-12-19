"""Grupo 7: preparación de materiales (spec application-preparation)."""
import json

from jobhunt.discovery import start_run, upsert_job
from jobhunt.llm import LLM
from jobhunt.models import RawJob
from jobhunt.prepare import cv as cvmod
from jobhunt.prepare.judge import Verdict, generate_with_judge
from jobhunt.prepare.pipeline import prepare_job
from jobhunt.state import transition
from tests.conftest import FakeClaude, default_responder


def _qualified_job(conn, **kw):
    base = dict(source="ashby", source_id="1", company="Vapi", title="Solutions Engineer", location="Remote - LATAM",
                remote=True, url="https://jobs.ashbyhq.com/vapi/1", apply_url="https://jobs.ashbyhq.com/vapi/1/application",
                ats="ashby", description="Voice AI platform. Build agents with customers.")
    base.update(kw)
    jid = upsert_job(conn, RawJob(**base), start_run(conn))[0]
    conn.execute("INSERT INTO scores(job_id, score, at) VALUES (?, 90, 'now')", (jid,))
    transition(conn, jid, "qualified", "puntaje 90")
    return dict(conn.execute("SELECT j.*, s.score FROM jobs j JOIN scores s ON s.job_id = j.id WHERE j.id = ?", (jid,)).fetchone())


def test_cv_copies_profile_facts_verbatim(profile):
    sel = {"headline": "H", "summary": "S", "experience_bullets": [{"experience_index": 0, "bullet_indices": [1, 99, 0]}],
           "project_order": [5, 0], "skills": ["Python", "Kubernetes", "voice ai"]}
    data = cvmod.build_cv_data(profile, sel)
    assert data["experience"][0]["bullets"][0] == profile.experience[0].bullets[1].text  # reordenado
    assert len(data["experience"]) == len(profile.experience)  # no se quita ningún empleo
    assert data["skills"] == ["Python", "Voice AI"]  # Kubernetes no está en el perfil: se descarta
    assert cvmod.unsupported_cv_facts(profile, data) == []


def test_cv_fact_check_detects_inventions(profile):
    data = cvmod.build_cv_data(profile, {"experience_bullets": [], "project_order": [], "skills": []})
    data["experience"][0]["bullets"].append("Grew revenue 300% at Google.")
    data["skills"].append("Rust")
    problems = cvmod.unsupported_cv_facts(profile, data)
    assert any("Grew revenue" in p for p in problems) and any("Rust" in p for p in problems)


def test_cv_pdf_is_generated(profile, tmp_path):
    data = cvmod.build_cv_data(profile, {"experience_bullets": [], "project_order": [], "skills": []})
    pdf = cvmod.render_pdf(cvmod.render_html(profile, data), tmp_path / "cv.pdf")
    assert pdf.exists() and pdf.read_bytes()[:4] == b"%PDF"


def test_judge_rejects_invented_claim_then_rewrites_once():
    drafts = iter(["I led a team of 500 at Google.", "I built support agents at DevRev."])
    verdicts = iter([Verdict(False, ["afirmación inventada"], ["led a team of 500 at Google"]), Verdict(True)])
    feedbacks = []

    def gen(feedback):
        feedbacks.append(feedback)
        return next(drafts)

    text, v, attempts = generate_with_judge(gen, lambda t: next(verdicts), "email")
    assert attempts == 2 and v.approved and text.startswith("I built")
    assert "Google" in feedbacks[1]  # el feedback del juez llega a la reescritura


def test_double_rejection_goes_to_manual_queue(cfg, conn, profile, http):
    def responder(system, prompt, kw):
        if "strict reviewer" in system.lower():
            return {"approved": False, "problems": ["inventa métricas"], "unsupported_claims": ["300%"]}
        return default_responder(system, prompt, kw)

    job = _qualified_job(conn)
    state = prepare_job(conn, cfg, profile, LLM(cfg, conn, client=FakeClaude(responder)), http, job)
    assert state == "manual"
    q = conn.execute("SELECT reason, details FROM manual_queue WHERE job_id = ?", (job["id"],)).fetchone()
    assert "juez" in q["reason"] and "300%" in q["details"]
    assert conn.execute("SELECT attempts FROM materials WHERE kind = 'cv'").fetchone()["attempts"] == 2


def test_prepare_produces_all_materials(cfg, conn, profile, http, tmp_path):
    from tests.test_profile import CSV
    from jobhunt.connections import import_connections

    p = tmp_path / "Connections.csv"
    p.write_text(CSV.replace("DevRev", "Vapi"), encoding="utf-8")
    import_connections(conn, p)
    job = _qualified_job(conn, extra={"emails": ["ana@vapi.ai"]})
    state = prepare_job(conn, cfg, profile, LLM(cfg, conn, client=FakeClaude(default_responder)), http, job)
    assert state == "prepared"
    kinds = {r["kind"]: dict(r) for r in conn.execute("SELECT * FROM materials WHERE job_id = ?", (job["id"],))}
    assert {"cv", "email", "linkedin_referral"} <= set(kinds)
    # Ashby no publica sus preguntas: no se escriben respuestas genéricas (las reales se responden al llenar el formulario).
    assert "answers" not in kinds
    assert kinds["cv"]["path"].endswith(".pdf") and kinds["cv"]["judge_ok"] == 1
    assert kinds["email"]["target"] == "ana@vapi.ai" and kinds["email"]["content"].startswith("Subject:")
    assert kinds["linkedin_referral"]["target"] == "Ana Pérez"


def test_answers_only_for_real_greenhouse_questions(cfg, conn, profile):
    from jobhunt.http import Http
    from tests.conftest import make_transport

    questions = {"questions": [
        {"label": "First Name", "required": True, "fields": [{"type": "input_text"}]},
        {"label": "Why do you want to work at Kore.ai?", "required": True, "fields": [{"type": "textarea"}]},
    ]}
    http = Http(transport=make_transport({"jobs/77?questions=true": (200, json.dumps(questions), "application/json")}))
    job = _qualified_job(conn, source="greenhouse", source_id="77", company="Kore.ai", ats="greenhouse",
                         url="https://boards.greenhouse.io/koreaiinc/jobs/77", apply_url="https://boards.greenhouse.io/koreaiinc/jobs/77",
                         extra={"board": "koreaiinc", "job_id": 77})
    claude = FakeClaude(default_responder)
    assert prepare_job(conn, cfg, profile, LLM(cfg, conn, client=claude), http, job) == "prepared"
    row = conn.execute("SELECT content FROM materials WHERE job_id = ? AND kind = 'answers'", (job["id"],)).fetchone()
    answers = json.loads(row["content"])
    assert [a["question"] for a in answers] == ["Why do you want to work at Kore.ai?"]
    http.close()


def test_old_qualified_posts_are_not_prepared(cfg, conn, profile, http):
    """Caso del 19/12/2026: avisos de hace meses (A.Team de 2024, N-iX de agosto) se prepararon con el modelo grande."""
    from jobhunt.prepare.pipeline import prepare_qualified

    old = _qualified_job(conn, posted_at="2024-06-16T18:08:52+00:00")
    claude = FakeClaude(default_responder)
    stats = prepare_qualified(conn, cfg, profile, LLM(cfg, conn, client=claude), http)
    assert stats["too_old"] == 1 and stats["prepared"] == 0 and not claude.calls
    row = conn.execute("SELECT state, state_reason FROM jobs WHERE id = ?", (old["id"],)).fetchone()
    assert row["state"] == "discarded" and "más de 14 días" in row["state_reason"]


def test_aggregator_job_placed_elsewhere_on_company_portal_is_discarded_before_preparing(cfg, conn, profile, http):
    """Caso Grafana (18/12/2026): el agregador dice "Anywhere"/LATAM, el portal real de la empresa otro país."""
    from jobhunt.prepare.pipeline import prepare_qualified

    job = _qualified_job(conn, source="weworkremotely", ats="weworkremotely", url="https://weworkremotely.com/x",
                         apply_url="https://weworkremotely.com/x")
    claude = FakeClaude(default_responder)
    stats = prepare_qualified(conn, cfg, profile, LLM(cfg, conn, client=claude), http)
    assert stats["discarded_location"] == 1 and not claude.calls
    row = conn.execute("SELECT state, state_reason FROM jobs WHERE id = ?", (job["id"],)).fetchone()
    assert row["state"] == "discarded" and "portal de la empresa" in row["state_reason"] and "San Francisco" in row["state_reason"]


def test_company_in_cooldown_is_not_prepared(cfg, conn, profile, http):
    """Caso Niuro/Nortal (18/12/2026): con envío reciente a la empresa, no se gasta en preparar otro aviso suyo."""
    from jobhunt.db import now_iso
    from jobhunt.prepare.pipeline import prepare_qualified

    job = _qualified_job(conn)
    other = upsert_job(conn, RawJob(source="ashby", source_id="2", company="Vapi", title="AI Engineer", location="Remote",
                                    remote=True, description="x"), start_run(conn))[0]
    conn.execute("INSERT INTO deliveries(job_id, company_norm, channel, status, at) VALUES (?, ?, 'ats', 'sent', ?)",
                 (other, job["company_norm"], now_iso()))
    claude = FakeClaude(default_responder)
    stats = prepare_qualified(conn, cfg, profile, LLM(cfg, conn, client=claude), http)
    assert stats["waiting_cooldown"] == 1 and stats["prepared"] == 0 and claude.calls == []
    assert conn.execute("SELECT state FROM jobs WHERE id = ?", (job["id"],)).fetchone()["state"] == "qualified"

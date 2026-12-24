import json
"""Grupo 8: envío con barandas (spec outreach-delivery)."""
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

from jobhunt.config import load_config
from jobhunt.db import loads, now_iso
from jobhunt.deliver import gate
from jobhunt.deliver.ats_forms import plan_fields, scan, submit_and_confirm
from jobhunt.deliver.email_send import record_delivery, send_email
from jobhunt.deliver.pipeline import deliver_prepared
from jobhunt.discovery import start_run, upsert_job
from jobhunt.models import RawJob
from jobhunt.state import transition
from tests.conftest import FIXTURES, FakeFiller, FakeMailer
from jobhunt.prepare.cv import FORMAT as _CV_FORMAT

CURRENT_CV = json.dumps({"format": _CV_FORMAT})  # sigue al generador al subir FORMAT


def _job(conn, sid="1", company="Vapi", **kw):
    base = dict(source="ashby", source_id=sid, company=company, title="Solutions Engineer", ats="ashby",
                apply_url=f"https://jobs.ashbyhq.com/x/{sid}/application", url=f"https://jobs.ashbyhq.com/x/{sid}")
    base.update(kw)
    jid = upsert_job(conn, RawJob(**base), start_run(conn))[0]
    conn.execute("INSERT OR REPLACE INTO scores(job_id, score, at) VALUES (?, 90, 'now')", (jid,))
    conn.commit()
    return dict(conn.execute("SELECT j.*, s.score FROM jobs j JOIN scores s ON s.job_id = j.id WHERE j.id = ?", (jid,)).fetchone())


def _cfg(cfg, **over):
    raw = {**cfg.raw}
    for k, v in over.items():
        raw[k] = {**raw.get(k, {}), **v} if isinstance(v, dict) else v
    return load_config(root=cfg.root, overrides=raw)


# ------------------------------------------------------------------ gate: una prueba por baranda

def test_gate_allows_and_reports_shadow(cfg, conn):
    g = gate.check(conn, cfg, _job(conn), "ats", score=90, judge_ok=True)
    assert g.allowed and g.shadow


def test_gate_stop_file(cfg, conn):
    cfg.path("stop_file").write_text("STOP")
    assert gate.check(conn, cfg, _job(conn), "ats", score=90, judge_ok=True).code == "stop"


def test_gate_score_threshold(cfg, conn):
    assert gate.check(conn, cfg, _job(conn), "ats", score=60, judge_ok=True).code == "score"


def test_gate_judge(cfg, conn):
    assert gate.check(conn, cfg, _job(conn), "email", score=90, judge_ok=False, recipient_status="published").code == "judge"


def test_gate_daily_cap(cfg, conn):
    c = _cfg(cfg, limits={"applications_per_day": 2})
    for i in range(2):
        j = _job(conn, sid=f"c{i}", company=f"Co{i}")
        record_delivery(conn, j, "ats", "shadow")
    assert gate.check(conn, c, _job(conn, sid="z", company="Other"), "ats", score=90, judge_ok=True).code == "cap"


def test_gate_company_cooldown_but_same_opportunity_allowed(cfg, conn):
    first = _job(conn, sid="1")
    record_delivery(conn, first, "ats", "sent")
    second = _job(conn, sid="2", title="Forward Deployed Engineer")
    assert gate.check(conn, cfg, second, "ats", score=90, judge_ok=True).code == "cooldown"
    # Email de la MISMA oportunidad: no cuenta como segundo contacto.
    assert gate.check(conn, cfg, first, "email", score=90, judge_ok=True, recipient_status="published").allowed


def test_gate_cooldown_expires(cfg, conn):
    first = _job(conn, sid="1")
    old = (datetime.now(timezone.utc) - timedelta(days=31)).isoformat()
    conn.execute("INSERT INTO deliveries(job_id, company_norm, channel, status, at) VALUES (?, ?, 'ats', 'sent', ?)",
                 (first["id"], first["company_norm"], old))
    second = _job(conn, sid="2", title="Forward Deployed Engineer")
    assert gate.check(conn, cfg, second, "ats", score=90, judge_ok=True).allowed


def test_gate_unverified_recipient(cfg, conn):
    assert gate.check(conn, cfg, _job(conn), "email", score=90, judge_ok=True, recipient_status="unverified").code == "recipient"


# ------------------------------------------------------------------ formularios reales grabados (sin enviar)

@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as pw:
        b = pw.chromium.launch(headless=True)
        yield b
        b.close()


def _load(browser, name):
    page = browser.new_page()
    page.route("**/*", lambda r: r.abort())  # sin red: sólo el HTML grabado
    page.set_content((FIXTURES / "forms" / f"{name}.html").read_text(encoding="utf-8"))
    return page


@pytest.mark.parametrize("ats,must_fill,sensitive", [
    ("greenhouse", {"First Name": "Jane", "Country": "Argentina", "Have you previously worked for Fin (formerly Intercom) or Salesforce?": "No"},
     "work_authorization"),
    ("lever", {"Full name": "Jane Doe", "Current company": "DevRev", "GitHub / Other URL": "https://github.com/janedoe"}, "work_authorization"),
    ("ashby", {"Name": "Jane Doe", "Email": "jane.doe@example.com"}, "work_authorization"),
])
def test_form_plans_on_recorded_pages(browser, profile, ats, must_fill, sensitive):
    page = _load(browser, ats)
    fields = scan(page)
    plan = plan_fields(fields, profile, Path("cv.pdf"), {}, answer_open=lambda label: "Generated answer")
    filled = {f.clean_label: v for f, v in plan.fills}
    for k, v in must_fill.items():
        assert filled.get(k) == v, (k, filled.get(k))
    assert plan.uploads, "debe encontrar dónde subir el CV"
    assert any(f"campo sensible ({sensitive})" in r for r in plan.reasons)  # => cola manual
    page.close()


CONFIRM_PAGE = """<form onsubmit="event.preventDefault(); document.body.innerHTML='<h1>Thank you for applying!</h1>'">
<input name="email"><button type="submit">Submit application</button></form>"""
ERROR_PAGE = """<form onsubmit="event.preventDefault(); document.getElementById('e').innerText='Please fix the errors'">
<input name="email"><button type="submit">Submit application</button><div id="e"></div></form>"""


def test_confirmation_detected(browser):
    page = browser.new_page()
    page.set_content(CONFIRM_PAGE)
    assert submit_and_confirm(page, timeout_ms=3000) == "sent"
    page.close()


def test_missing_confirmation_is_uncertain(browser):
    page = browser.new_page()
    page.set_content(ERROR_PAGE)
    assert submit_and_confirm(page, timeout_ms=2000) == "uncertain"
    page.close()


# ------------------------------------------------------------------ email

def test_email_in_shadow_records_full_payload_without_sending(conn):
    m = FakeMailer()
    job = _job(conn)
    res = send_email(conn, job, m, to="ana@vapi.ai", material="Subject: Hola\n\nCuerpo", shadow=True, attachments=[Path("cv.pdf")])
    assert res["status"] == "shadow" and m.sent == []
    d = conn.execute("SELECT * FROM deliveries").fetchone()
    p = loads(d["payload"])
    assert d["status"] == "shadow" and p["to"] == "ana@vapi.ai" and p["subject"] == "Hola" and p["body"] == "Cuerpo"
    assert p["attachments"] == ["cv.pdf"]


def test_email_sent_for_real_saves_thread(conn):
    m = FakeMailer()
    res = send_email(conn, _job(conn), m, to="ana@vapi.ai", material="Subject: Hola\n\nCuerpo", shadow=False)
    assert res["status"] == "sent" and m.sent[0]["subject"] == "Hola"
    assert conn.execute("SELECT thread_id FROM deliveries").fetchone()["thread_id"] == "t1"


# ------------------------------------------------------------------ pipeline de envío

def _prepared(conn, tmp_path, sid="1", company="Vapi", ats="ashby", with_email=True):
    job = _job(conn, sid=sid, company=company, ats=ats, apply_url=f"https://jobs.{ats}.com/x/{sid}/application")
    transition(conn, job["id"], "prepared", "test")
    pdf = tmp_path / f"cv{sid}.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    conn.execute("INSERT INTO materials(job_id, kind, content, path, judge_ok, created_at) VALUES (?, 'cv', ?, ?, 1, ?)", (job["id"], CURRENT_CV, str(pdf), now_iso()))
    conn.execute("INSERT INTO materials(job_id, kind, content, judge_ok, created_at) VALUES (?, 'answers', '[]', 1, ?)", (job["id"], now_iso()))
    if with_email:
        conn.execute("INSERT INTO materials(job_id, kind, content, judge_ok, target, created_at) VALUES (?, 'email', 'Subject: Hi\n\nBody', 1, 'ana@vapi.ai', ?)", (job["id"], now_iso()))
        conn.execute("INSERT INTO contacts(job_id, company_norm, kind, email, email_status, created_at) VALUES (?, ?, 'hiring', 'ana@vapi.ai', 'published', ?)", (job["id"], job["company_norm"], now_iso()))
    conn.commit()
    return job


def test_shadow_run_records_and_does_not_resend(cfg, conn, profile, tmp_path):
    job = _prepared(conn, tmp_path)
    m, filler = FakeMailer(), FakeFiller()
    s1 = deliver_prepared(conn, cfg, profile, None, m, filler)
    assert s1["shadow"] == 2 and m.sent == [] and filler.calls[0]["submit"] is False
    s2 = deliver_prepared(conn, cfg, profile, None, m, filler)  # idempotente en sombra
    assert s2["shadow"] == 0
    assert conn.execute("SELECT state FROM jobs WHERE id = ?", (job["id"],)).fetchone()["state"] == "prepared"


def test_real_run_sends_and_marks_sent(cfg, conn, profile, tmp_path):
    live = _cfg(cfg, shadow_mode={"email": False, "ats": False})
    job = _prepared(conn, tmp_path)
    m, filler = FakeMailer(), FakeFiller(status="sent")
    stats = deliver_prepared(conn, live, profile, None, m, filler)
    assert stats["sent"] == 2 and len(m.sent) == 1 and filler.calls[0]["submit"] is True
    assert conn.execute("SELECT state FROM jobs WHERE id = ?", (job["id"],)).fetchone()["state"] == "sent"
    deliver_prepared(conn, live, profile, None, m, filler)
    assert len(m.sent) == 1  # nunca dos veces


def test_unsupported_ats_and_linkedin_go_to_manual(cfg, conn, profile, tmp_path):
    a = _prepared(conn, tmp_path, sid="1", company="W", ats="workday", with_email=False)
    b = _prepared(conn, tmp_path, sid="2", company="L", ats="linkedin", with_email=False)
    deliver_prepared(conn, cfg, profile, None, FakeMailer(), FakeFiller())
    reasons = {r["job_id"]: r["reason"] for r in conn.execute("SELECT job_id, reason FROM manual_queue")}
    assert "ATS sin adaptador" in reasons[a["id"]] and "Easy Apply" in reasons[b["id"]]


def test_paid_to_apply_site_is_discarded_instead_of_manual(cfg, conn, profile, tmp_path):
    """We Work Remotely cobra por postular (20/12/2026): un aviso viejo suyo no manda a nadie a pagar."""
    job = _prepared(conn, tmp_path, sid="1", company="W", ats="weworkremotely", with_email=False)
    stats = deliver_prepared(conn, cfg, profile, None, FakeMailer(), FakeFiller())
    row = conn.execute("SELECT state, state_reason FROM jobs WHERE id = ?", (job["id"],)).fetchone()
    assert stats["discarded"] == 1 and row["state"] == "discarded" and "cobra por postular" in row["state_reason"]
    assert conn.execute("SELECT COUNT(*) FROM manual_queue").fetchone()[0] == 0


def test_weworkremotely_is_not_a_source_even_if_the_local_config_enables_it(cfg):
    from jobhunt.config import load_config
    from jobhunt.sources import enabled_sources

    on = load_config(root=cfg.root, overrides={**cfg.raw, "sources": {**cfg.raw["sources"], "weworkremotely": True}})
    assert "weworkremotely" not in {s.name for s in enabled_sources(on)}
    assert cfg.source_enabled("weworkremotely") is False


def test_pipeline_passes_argentina_scope_to_filler(cfg, conn, profile, tmp_path):
    a = _prepared(conn, tmp_path, sid="1", company="LatamCo", with_email=False)
    conn.execute("UPDATE jobs SET location = 'Remote - LATAM' WHERE id = ?", (a["id"],))
    b = _prepared(conn, tmp_path, sid="2", company="MxCo", with_email=False)
    conn.execute("UPDATE jobs SET location = 'Mexico City' WHERE id = ?", (b["id"],))
    conn.commit()
    filler = FakeFiller()
    deliver_prepared(conn, cfg, profile, None, FakeMailer(), filler)
    scope = {c["url"].split("/")[-2]: c["in_scope"] for c in filler.calls}
    assert scope == {"1": True, "2": False}


def test_captcha_goes_to_manual(cfg, conn, profile, tmp_path):
    job = _prepared(conn, tmp_path, with_email=False)
    deliver_prepared(conn, cfg, profile, None, FakeMailer(), FakeFiller(status="manual", reasons=["CAPTCHA"]))
    assert conn.execute("SELECT reason FROM manual_queue WHERE job_id = ?", (job["id"],)).fetchone()["reason"] == "CAPTCHA"


def test_stop_file_blocks_everything(cfg, conn, profile, tmp_path):
    live = _cfg(cfg, shadow_mode={"email": False, "ats": False})
    _prepared(conn, tmp_path)
    live.path("stop_file").write_text("STOP")
    m, filler = FakeMailer(), FakeFiller(status="sent")
    stats = deliver_prepared(conn, live, profile, None, m, filler)
    assert stats["stopped"] and m.sent == [] and filler.calls == []


def test_uncertain_submission_goes_to_manual(cfg, conn, profile, tmp_path):
    live = _cfg(cfg, shadow_mode={"email": True, "ats": False})
    job = _prepared(conn, tmp_path, with_email=False)
    deliver_prepared(conn, live, profile, None, FakeMailer(), FakeFiller(status="uncertain"))
    assert conn.execute("SELECT status FROM deliveries WHERE job_id = ?", (job["id"],)).fetchone()["status"] == "uncertain"
    assert "incierto" in conn.execute("SELECT reason FROM manual_queue WHERE job_id = ?", (job["id"],)).fetchone()["reason"]


def test_number_field_never_gets_text(profile):
    """Caso del 19/12/2026: 'Start date year' (type=number) recibía 'Immediately' y Playwright cortaba todo el envío."""
    from jobhunt.deliver.ats_forms import FormField

    fields = [FormField(idx=[0], type="file", label="Resume/CV", required=True),
              FormField(idx=[1], type="number", label="Start date year", required=True),
              FormField(idx=[2], type="number", label="Start date month", required=False)]
    plan = plan_fields(fields, profile, Path("cv.pdf"), {})
    assert not any(f.type == "number" for f, _ in plan.fills)
    assert any("Start date year" in r for r in plan.reasons)


class _BrokenFiller:
    def __init__(self):
        self.calls = 0

    def run(self, apply_url, *a, **k):
        self.calls += 1
        if self.calls == 1:
            raise RuntimeError("Locator.fill: Error: Cannot type text into input[type=number]")
        return FakeFiller().run(apply_url, *a, **k)


def test_one_failing_form_does_not_stop_the_others(cfg, conn, profile, tmp_path):
    _prepared(conn, tmp_path, "1", "Vapi", with_email=False)
    _prepared(conn, tmp_path, "2", "Retell", with_email=False)
    filler = _BrokenFiller()
    stats = deliver_prepared(conn, cfg, profile, None, FakeMailer(), filler)
    assert filler.calls == 2 and stats["shadow"] == 1
    assert len(stats["failed"]) == 1 and "input[type=number]" in stats["failed"][0]
    states = sorted(r["state"] for r in conn.execute("SELECT state FROM jobs"))
    assert states == ["manual", "prepared"]
    q = conn.execute("SELECT reason FROM manual_queue").fetchone()
    assert "error al llenar el formulario" in q["reason"]

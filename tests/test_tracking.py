"""Grupos 5 y 9: digest, respuestas y seguimiento (spec pipeline-tracking) + corrida punta a punta."""
from datetime import date, datetime, timedelta, timezone

from jobhunt import digest
from jobhunt.config import load_config
from jobhunt.db import now_iso
from jobhunt.deliver.email_send import send_email
from jobhunt.discovery import start_run, upsert_job
from jobhunt.llm import LLM
from jobhunt.models import RawJob
from jobhunt.run import run
from jobhunt.state import transition
from jobhunt.tracking import business_days_between, check_replies, due_followups, send_followups
from tests.conftest import FakeClaude, FakeFiller, FakeMailer, default_responder
from jobhunt.http import Http
from tests.conftest import make_transport


def _sent_job(conn, mailer, days_ago=0, shadow=False):
    jid = upsert_job(conn, RawJob(source="ashby", source_id="1", company="Vapi", title="Solutions Engineer"), start_run(conn))[0]
    conn.execute("INSERT INTO scores(job_id, score, at) VALUES (?, 90, 'now')", (jid,))
    transition(conn, jid, "sent", "test")
    job = dict(conn.execute("SELECT * FROM jobs WHERE id = ?", (jid,)).fetchone())
    send_email(conn, job, mailer, to="ana@vapi.ai", material="Subject: Hola\n\nCuerpo", shadow=shadow)
    when = (datetime.now(timezone.utc) - timedelta(days=days_ago)).replace(microsecond=0).isoformat()
    conn.execute("UPDATE deliveries SET at = ?", (when,))
    conn.commit()
    return job


def test_business_days():
    assert business_days_between(date(2026, 12, 4), date(2026, 12, 14)) == 6  # vie -> lun+1 semana


def test_reply_detected_cancels_followups(cfg, conn):
    m = FakeMailer()
    job = _sent_job(conn, m, days_ago=10)
    m.threads["t1"].append("Ana <ana@vapi.ai>")
    assert check_replies(conn, m, m.sender) == 1
    assert conn.execute("SELECT state FROM jobs WHERE id = ?", (job["id"],)).fetchone()["state"] == "replied"
    assert due_followups(conn, cfg) == []


def test_own_messages_are_not_replies(conn):
    m = FakeMailer()
    _sent_job(conn, m)
    m.threads["t1"].append(f"Jane <{m.sender}>")
    assert check_replies(conn, m, m.sender) == 0


def test_single_followup_after_six_business_days(cfg, conn, profile):
    live = load_config(root=cfg.root, overrides={**cfg.raw, "shadow_mode": {"email": False, "ats": False}})
    m = FakeMailer()
    job = _sent_job(conn, m, days_ago=10)
    llm = LLM(live, conn, client=FakeClaude(default_responder))
    s = send_followups(conn, live, profile, llm, m)
    assert s["sent"] == 1 and m.sent[-1]["thread_id"] == "t1" and m.sent[-1]["subject"] == "Re: Hola"
    assert send_followups(conn, live, profile, llm, m)["sent"] == 0  # nunca más de uno
    assert conn.execute("SELECT state FROM jobs WHERE id = ?", (job["id"],)).fetchone()["state"] == "followup_sent"


def test_no_followup_before_due(cfg, conn):
    _sent_job(conn, FakeMailer(), days_ago=2)
    assert due_followups(conn, cfg) == []


def test_followup_cancelled_when_job_closed(cfg, conn, profile):
    m = FakeMailer()
    job = _sent_job(conn, m, days_ago=10)
    transition(conn, job["id"], "closed", "aviso retirado")
    assert due_followups(conn, cfg) == []


def test_digest_has_all_sections(cfg, conn):
    m = FakeMailer()
    job = _sent_job(conn, m, shadow=True)
    conn.execute("INSERT INTO manual_queue(job_id, channel, reason, link, created_at) VALUES (?, 'ats', 'CAPTCHA', 'https://x', ?)", (job["id"], now_iso()))
    conn.execute("INSERT INTO companies(name, norm_name, segment, status, origin, note, created_at) VALUES ('Acme', 'acme', 2, 'proposed', 'hn', 'FDE (90)', ?)", (now_iso(),))
    conn.execute("INSERT INTO materials(job_id, kind, content, judge_ok, target, created_at) VALUES (?, 'linkedin_referral', 'Hola Ana!', 1, 'Ana', ?)", (job["id"], now_iso()))
    conn.commit()
    data = digest.collect(conn, cfg, {"discovery": {"seen": 10, "new": 3}}, ["nota de prueba"])
    html = digest.render(data)
    for needle in ("Habría enviado", "MODO SOMBRA", "Para hacer a mano, de esta pasada (1)", "CAPTCHA", "Hola Ana!", "Acme", "nota de prueba", "Costo LLM"):
        assert needle in html, needle
    assert data["manual"][0]["reason"] == "CAPTCHA"


def test_digest_written_and_sent(cfg, conn):
    m = FakeMailer()
    c = load_config(root=cfg.root, overrides={**cfg.raw, "gmail": {"sender": m.sender, "digest_to": m.sender}})
    out = digest.write_and_send(conn, c, m)
    assert out["sent"] and m.sent[0]["to"] == m.sender and "[jobhunt]" in m.sent[0]["subject"]
    assert (c.data_dir / "digests").exists()


def test_end_to_end_run_in_shadow(cfg, conn):
    """Recolecta de fixtures reales -> califica -> prepara (CV en PDF) -> envío simulado -> digest."""
    claude = FakeClaude(default_responder)
    filler = FakeFiller()
    m = FakeMailer()
    c = load_config(root=cfg.root, overrides={**cfg.raw, "sources": {k: k in ("ashby", "himalayas", "getonbrd") for k in cfg.raw["sources"]},
                                              "search_queries": ["solutions engineer"], "gmail": {"sender": m.sender, "digest_to": m.sender},
                                              "digest": {"hour": 0}, "limits": {**cfg.raw["limits"], "prepare_per_run": 2,
                                                                                        "max_post_age_hours": 0, "max_prepare_age_days": 0}})   # fixtures con fechas viejas
    stats = run(c, llm_client=claude, mailer=m, filler=filler, http=Http(transport=make_transport()))
    assert stats["discovery"]["new"] > 0
    assert stats["qualify"]["scored"] >= 1
    assert stats["prepare"]["prepared"] + stats["prepare"]["manual"] >= 1
    assert stats["digest"]["sent"]
    assert all(not call["submit"] for call in filler.calls)  # modo sombra: nunca envía
    assert all(s["to"] == m.sender for s in m.sent)  # el único mail real es el digest
    # Segunda corrida: idempotente
    stats2 = run(c, llm_client=claude, mailer=m, filler=filler, http=Http(transport=make_transport()))
    assert stats2["discovery"]["new"] == 0

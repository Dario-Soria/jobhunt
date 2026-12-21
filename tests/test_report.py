"""Resumen nocturno, avisos de falla y corridas que siguen aunque falle una etapa (spec pipeline-tracking)."""
from datetime import date, datetime, timedelta, timezone

import pytest

from jobhunt import report
from jobhunt.config import load_config
from jobhunt.db import dumps
from jobhunt.discovery import start_run, upsert_job
from jobhunt.llm import LLM
from jobhunt.models import RawJob
from jobhunt.prepare import pipeline as prep
from jobhunt.run import run
from tests.conftest import FakeClaude, FakeMailer, default_responder


def _cfg_with_mail(cfg, m, runs=None):
    over = {**cfg.raw, "gmail": {"sender": m.sender, "digest_to": m.sender}}
    if runs:
        over["report"] = {**(cfg.raw.get("report") or {}), "expected_runs": runs}
    return load_config(root=cfg.root, overrides=over)


def _run_at(conn, local: datetime, stats: dict | None, finished: bool = True) -> None:
    at = local.astimezone(timezone.utc).isoformat(timespec="seconds")
    conn.execute("INSERT INTO runs(started_at, finished_at, stats) VALUES (?, ?, ?)",
                 (at, at if finished else None, dumps(stats or {})))
    conn.commit()


def test_report_flags_failed_and_missing_runs(cfg, conn):
    now = datetime.now().astimezone().replace(hour=13, minute=0, second=0, microsecond=0)
    day = now.replace(hour=0)
    # Con dos corridas esperadas: 08:00 no corrió (PC apagada); la de las 12:00 corrió con errores.
    _run_at(conn, day.replace(hour=12, minute=3), {"discovery": {"new": 100, "seen": 6800}, "qualify": {"scored": 2},
                                                   "errors": [{"stage": "preparación", "error": "Executable doesn't exist"}]})
    m = FakeMailer()
    res = report.send_report(conn, _cfg_with_mail(cfg, m, ["08:00", "12:00"]), m, now=now)
    assert res["sent"] and m.sent[0]["to"] == m.sender
    body = m.sent[0]["body"]
    assert "Hubo corridas que no se hicieron" in body
    assert "no corrió" in body and "Executable doesn't exist" in body and "Avisos nuevos: 100" in body
    assert "[jobhunt]" in m.sent[0]["subject"]
    assert "No corrió" in open(res["path"], encoding="utf-8").read()  # la versión HTML queda en data/reports


def test_report_all_ok_and_window_advances(cfg, conn):
    now = datetime.now().astimezone().replace(hour=13, minute=0, second=0, microsecond=0)
    _run_at(conn, now.replace(hour=9, minute=2), {"discovery": {"new": 5, "seen": 10}})   # única corrida: 09:00
    m = FakeMailer()
    c = _cfg_with_mail(cfg, m)
    assert report.send_report(conn, c, m, now=now)["sent"]
    assert m.sent[0]["subject"].split(" · ")[1] == "Todo anduvo"
    # El día siguiente arranca desde el resumen anterior.
    assert report.report_window(conn, now + timedelta(days=1)) == now


def _manual_item(conn, company: str, created: datetime) -> None:
    jid = upsert_job(conn, RawJob(source="ashby", source_id=company, company=company, title="Solutions Engineer",
                                  location="Remote - LATAM", remote=True, description="AI agents", ats="ashby"),
                     start_run(conn))[0]
    conn.execute("UPDATE jobs SET state = 'manual' WHERE id = ?", (jid,))
    conn.execute("INSERT INTO manual_queue(job_id, channel, reason, link, details, created_at) VALUES (?, 'ats', 'CAPTCHA', ?, '', ?)",
                 (jid, f"https://example.com/{company}", created.astimezone(timezone.utc).isoformat(timespec="seconds")))
    conn.commit()


def test_report_lists_only_the_manual_items_of_its_period(cfg, conn):
    now = datetime.now().astimezone().replace(hour=13, minute=0, second=0, microsecond=0)
    m = FakeMailer()
    c = _cfg_with_mail(cfg, m)
    # Ayer: salió un manual y se mandó el resumen. El candidato no lo hizo.
    yesterday = now - timedelta(days=1)
    _run_at(conn, yesterday.replace(hour=9, minute=2), {})
    _manual_item(conn, "Viejo SA", yesterday.replace(hour=9, minute=5))
    assert report.send_report(conn, c, m, now=yesterday)["sent"]
    assert "Viejo SA" in m.sent[0]["body"] and "1 para vos" in m.sent[0]["subject"]
    # Hoy: sale otro. El resumen trae solo el de hoy; el de ayer ya pasó.
    _run_at(conn, now.replace(hour=9, minute=2), {})
    _manual_item(conn, "Nuevo SRL", now.replace(hour=9, minute=5))
    res = report.send_report(conn, c, m, now=now)
    body, html = m.sent[1]["body"], open(res["path"], encoding="utf-8").read()
    assert "Nuevo SRL" in body and "Viejo SA" not in body
    assert "Nuevo SRL" in html and "Viejo SA" not in html
    assert "Para hacer a mano (salieron en este período): 1" in body and "1 para vos" in m.sent[1]["subject"]
    # El de ayer no se pierde: sigue sin resolver en la cola.
    assert conn.execute("SELECT COUNT(*) FROM manual_queue WHERE resolved = 0").fetchone()[0] == 2


def test_digest_lists_only_the_manual_items_since_the_last_digest(cfg, conn):
    from jobhunt import digest

    now = datetime.now().astimezone()
    _manual_item(conn, "Viejo SA", now - timedelta(hours=30))
    conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('last_digest_at', ?)",
                 ((now - timedelta(hours=24)).astimezone(timezone.utc).isoformat(timespec="seconds"),))
    conn.commit()
    _manual_item(conn, "Nuevo SRL", now - timedelta(hours=1))
    data = digest.collect(conn, cfg)
    assert [x["company"] for x in data["manual"]] == ["Nuevo SRL"]
    assert "1 para vos" in data["subject"]
    text, html = digest.to_text(data), digest.render(data)
    assert "Nuevo SRL" in text and "Viejo SA" not in text and "Viejo SA" not in html


def test_sample_report_does_not_move_the_window(cfg, conn):
    now = datetime.now().astimezone().replace(hour=12, minute=30, second=0, microsecond=0)
    _run_at(conn, now.replace(hour=9, minute=2), {"discovery": {"new": 5, "seen": 10}})
    m = FakeMailer()
    res = report.send_report(conn, _cfg_with_mail(cfg, m), m, now=now, sample=True)
    assert res["sent"] and m.sent[0]["subject"].startswith("[jobhunt] [ejemplo] ")
    assert conn.execute("SELECT value FROM meta WHERE key = 'last_report_at'").fetchone() is None
    html = (cfg.data_dir / "reports").glob("*.html").__next__().read_text(encoding="utf-8")
    assert "Te toca a vos" in html and "09:00" in html and "{{" not in html


def test_report_without_mailer_does_not_raise(cfg, conn, monkeypatch):
    monkeypatch.setattr(report, "report_mailer", lambda cfg: None)
    res = report.send_report(conn, cfg)
    assert not res["sent"] and "mail-setup" in res["error"]
    assert conn.execute("SELECT value FROM meta WHERE key = 'last_report_at'").fetchone() is None


def test_alert_once_per_day(cfg, conn):
    m = FakeMailer()
    c = _cfg_with_mail(cfg, m)
    errs = [{"stage": "preparación", "error": "boom"}]
    assert report.send_alert(conn, c, errs, mailer=m, today=date(2026, 12, 10))
    assert not report.send_alert(conn, c, errs, mailer=m, today=date(2026, 12, 10))
    assert report.send_alert(conn, c, errs, mailer=m, today=date(2026, 12, 11))
    assert len(m.sent) == 2 and "boom" in m.sent[0]["body"]


def test_smtp_mailer_sends_with_app_password(monkeypatch):
    sent = {}

    class FakeSMTP:
        def __init__(self, host, port, timeout):
            sent["host"] = (host, port)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def login(self, user, pw):
            sent["login"] = (user, pw)

        def send_message(self, msg):
            sent["msg"] = msg

    monkeypatch.setattr(report.smtplib, "SMTP_SSL", FakeSMTP)
    report.SmtpMailer("yo@example.com", "abcd").send("yo@example.com", "Asunto", "Cuerpo", html="<b>x</b>")
    assert sent["host"] == ("smtp.gmail.com", 465) and sent["login"] == ("yo@example.com", "abcd")
    assert sent["msg"]["Subject"] == "Asunto"


def test_failing_stage_does_not_stop_the_run(cfg, conn, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("se rompió la calificación")

    monkeypatch.setattr("jobhunt.qualify.pipeline.qualify_new_jobs", boom)
    m = FakeMailer()
    stats = run(_cfg_with_mail(cfg, m), stages={"qualify", "prepare"}, llm_client=FakeClaude(default_responder), mailer=m)
    assert stats["errors"][0]["stage"] == "calificación"
    assert "prepare" in stats  # la etapa siguiente corrió igual
    row = conn.execute("SELECT finished_at, stats FROM runs ORDER BY id DESC LIMIT 1").fetchone()
    assert row["finished_at"] and "se rompió" in row["stats"]
    assert any("se rompió" in s["body"] for s in m.sent)  # aviso inmediato


def _qualified_job(conn):
    jid = upsert_job(conn, RawJob(source="ashby", source_id="1", company="Vapi", title="Solutions Engineer",
                                  location="Remote - LATAM", remote=True, description="AI agents", ats="ashby"),
                     start_run(conn))[0]
    conn.execute("INSERT INTO scores(job_id, score, justification, matches, gaps, model, at) VALUES (?, 88, 'x', '[]', '[]', 'm', '2026-12-10')", (jid,))
    conn.execute("UPDATE jobs SET state = 'qualified' WHERE id = ?", (jid,))
    conn.commit()
    return jid


def test_prepare_error_retries_then_goes_manual(cfg, conn, profile, http, monkeypatch):
    jid = _qualified_job(conn)

    def boom(*a, **k):
        raise RuntimeError("Executable doesn't exist at chrome-headless-shell.exe")

    monkeypatch.setattr(prep, "prepare_job", boom)
    llm = LLM(cfg, conn, client=FakeClaude(default_responder))
    for attempt in range(1, prep.MAX_PREPARE_ATTEMPTS + 1):
        st = prep.prepare_qualified(conn, cfg, profile, llm, http)
        assert st["errors"] == 1 and "Executable" in st["failed"][0]
        state = conn.execute("SELECT state FROM jobs WHERE id = ?", (jid,)).fetchone()["state"]
        assert state == ("manual" if attempt == prep.MAX_PREPARE_ATTEMPTS else "qualified")
    q = conn.execute("SELECT reason FROM manual_queue WHERE job_id = ?", (jid,)).fetchone()
    assert "no pude preparar" in q["reason"]
    assert prep.prepare_qualified(conn, cfg, profile, llm, http)["errors"] == 0  # no se reintenta más


@pytest.mark.parametrize("line", ["United States - Remote", "USA (Remote)", "United States of America | Remote"])
def test_recheck_discards_qualified_that_rules_now_reject(conn, line):
    from jobhunt.qualify.pipeline import recheck_qualified

    jid = _qualified_job(conn)
    conn.execute("UPDATE jobs SET location = 'Anywhere in the World', description = ? WHERE id = ?", (f"Location: {line}", jid))
    conn.commit()
    assert recheck_qualified(conn) == 1
    row = conn.execute("SELECT state, state_reason FROM jobs WHERE id = ?", (jid,)).fetchone()
    assert row["state"] == "discarded" and "Estados Unidos" in row["state_reason"]


@pytest.mark.parametrize("hour,skipped", [(8, False), (12, False), (12.95, False), (13, True), (17, True)])
def test_scheduled_run_does_nothing_after_the_daily_report(cfg, conn, hour, skipped):
    """Después del resumen de las 13:00 no corre nada programado hasta el día siguiente (aunque la PC se prenda tarde)."""
    from jobhunt.run import past_daily_cutoff

    h, m = int(hour), round((hour - int(hour)) * 60)
    now = datetime.now().replace(hour=h, minute=m, second=0, microsecond=0)
    assert past_daily_cutoff(cfg, now) is skipped
    if skipped:
        stats = run(cfg, scheduled=True, now=now)
        assert "skipped" in stats and "13:00" in stats["skipped"]
        assert conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 0


def test_manual_run_is_not_blocked_by_the_cutoff(cfg):
    from jobhunt.run import past_daily_cutoff

    late = datetime.now().replace(hour=17, minute=0)
    assert past_daily_cutoff(cfg, late)  # pero sin scheduled=True, `jobhunt run` a mano corre igual

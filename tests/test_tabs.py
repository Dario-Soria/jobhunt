"""Pestaña lista para terminar a mano (spec outreach-delivery): Chrome independiente que sobrevive a la corrida."""
import socket
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

from jobhunt.deliver import browser as br
from jobhunt.deliver.ats_forms import FormField, FormFiller, plan_fields
from jobhunt.deliver.email_send import record_delivery
from jobhunt.deliver.pipeline import deliver_ats
from jobhunt.state import transition
from tests.conftest import FakeFiller
from tests.test_delivery import _cfg, _job

FORM = """<!doctype html><html><head><title>Apply</title></head><body>
<form onsubmit="event.preventDefault()">
  <label for="fn">First Name *</label><input id="fn" name="first_name" required>
  <label for="ln">Last Name *</label><input id="ln" name="last_name" required>
  <label for="em">Email *</label><input id="em" type="email" name="email" required>
  <label for="cv">Resume/CV *</label><input id="cv" type="file" name="resume" required>
  <label for="sal">What are your salary expectations? *</label><input id="sal" name="salary" required>
  <button type="submit">Submit application</button>
</form></body></html>"""


def test_banner_items():
    assert br.banner_items(["CAPTCHA"], captcha_on_submit=True, uncertain=False) == [
        "Resolvé el CAPTCHA. Si ya venció, tocá de nuevo el botón de enviar."]
    items = br.banner_items(["campo sensible (salary): Salary"], captcha_on_submit=False, uncertain=False)
    assert items[0] == "Respondé vos (salario): Salary" and "marqué en rojo" in items[-1]
    assert br.banner_items(["no puedo responder: Pronouns"], False, False)[0] == "Tu perfil no tiene esta respuesta: Pronouns"
    assert br.banner_items(["campo sensible (work_authorization): Visa?"], False, False)[0].startswith(
        "Respondé vos (autorización de trabajo)")


def test_plan_lists_missing_fields(profile):
    fields = [FormField([0], "text", "First Name", required=True),
              FormField([1], "text", "What are your salary expectations?", required=True),
              FormField([2], "file", "Resume", required=True)]
    plan = plan_fields(fields, profile, Path("cv.pdf"), {})
    assert [f.idx[0] for f in plan.missing] == [1]


def test_job_with_open_tab_is_not_reopened(cfg, conn):
    job = _job(conn)
    br.record_open_tab(conn, job["id"], "T1", job["apply_url"])
    filler = FakeFiller()
    assert deliver_ats(conn, cfg, None, None, job, filler) == "skip" and filler.calls == []


def test_reconcile_without_chrome_forgets_tabs(cfg, conn):
    c = _cfg(cfg, browser={"cdp_port": _free_port()})
    job = _job(conn)
    br.record_open_tab(conn, job["id"], "T1", job["apply_url"])
    assert br.reconcile_tabs(conn, c) == {"confirmed": 0, "pending": 0, "gone": 1, "learned": 0}
    assert not br.has_open_tab(conn, job["id"])


# ------------------------------------------------- de punta a punta con un Chrome real (Chromium de Playwright)

def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def chrome_cfg(cfg, tmp_path):
    exe = br.chrome_executable(cfg)
    if exe is None:
        pytest.skip("Chrome no está instalado")
    c = _cfg(cfg, browser={"engine": "chrome", "chrome_path": str(exe), "cdp_port": _free_port(), "slow_mo_ms": 0,
                           "chrome_profile_dir": str(tmp_path / "chrome"), "chrome_args": ["--headless=new"]})
    yield c
    if br.chrome_alive(c):
        with sync_playwright() as pw:
            b = pw.chromium.connect_over_cdp(br.cdp_url(c))
            try:
                b.new_browser_cdp_session().send("Browser.close")
            except Exception:
                pass


def test_manual_form_stays_open_and_is_reconciled(chrome_cfg, conn, profile, tmp_path):
    form = tmp_path / "form.html"
    form.write_text(FORM, encoding="utf-8")
    cv = tmp_path / "cv.pdf"
    cv.write_bytes(b"%PDF-1.4\n")
    job = _job(conn, company="Acme", title="Forward Deployed Engineer")

    out = FormFiller(chrome_cfg, profile).run(form.as_uri(), cv, {}, tmp_path / "shot.png", submit=True, job=job)
    assert out.status == "manual" and out.tab_target
    assert any("salary" in r for r in out.reasons)

    # La corrida terminó: la pestaña sigue en Chrome, con aviso, campo faltante marcado y lo demás lleno.
    with sync_playwright() as pw:
        b = pw.chromium.connect_over_cdp(br.cdp_url(chrome_cfg))
        page = next(p for p in b.contexts[0].pages if br.target_id(p) == out.tab_target)
        assert page.title().startswith(f"[JH {job['id']}]")
        assert "Respondé vos (salario)" in page.inner_text("#jh-banner")
        assert "3px" in page.eval_on_selector("#sal", "e => e.style.outline")
        assert page.eval_on_selector("#em", "e => e.style.outline") == ""
        assert page.input_value("#em") == profile.email and page.input_value("#sal") == ""
        # El candidato completa y envía: el ATS muestra la confirmación en la misma pestaña.
        page.set_content("<h1>Thank you for applying!</h1>")

    br.record_open_tab(conn, job["id"], out.tab_target, form.as_uri())
    transition(conn, job["id"], "manual", "derivado")
    conn.execute("INSERT INTO manual_queue(job_id, channel, reason, created_at) VALUES (?, 'ats', 'x', 'now')", (job["id"],))
    conn.commit()
    assert br.reconcile_tabs(conn, chrome_cfg)["confirmed"] == 1
    assert conn.execute("SELECT state FROM jobs WHERE id = ?", (job["id"],)).fetchone()[0] == "sent"
    assert conn.execute("SELECT status FROM deliveries WHERE job_id = ?", (job["id"],)).fetchone()[0] == "sent"
    assert conn.execute("SELECT resolved FROM manual_queue WHERE job_id = ?", (job["id"],)).fetchone()[0] == 1
    assert not br.has_open_tab(conn, job["id"])
    with sync_playwright() as pw:
        b = pw.chromium.connect_over_cdp(br.cdp_url(chrome_cfg))
        assert all(br.target_id(p) != out.tab_target for p in b.contexts[0].pages)


def test_unfinished_tab_stays_pending(chrome_cfg, conn, profile, tmp_path):
    form = tmp_path / "form.html"
    form.write_text(FORM, encoding="utf-8")
    cv = tmp_path / "cv.pdf"
    cv.write_bytes(b"%PDF-1.4\n")
    job = _job(conn)
    out = FormFiller(chrome_cfg, profile).run(form.as_uri(), cv, {}, tmp_path / "shot.png", submit=True, job=job)
    br.record_open_tab(conn, job["id"], out.tab_target, form.as_uri())
    assert br.reconcile_tabs(conn, chrome_cfg) == {"confirmed": 0, "pending": 1, "gone": 0, "learned": 0}
    assert br.has_open_tab(conn, job["id"])


def test_shadow_run_closes_its_tab(chrome_cfg, conn, profile, tmp_path):
    form = tmp_path / "form.html"
    form.write_text(FORM.replace('<label for="sal">What are your salary expectations? *</label>'
                                 '<input id="sal" name="salary" required>', ""), encoding="utf-8")
    cv = tmp_path / "cv.pdf"
    cv.write_bytes(b"%PDF-1.4\n")
    out = FormFiller(chrome_cfg, profile).run(form.as_uri(), cv, {}, tmp_path / "shot.png", submit=False, job=_job(conn))
    assert out.status == "shadow" and not out.tab_target
    with sync_playwright() as pw:
        b = pw.chromium.connect_over_cdp(br.cdp_url(chrome_cfg))
        assert not any(p.url.endswith("form.html") for p in b.contexts[0].pages)


def _history(profile_dir: Path, urls: list[str]) -> None:
    import sqlite3

    d = profile_dir / "Default"
    d.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(d / "History")
    db.execute("CREATE TABLE urls (id INTEGER PRIMARY KEY, url TEXT, title TEXT, last_visit_time INTEGER)")
    from jobhunt.db import now_iso

    now = br._chrome_time(now_iso()) + 60_000_000
    db.executemany("INSERT INTO urls(url, title, last_visit_time) VALUES (?, '', ?)", [(u, now) for u in urls])
    db.commit()
    db.close()


def test_closed_tab_confirmed_through_chrome_history(cfg, conn, tmp_path, monkeypatch):
    monkeypatch.setattr(br, "read_stored_snapshot", lambda *a, **k: None)  # sin abrir Chrome
    prof = tmp_path / "chrome"
    c = _cfg(cfg, browser={"cdp_port": _free_port(), "chrome_profile_dir": str(prof), "chrome_path": str(tmp_path / "no.exe")})
    job = _job(conn)
    transition(conn, job["id"], "prepared", "materiales listos")
    br.record_open_tab(conn, job["id"], "T1", "https://job-boards.greenhouse.io/acme/jobs/1")
    other = _job(conn, sid="2", company="Beta")
    embed = "https://job-boards.greenhouse.io/embed/job_app?for=beta&token=7849512003"
    br.record_open_tab(conn, other["id"], "T2", embed)
    _history(prof, ["https://job-boards.greenhouse.io/acme/jobs/1",
                    "https://job-boards.greenhouse.io/acme/jobs/1/confirmation",
                    "https://job-boards.greenhouse.io/embed/job_app/confirmation?for=beta&token=7849511003"])  # otro aviso
    assert br.history_confirmation(c, embed.replace("7849512003", "7849511003")) is not None  # el mismo embed con su token sí
    # Chrome cerrado: la de Acme se confirma por el historial; la del embed no (el token no coincide).
    stats = br.reconcile_tabs(conn, c)
    assert (stats["confirmed"], stats["gone"]) == (1, 1)
    assert conn.execute("SELECT state FROM jobs WHERE id = ?", (job["id"],)).fetchone()["state"] == "sent"
    assert conn.execute("SELECT state FROM jobs WHERE id = ?", (other["id"],)).fetchone()["state"] != "sent"
    assert not br.has_open_tab(conn, job["id"]) and not br.has_open_tab(conn, other["id"])

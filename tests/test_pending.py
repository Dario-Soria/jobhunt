"""Página de pendientes y `jobhunt queue fill` (spec pipeline-tracking)."""
import json

from playwright.sync_api import sync_playwright

from jobhunt import cli, pending
from jobhunt.deliver import browser as br
from jobhunt.deliver.email_send import record_delivery
from jobhunt.prepare.pipeline import enqueue_manual
from tests.test_delivery import _job
from tests.test_tabs import FORM, chrome_cfg  # noqa: F401  (fixture)
from jobhunt.prepare.cv import FORMAT as _CV_FORMAT

CURRENT_CV = json.dumps({"format": _CV_FORMAT})  # sigue al generador al subir FORMAT


def _pending_job(conn, tmp_path, **kw):
    job = _job(conn, **kw)
    cv = tmp_path / f"cv_{job['id']}.pdf"
    cv.write_bytes(b"%PDF-1.4\n")
    conn.execute("INSERT INTO materials(job_id, kind, content, path, judge_ok, created_at) VALUES (?, 'cv', ?, ?, 1, 'now')", (job["id"], CURRENT_CV, str(cv)))
    conn.execute("INSERT INTO materials(job_id, kind, content, judge_ok, created_at) VALUES (?, 'answers', ?, 1, 'now')",
                 (job["id"], json.dumps([{"question": "Why us?", "answer": "Because <script>alert(1)</script> I built agents."}])))
    conn.commit()
    return job, cv


def test_page_lists_everything_needed(cfg, conn, profile, tmp_path):
    job, cv = _pending_job(conn, tmp_path, company="Acme", title="FDE")
    long = "I designed and built an AI support agent that resolved order tickets end to end. " * 3
    record_delivery(conn, job, "ats", "shadow", payload={"fields": {"Name": "Jane Doe", "What did you build?": long}})
    enqueue_manual(conn, job["id"], "ats", "CAPTCHA", job["apply_url"], "Precargado")
    html = pending.render(pending.collect(conn, cfg, profile))
    assert "Postulaciones pendientes (1)" in html and "Acme — FDE" in html and "CAPTCHA" in html
    assert f'href="{job["apply_url"]}"' in html and cv.as_uri() in html
    assert "What did you build?" in html and "Why us?" in html            # respuestas del formulario y preparadas
    assert "<script>alert(1)</script>" not in html and "&lt;script&gt;" in html  # todo escapado
    assert "jobhunt queue done" in html and "jobhunt queue fill" in html   # ashby: el agente puede cargarlo
    assert "jane.doe@example.com" in html                                   # "Tus datos"


def test_empty_page(cfg, conn, profile):
    assert "No hay nada pendiente" in pending.render(pending.collect(conn, cfg, profile))


def test_queue_done_refreshes_page(cfg, conn, tmp_path, monkeypatch):
    job, _ = _pending_job(conn, tmp_path)
    enqueue_manual(conn, job["id"], "ats", "CAPTCHA", job["apply_url"])
    qid = conn.execute("SELECT id FROM manual_queue").fetchone()["id"]
    monkeypatch.setattr(cli, "load_config", lambda *a, **k: cfg)
    assert cli.main(["queue", "done", str(qid)]) == 0
    assert "No hay nada pendiente" in pending.page_path(cfg).read_text(encoding="utf-8")


def test_run_writes_page(cfg, conn):
    from jobhunt.run import run

    run(cfg, stages={"track"}, send_digest=False)
    assert pending.page_path(cfg).exists()


def test_queue_fill_leaves_tab_ready(chrome_cfg, conn, tmp_path):  # noqa: F811
    form = tmp_path / "form.html"
    form.write_text(FORM.replace('<label for="sal">What are your salary expectations? *</label>'
                                 '<input id="sal" name="salary" required>', ""), encoding="utf-8")
    job, _ = _pending_job(conn, tmp_path, sid="f1", ats="greenhouse", apply_url=form.as_uri())
    enqueue_manual(conn, job["id"], "ats", "CAPTCHA", form.as_uri())
    qid = conn.execute("SELECT id FROM manual_queue").fetchone()["id"]
    assert cli._queue_fill(chrome_cfg, conn, qid) == 0
    assert br.has_open_tab(conn, job["id"])
    tab = conn.execute("SELECT target_id FROM open_tabs WHERE job_id = ?", (job["id"],)).fetchone()["target_id"]
    with sync_playwright() as pw:
        b = pw.chromium.connect_over_cdp(br.cdp_url(chrome_cfg))
        page = next(p for p in b.contexts[0].pages if br.target_id(p) == tab)
        assert page.input_value("#em") == "jane.doe@example.com"
        assert "Revisá lo precargado" in page.inner_text("#jh-banner")
    assert cli._queue_fill(chrome_cfg, conn, qid) == 0   # ya abierta: no abre otra
    assert conn.execute("SELECT COUNT(*) FROM open_tabs").fetchone()[0] == 1


def test_one_pending_item_per_application(conn):
    from jobhunt.prepare.pipeline import enqueue_manual
    from tests.test_delivery import _job

    job = _job(conn)
    enqueue_manual(conn, job["id"], "ats", "respuestas rechazadas por el juez", "L1", "detalle del juez")
    enqueue_manual(conn, job["id"], "ats", "campo sensible (salary): Salary", "L2", "Pestaña abierta en Chrome")
    enqueue_manual(conn, job["id"], "ats", "campo sensible (salary): Salary", "L2", "otra vez")
    rows = conn.execute("SELECT * FROM manual_queue WHERE job_id = ? AND resolved = 0", (job["id"],)).fetchall()
    assert len(rows) == 1
    assert "salary" in rows[0]["reason"] and "juez" in rows[0]["reason"]
    assert rows[0]["link"] == "L2" and rows[0]["details"].startswith("Pestaña abierta")

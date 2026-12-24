"""Avisos de agregadores resueltos al ATS de la empresa (spec outreach-delivery)."""
import json

from jobhunt.deliver.pipeline import deliver_ats
from jobhunt.deliver.resolve import match_job, norm_title, resolve_to_company_ats
from jobhunt.http import Http
from jobhunt.models import RawJob
from tests.conftest import FakeFiller, make_transport
from tests.test_delivery import _job
from jobhunt.prepare.cv import FORMAT as _CV_FORMAT

CURRENT_CV = json.dumps({"format": _CV_FORMAT})  # sigue al generador al subir FORMAT

GH_BOARD = {"jobs": [
    {"id": 101, "title": "Solutions Architect", "location": {"name": "US - Remote"}, "absolute_url": "https://www.acme.io/jobs?gh_jid=101", "content": ""},
    {"id": 102, "title": "Solutions Architect", "location": {"name": "LATAM - Remote"}, "absolute_url": "https://www.acme.io/jobs?gh_jid=102", "content": ""},
    {"id": 103, "title": "Senior Applied AI Engineer", "location": {"name": "LATAM - Remote"}, "absolute_url": "https://www.acme.io/jobs?gh_jid=103", "content": ""},
]}


def _http(board=GH_BOARD):
    extra = {"boards-api.greenhouse.io/v1/boards/acme/jobs": (200, json.dumps(board), "application/json")}
    return Http(transport=make_transport(extra=extra))


def _rj(title, location):
    return RawJob(source="greenhouse", source_id=title + location, company="Acme", title=title, location=location)


def test_norm_title():
    assert norm_title("Sr. Applied AI Engineer") == norm_title("Senior Applied AI Engineer")
    assert norm_title("Solutions Architect (LATAM)") == "solutions architect"


def test_match_prefers_role_in_argentina_scope():
    cands = [_rj("Solutions Architect", "US - Remote"), _rj("Solutions Architect", "LATAM - Remote")]
    assert match_job("Solutions Architect", "", cands).location == "LATAM - Remote"
    assert match_job("Data Engineer", "", cands) is None


def test_aggregator_job_resolves_to_greenhouse_embed(cfg, conn):
    job = _job(conn, sid="h1", company="Acme", title="Sr. Applied AI Engineer", ats="himalayas",
               apply_url="https://himalayas.app/companies/acme/jobs/sr-applied-ai-engineer")
    res = resolve_to_company_ats(conn, _http(), job)
    assert res.status == "resolved" and res.ats == "greenhouse" and res.slug == "acme"
    assert res.apply_url == "https://job-boards.greenhouse.io/embed/job_app?for=acme&token=103"
    row = conn.execute("SELECT ats, apply_url, extra FROM jobs WHERE id = ?", (job["id"],)).fetchone()
    assert row["ats"] == "greenhouse" and json.loads(row["extra"])["resolved_from"].startswith("https://himalayas.app")
    # Empresa fuera del registro con el aviso en su portal: entra sola, activa (cambio fuentes-argentina).
    row = conn.execute("SELECT status, origin, ats, slug FROM companies WHERE norm_name = 'acme'").fetchone()
    assert tuple(row) == ("active", "auto", "greenhouse", "acme") and res.registered


def test_resolved_job_is_filled_instead_of_manual(cfg, conn):
    job = _job(conn, sid="h2", company="Acme", title="Senior Applied AI Engineer", ats="himalayas",
               apply_url="https://himalayas.app/x")
    conn.execute("INSERT INTO materials(job_id, kind, content, path, judge_ok, created_at) VALUES (?, 'cv', ?, 'cv.pdf', 1, 'now')", (job["id"], CURRENT_CV))
    conn.commit()
    filler = FakeFiller()
    assert deliver_ats(conn, cfg, None, None, job, filler, http=_http()) == "shadow"
    assert filler.calls[0]["url"] == "https://job-boards.greenhouse.io/embed/job_app?for=acme&token=103"


def test_job_missing_from_board_goes_manual_with_reason(cfg, conn):
    job = _job(conn, sid="h3", company="Acme", title="Forward Deployed Engineer", ats="himalayas", apply_url="https://himalayas.app/y")
    assert deliver_ats(conn, cfg, None, None, job, FakeFiller(), http=_http()) == "manual"
    reason = conn.execute("SELECT reason FROM manual_queue WHERE job_id = ?", (job["id"],)).fetchone()["reason"]
    assert "puede estar cerrado" in reason


def test_no_board_goes_manual(cfg, conn):
    job = _job(conn, sid="g1", company="Nobody Corp", title="FDE", ats="getonbrd", apply_url="https://www.getonbrd.com/jobs/x")
    assert deliver_ats(conn, cfg, None, None, job, FakeFiller(), http=Http(transport=make_transport())) == "manual"
    reason = conn.execute("SELECT reason FROM manual_queue WHERE job_id = ?", (job["id"],)).fetchone()["reason"]
    assert reason.startswith("ATS sin adaptador (getonbrd)") and "no encontré un portal" in reason

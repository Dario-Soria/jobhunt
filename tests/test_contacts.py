"""Grupo 6: contactos (spec contact-discovery)."""
import html
import json

from jobhunt.connections import import_connections
from jobhunt.contacts import best_email_contact, classify_email, discover_contacts, email_candidates, people_from_team_pages
from jobhunt.discovery import start_run, upsert_job
from jobhunt.http import Http
from jobhunt.models import RawJob
from tests.conftest import make_transport
from tests.test_profile import CSV

TEAM_PAGES = {
    # Tres sitios con estructuras distintas de página "about/team".
    "acmevoice.ai/about": "<html><body><h1>About</h1><div><h3>Maria Lopez</h3><p>Co-founder & CEO</p></div>"
                          "<div><h3>Tom Hanks</h3><p>Head of Solutions Engineering</p></div></body></html>",
    "flowbot.io/team": "<html><body><ul><li><span>Ken Adams</span><br><span>CTO</span></li></ul></body></html>",
    "quietco.com/about": "<html><body><p>We are a small team.</p></body></html>",
}


def team_http():
    extra = {k: (200, v, "text/html") for k, v in TEAM_PAGES.items()}
    return Http(transport=make_transport(extra=extra))


def _job(conn, **kw):
    base = dict(source="hn", source_id=kw.pop("sid", "1"), company="Acme Voice", title="FDE", description="")
    base.update(kw)
    jid = upsert_job(conn, RawJob(**base), start_run(conn))[0]
    return dict(conn.execute("SELECT * FROM jobs WHERE id = ?", (jid,)).fetchone())


def test_referrals_from_connections(conn, tmp_path):
    p = tmp_path / "Connections.csv"
    p.write_text(CSV, encoding="utf-8")
    import_connections(conn, p)
    job = _job(conn, company="DevRev Inc.", title="Solutions Engineer")
    res = discover_contacts(conn, Http(transport=make_transport()), job, verify_smtp=False)
    assert [r["name"] for r in res["referrals"]] == ["Ana Pérez"]
    job2 = _job(conn, sid="2", company="Fortra", title="Consultant")
    res2 = discover_contacts(conn, Http(transport=make_transport()), job2, verify_smtp=False)
    assert res2["referrals"][0]["name"] == "Luis Gómez"


def test_no_referrals_when_nobody_works_there(conn):
    job = _job(conn, company="Nobody Corp")
    assert discover_contacts(conn, Http(transport=make_transport()), job, verify_smtp=False)["referrals"] == []


def test_published_email_from_hn_is_primary(conn):
    job = _job(conn, extra={"emails": ["jobs@acmevoice.ai", "maria@acmevoice.ai"], "hn_author": "maria"})
    discover_contacts(conn, team_http(), job, verify_smtp=False)
    best = best_email_contact(conn, job["id"])
    assert best["email"] == "maria@acmevoice.ai" and best["email_status"] == "published"


def test_team_pages_find_leaders():
    http = team_http()
    people = people_from_team_pages(http, "acmevoice.ai")
    assert ("Maria Lopez", "Co-founder & CEO") in [(p.name, p.role) for p in people]
    assert "Ken Adams" in [p.name for p in people_from_team_pages(http, "flowbot.io")]
    assert people_from_team_pages(http, "quietco.com") == []


def test_yc_founders_are_hiring_contacts(conn):
    company = {"props": {"company": {"website": "https://acmevoice.ai", "founders": [{"full_name": "Maria Lopez", "title": "Founder/CEO", "linkedin_url": "https://www.linkedin.com/in/marialopez"}]}}}
    page = f'<div data-page="{html.escape(json.dumps(company), quote=True)}"></div>'
    http = Http(transport=make_transport(extra={"ycombinator.com/companies/acme-voice": (200, page, "text/html")}))
    job = _job(conn, source="yc", url="https://www.ycombinator.com/companies/acme-voice/jobs/abc-fde")
    res = discover_contacts(conn, http, job, verify_smtp=False)
    assert res["hiring"][0]["name"] == "Maria Lopez" and res["hiring"][0]["email"].endswith("@acmevoice.ai")
    assert res["hiring"][0]["status"] == "unverified"  # deducido y sin verificar: no se envía solo


def test_email_patterns():
    assert email_candidates("María José López", "acme.ai")[:2] == ["maria@acme.ai", "maria.lopez@acme.ai"]


def test_email_classification_three_states():
    assert classify_email("a@x.com", "published") == "published"
    ok = {"reachable": True, "catch_all": False, "accepted": ["a@x.com"]}
    assert classify_email("a@x.com", "yc", ok) == "verified"
    catch_all = {"reachable": True, "catch_all": True, "accepted": []}
    assert classify_email("a@x.com", "yc", catch_all) == "unverified"
    blocked = {"reachable": False, "catch_all": None, "accepted": []}
    assert classify_email("a@x.com", "yc", blocked) == "unverified"

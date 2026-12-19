"""Fuente Indeed (vía JobSpy) con una respuesta real grabada de la API GraphQL de Indeed: sin red."""
import json
from datetime import datetime, timedelta, timezone

import pytest

import jobspy.indeed as jobspy_indeed
from jobhunt.config import load_config
from jobhunt.discovery import run_discovery, start_run
from jobhunt.models import detect_ats
from jobhunt.qualify.fulltext import fetch_description
from jobhunt.qualify.rules import apply_rules
from jobhunt.sources import SourceContext, enabled_sources, registry
from jobhunt.sources.indeed import IndeedError, IndeedSource
from tests.conftest import SRC

FIXTURE = json.loads((SRC / "indeed_graphql.json").read_text(encoding="utf-8"))


class FakeResponse:
    def __init__(self, status: int, body):
        self.status_code = status
        self._body = body

    def json(self):
        return self._body


class FakeSession:
    """Reemplaza la sesión HTTP de JobSpy: devuelve lo que diga `responder(query)` y guarda las consultas."""

    def __init__(self, responder, calls):
        self.headers = {}
        self.responder = responder
        self.calls = calls

    def post(self, url, json=None, **_):
        self.calls.append({"url": url, "query": (json or {}).get("query", ""), "headers": dict(self.headers)})
        return self.responder(self.calls[-1]["query"])


@pytest.fixture
def indeed_api(monkeypatch):
    """Instala la sesión falsa. Devuelve (calls, set_responder)."""
    calls: list[dict] = []
    state = {"responder": lambda q: FakeResponse(200, FIXTURE)}
    monkeypatch.setattr(jobspy_indeed, "RequestsRotating", lambda *a, **k: FakeSession(lambda q: state["responder"](q), calls))
    monkeypatch.setattr(IndeedSource, "pause_seconds", 0)

    def set_responder(fn):
        state["responder"] = fn

    return calls, set_responder


AR = {"searches": [{"country": "argentina", "location": "Argentina", "onsite_states": ["B", "C"]}]}


def make_ctx(cfg, http, **over):
    over.setdefault("indeed", AR)      # por defecto, solo la búsqueda de Argentina (el fixture es de Argentina)
    c = load_config(root=cfg.root, overrides={**cfg.raw, **over})
    return SourceContext(http=http, cfg=c)


def fixture_jobs():
    return [r["job"] for r in FIXTURE["data"]["jobSearch"]["results"]]


def test_indeed_is_registered_and_enabled_by_default(cfg):
    assert "indeed" in registry()
    assert any(s.name == "indeed" for s in enabled_sources(cfg))


def test_indeed_parses_real_response(cfg, http, indeed_api):
    calls, _ = indeed_api
    ctx = make_ctx(cfg, http, search_queries=["sales engineer"])
    jobs = IndeedSource().fetch(ctx)
    assert jobs and not ctx.errors
    assert len(calls) == 1
    # Pide a la API de Indeed de Argentina, con el filtro de antigüedad del lado del servidor.
    assert calls[0]["url"] == "https://apis.indeed.com/graphql"
    assert calls[0]["headers"].get("indeed-co") == "AR"
    assert 'what: "sales engineer"' in calls[0]["query"] and '"Argentina"' in calls[0]["query"]
    assert 'dateOnIndeed", start: "48h"' in calls[0]["query"]      # 36 hs del corte + 12 de margen
    for j in jobs:
        assert j.source == "indeed" and j.source_id.startswith("in-")
        assert j.company and j.title and j.description
        assert j.url.startswith("https://ar.indeed.com/viewjob?jk=")
        assert j.apply_url.startswith("http")
        assert "Argentina" in j.location
        assert j.extra["query"] == "sales engineer" and j.extra["indeed_country"] == "argentina"
        # Hora exacta de publicación (no solo el día) para el filtro de 24 hs.
        raw = next(r for r in fixture_jobs() if f"in-{r['key']}" == j.source_id)
        assert datetime.fromisoformat(j.posted_at) == datetime.fromtimestamp(raw["dateOnIndeed"] / 1000, tz=timezone.utc)


def test_indeed_apply_url_and_ats(cfg, http, indeed_api):
    jobs = {j.source_id: j for j in IndeedSource().fetch(make_ctx(cfg, http, search_queries=["sales engineer"]))}
    for raw in fixture_jobs():
        j = jobs.get(f"in-{raw['key']}")
        if j is None:
            continue
        if j.extra["apply_on_indeed"]:
            assert j.ats == "indeed" and j.apply_url == j.url
        else:
            assert "indeed.com" not in j.apply_url and j.ats == detect_ats(j.apply_url)


def test_indeed_keeps_remote_and_buenos_aires_drops_other_onsite(cfg, http, indeed_api):
    jobs = IndeedSource().fetch(make_ctx(cfg, http, search_queries=["sales engineer"]))
    kept = {j.source_id for j in jobs}
    for raw in fixture_jobs():
        city = ((raw.get("location") or {}).get("city") or "").lower()
        state = (raw.get("location") or {}).get("admin1Code")
        remote = "casa" in city or "remot" in city
        if remote or state in ("B", "C"):
            assert f"in-{raw['key']}" in kept, (city, state)
    for j in jobs:
        assert j.remote or j.extra["indeed_state"] in ("B", "C")
    assert any(j.remote for j in jobs), "el fixture debería tener al menos un remoto"


def test_without_onsite_states_keeps_everything(cfg, http, indeed_api):
    ctx = make_ctx(cfg, http, search_queries=["sales engineer"],
                   indeed={"searches": [{"country": "argentina", "location": "Argentina"}]})
    assert len(IndeedSource().fetch(ctx)) == len(fixture_jobs())


def test_indeed_jobs_from_argentina_pass_geo_rules(cfg, http, indeed_api):
    for j in IndeedSource().fetch(make_ctx(cfg, http, search_queries=["sales engineer"])):
        r = apply_rules("Sales Engineer", j.location, j.remote, j.description, j.extra, j.source)
        assert r.eligibility != "not_eligible" or "otro país" in r.reason or "Estados Unidos" in r.reason, (j.location, r)


def test_indeed_dedups_across_queries(cfg, http, indeed_api):
    calls, _ = indeed_api
    jobs = IndeedSource().fetch(make_ctx(cfg, http, search_queries=["sales engineer", "solutions engineer"]))
    assert len(calls) == 2
    assert len({j.source_id for j in jobs}) == len(jobs)


def test_blocked_by_indeed_is_an_error_not_an_empty_result(cfg, http, indeed_api):
    """JobSpy, si Indeed responde 403/429, devuelve una lista vacía sin avisar. Acá tiene que ser un error."""
    _, set_responder = indeed_api
    set_responder(lambda q: FakeResponse(429, {}))
    with pytest.raises(IndeedError, match="429"):
        IndeedSource().fetch(make_ctx(cfg, http, search_queries=["sales engineer", "solutions engineer"]))


def test_one_failed_query_is_a_partial_error(cfg, http, indeed_api):
    _, set_responder = indeed_api
    set_responder(lambda q: FakeResponse(403, {}) if "solutions engineer" in q else FakeResponse(200, FIXTURE))
    ctx = make_ctx(cfg, http, search_queries=["sales engineer", "solutions engineer"])
    jobs = IndeedSource().fetch(ctx)
    assert jobs
    assert len(ctx.errors) == 1 and "solutions engineer" in ctx.errors[0] and "403" in ctx.errors[0]


def test_graphql_error_is_reported(cfg, http, indeed_api):
    _, set_responder = indeed_api
    set_responder(lambda q: FakeResponse(200, {"errors": [{"message": "Cannot query field"}]}))
    with pytest.raises(IndeedError, match="Cannot query field"):
        IndeedSource().fetch(make_ctx(cfg, http, search_queries=["sales engineer"]))


def test_missing_jobspy_is_a_clear_error(cfg, http, monkeypatch):
    import jobhunt.sources.indeed as mod

    def boom():
        raise ImportError("No module named 'jobspy'")

    monkeypatch.setattr(mod, "_scraper_class", boom)
    with pytest.raises(IndeedError, match="JobSpy"):
        IndeedSource().fetch(make_ctx(cfg, http, search_queries=["sales engineer"]))


def test_indeed_failure_lands_in_source_runs_for_the_report(cfg, conn, http, indeed_api):
    _, set_responder = indeed_api
    set_responder(lambda q: FakeResponse(429, {}))
    run_id = start_run(conn)
    stats = run_discovery(conn, make_ctx(cfg, http, search_queries=["sales engineer"]), [IndeedSource()], run_id)
    assert any(e.startswith("indeed:") for e in stats["errors"])
    row = conn.execute("SELECT error FROM source_runs WHERE run_id = ? AND source = 'indeed'", (run_id,)).fetchone()
    assert row and "429" in row["error"]


def test_indeed_jobs_are_stored(cfg, conn, http, indeed_api):
    run_id = start_run(conn)
    stats = run_discovery(conn, make_ctx(cfg, http, search_queries=["sales engineer"]), [IndeedSource()], run_id)
    assert stats["sources"]["indeed"]["new"] > 0 and not stats["errors"]
    row = conn.execute("SELECT * FROM jobs WHERE primary_source = 'indeed' LIMIT 1").fetchone()
    assert row["url"].startswith("https://ar.indeed.com/") and row["posted_at"]


def test_indeed_urls_are_not_scraped_for_full_text(http):
    assert detect_ats("https://ar.indeed.com/viewjob?jk=abc") == "indeed"
    assert fetch_description(http, "https://ar.indeed.com/viewjob?jk=abc") == ""


def test_indeed_apply_goes_to_manual_queue_with_clear_reason(cfg, conn, profile):
    from jobhunt.deliver.pipeline import deliver_ats

    run_id = start_run(conn)
    conn.execute(
        """INSERT INTO jobs(dedup_key, company, company_norm, title, location, url, apply_url, ats, description, sources,
                            primary_source, first_seen, last_seen, extra, state)
           VALUES ('x|y', 'Acme', 'acme', 'Sales Engineer', 'Buenos Aires, B, Argentina', 'https://ar.indeed.com/viewjob?jk=1',
                   'https://ar.indeed.com/viewjob?jk=1', 'indeed', 'desc', '["indeed"]', 'indeed', '2026-01-01', '2026-01-01', '{}', 'qualified')""")
    conn.commit()
    job = dict(conn.execute("SELECT * FROM jobs WHERE dedup_key = 'x|y'").fetchone())
    assert deliver_ats(conn, cfg, profile, None, job, filler=None, http=None) == "manual"
    q = conn.execute("SELECT reason FROM manual_queue WHERE job_id = ?", (job["id"],)).fetchone()
    assert "Indeed" in q["reason"]


def mexico_fixture():
    """El fixture de Argentina pasado a México: misma forma de respuesta, otro país."""
    import copy

    data = copy.deepcopy(FIXTURE)
    for r in data["data"]["jobSearch"]["results"]:
        r["job"]["location"]["countryCode"] = "MX"
    return data


def test_default_searches_include_mexico_remote_only(cfg, http, indeed_api):
    calls, set_responder = indeed_api
    set_responder(lambda q: FakeResponse(200, FIXTURE))
    ctx = SourceContext(http=http, cfg=load_config(root=cfg.root, overrides={**cfg.raw, "search_queries": ["sales engineer"]}))
    searches = ctx.cfg.get("indeed.searches")
    assert {"country": "mexico", "location": "Mexico", "remote": True} in searches
    IndeedSource().fetch(ctx)
    assert [c["headers"].get("indeed-co") for c in calls] == ["AR", "MX"]
    # La de México pide remotos (atributo DSQF7) a Indeed; la de Argentina no (en AR ese filtro devuelve 0).
    assert "DSQF7" not in calls[0]["query"] and "DSQF7" in calls[1]["query"]


def test_remote_search_keeps_only_remote_jobs(cfg, http, indeed_api):
    _, set_responder = indeed_api
    set_responder(lambda q: FakeResponse(200, mexico_fixture()))
    ctx = make_ctx(cfg, http, search_queries=["sales engineer"],
                   indeed={"searches": [{"country": "mexico", "location": "Mexico", "remote": True}]})
    jobs = IndeedSource().fetch(ctx)
    assert jobs and all(j.remote for j in jobs)
    assert len(jobs) < len(fixture_jobs())          # el fixture tiene presenciales: quedan afuera
    assert all(j.location.endswith("Mexico") and j.extra["indeed_country"] == "mexico" for j in jobs)


def test_mexico_remote_jobs_go_to_claude_for_eligibility(cfg, http, indeed_api):
    _, set_responder = indeed_api
    set_responder(lambda q: FakeResponse(200, mexico_fixture()))
    ctx = make_ctx(cfg, http, search_queries=["sales engineer"],
                   indeed={"searches": [{"country": "mexico", "location": "Mexico", "remote": True}]})
    for j in IndeedSource().fetch(ctx):
        r = apply_rules("Sales Engineer", j.location, j.remote, j.description, j.extra, j.source)
        assert r.decision in ("ambiguous", "discard") and r.eligibility != "eligible", (j.location, r)


def test_buenos_aires_neighbourhood_outside_argentina_does_not_look_argentine(cfg, http, indeed_api):
    data = mexico_fixture()
    job = data["data"]["jobSearch"]["results"][0]["job"]
    job["location"].update({"city": "Buenos Aires", "admin1Code": "DIF"})
    _, set_responder = indeed_api
    set_responder(lambda q: FakeResponse(200, data))
    ctx = make_ctx(cfg, http, search_queries=["sales engineer"],
                   indeed={"searches": [{"country": "mexico", "location": "Mexico"}]})
    j = next(x for x in IndeedSource().fetch(ctx) if x.source_id == f"in-{job['key']}")
    assert j.location == "DIF, Mexico"
    r = apply_rules("Sales Engineer", j.location, j.remote, j.description, j.extra, j.source)
    assert r.eligibility != "eligible"
    # En Argentina, Buenos Aires se queda.
    set_responder(lambda q: FakeResponse(200, FIXTURE))
    assert any("Buenos Aires" in x.location for x in IndeedSource().fetch(make_ctx(cfg, http, search_queries=["sales engineer"])))

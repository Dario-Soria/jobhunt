"""Fuente LinkedIn (búsqueda pública vía JobSpy), sin red: la sesión HTTP de JobSpy se reemplaza por una falsa."""
from datetime import date

import pytest

import jobspy.linkedin as jobspy_linkedin
from jobhunt.config import load_config
from jobhunt.discovery import run_discovery, start_run
from jobhunt.http import Http
from jobhunt.llm import LLM
from jobhunt.qualify.fulltext import fetch_description
from jobhunt.qualify.pipeline import qualify_new_jobs
from jobhunt.qualify.rules import apply_rules
from jobhunt.sources import SourceContext, enabled_sources, registry
from jobhunt.sources.linkedin import LinkedInError, LinkedInSource, read_cursor, rotate
from tests.conftest import SRC, FakeClaude, default_responder, make_transport

TODAY = date.today().isoformat()
CARDS = [
    # (id, título, empresa, ubicación)
    ("4001", "Sr Solutions Engineer", "F5", "Buenos Aires, Buenos Aires Province, Argentina"),
    ("4002", "Preventa Sr. | Cloud & IA", "DirMOD", "Greater Buenos Aires"),
    ("4003", "Technical Account Manager", "Rabbit", "Argentina"),
    ("4004", "Forward Deployed Engineer (Python + AI) - Remote - Latin America", "FullStack", "Rosario, Santa Fe, Argentina"),
    # Títulos que la búsqueda trae y no sirven: fuera de las listas, junior, portugués.
    ("4005", "Consultor SAP HCM", "ADP", "Argentina"),
    ("4006", "Junior Solutions Engineer", "Acme", "Argentina"),
    ("4007", "Arquiteto(a) de Soluções Sênior", "GFT", "Argentina"),
]


def card(job_id, title, company, location, when=TODAY) -> str:
    return (f'<li><div class="base-card base-search-card" data-entity-urn="urn:li:jobPosting:{job_id}">'
            f'<h3 class="base-search-card__title">{title}</h3>'
            f'<h4 class="base-search-card__subtitle"><a href="https://ar.linkedin.com/company/{company.lower()}?trk=x">{company}</a></h4>'
            f'<span class="job-search-card__location">{location}</span>'
            f'<time class="job-search-card__listdate" datetime="{when}">hoy</time></div></li>')


PAGE = "\n".join(card(*c) for c in CARDS)


class FakeResponse:
    def __init__(self, status: int, text: str = "", url: str = ""):
        self.status_code, self.text, self.url = status, text, url


class FakeSession:
    def __init__(self, responder, calls):
        self.responder, self.calls, self.headers = responder, calls, {}

    def get(self, url, params=None, **_):
        self.calls.append({"url": url, "params": dict(params or {})})
        return self.responder(self.calls[-1])


@pytest.fixture
def linkedin_api(monkeypatch):
    """Instala la sesión falsa. Devuelve (calls, set_responder)."""
    calls: list[dict] = []
    state = {"responder": lambda call: FakeResponse(200, PAGE)}
    monkeypatch.setattr(jobspy_linkedin, "create_session", lambda *a, **k: FakeSession(lambda c: state["responder"](c), calls))

    def set_responder(fn):
        state["responder"] = fn

    return calls, set_responder


def make_ctx(cfg, http, queries=("solutions engineer",), **linkedin):
    li = {"searches": [{"location": "Argentina"}], "queries": list(queries), "pause_seconds": 0, **linkedin}
    return SourceContext(http=http, cfg=load_config(root=cfg.root, overrides={**cfg.raw, "linkedin": li}))


def test_linkedin_is_registered_and_enabled_by_default(cfg):
    assert "linkedin" in registry()
    assert any(s.name == "linkedin" for s in enabled_sources(cfg))


def test_public_search_without_login(cfg, http, linkedin_api):
    calls, _ = linkedin_api
    ctx = make_ctx(cfg, http)
    jobs = LinkedInSource().fetch(ctx)
    assert not ctx.errors and len(calls) == 1
    # La búsqueda pública (la que se ve sin iniciar sesión), con el filtro de antigüedad del lado del servidor.
    assert calls[0]["url"] == "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
    assert calls[0]["params"]["keywords"] == "solutions engineer" and calls[0]["params"]["location"] == "Argentina"
    assert calls[0]["params"]["f_TPR"] == f"r{48 * 3600}"      # 36 hs del corte + 12 de margen
    by_id = {j.source_id: j for j in jobs}
    assert set(by_id) == {"li-4001", "li-4002", "li-4003", "li-4004"}
    j = by_id["li-4001"]
    assert (j.source, j.ats, j.company, j.title) == ("linkedin", "linkedin", "F5", "Sr Solutions Engineer")
    assert j.url == j.apply_url == "https://www.linkedin.com/jobs/view/4001"
    assert j.location == "Buenos Aires, Buenos Aires Province, Argentina" and j.posted_at == TODAY
    assert j.description == "" and j.remote is None          # la tarjeta no trae texto ni modalidad
    assert by_id["li-4004"].remote is True                     # el título dice "Remote"
    assert j.extra["query"] == "solutions engineer" and j.extra["company_url"] == "https://ar.linkedin.com/company/f5"


def test_only_listed_titles_are_kept(cfg, http, linkedin_api):
    src = LinkedInSource()
    titles = {j.title for j in src.fetch(make_ctx(cfg, http))}
    assert "Consultor SAP HCM" not in titles and "Junior Solutions Engineer" not in titles
    assert not any("Soluções" in t for t in titles)
    assert src.last_stats["fetched"] == 7 and src.last_stats["dropped_title"] == 3 and src.last_stats["kept"] == 4


def test_jobs_are_deduplicated_across_queries(cfg, http, linkedin_api):
    calls, _ = linkedin_api
    jobs = LinkedInSource().fetch(make_ctx(cfg, http, queries=["solutions engineer", "preventa"]))
    assert len(calls) == 2 and len(jobs) == 4


def test_query_cap_and_rotation(cfg, http, linkedin_api):
    calls, _ = linkedin_api
    queries = [f"solutions engineer {i}" for i in range(15)]
    src = LinkedInSource()
    src.fetch(make_ctx(cfg, http, queries=queries, max_queries_per_run=12))
    assert len(calls) == 12 and src.last_stats["planned"] == 12 and src.last_stats["of_total"] == 15
    assert [c["params"]["keywords"] for c in calls] == queries[:12]
    # La corrida siguiente sigue por donde quedó y da la vuelta: en dos corridas se cubrieron todos.
    calls.clear()
    src.fetch(make_ctx(cfg, http, queries=queries, max_queries_per_run=12))
    assert [c["params"]["keywords"] for c in calls] == queries[12:] + queries[:9]
    assert rotate(queries[:5], 12, 2) == queries[2:5] + queries[:2] and rotate([], 12) == []


def test_next_run_starts_at_the_search_that_was_rate_limited(cfg, http, linkedin_api):
    calls, set_responder = linkedin_api
    queries = ["solutions engineer", "preventa", "sales engineer", "ai engineer"]
    set_responder(lambda call: FakeResponse(429) if call["params"]["keywords"] == "sales engineer" else FakeResponse(200, PAGE))
    ctx = make_ctx(cfg, http, queries=queries)
    LinkedInSource().fetch(ctx)
    assert [c["params"]["keywords"] for c in calls] == queries[:3]
    assert read_cursor(ctx.cfg.data_dir / "linkedin_cursor.json") == 2
    # Al día siguiente LinkedIn ya responde: arranca por la que quedó sin hacer y completa la vuelta.
    calls.clear()
    set_responder(lambda call: FakeResponse(200, PAGE))
    ctx = make_ctx(cfg, http, queries=queries)
    LinkedInSource().fetch(ctx)
    assert [c["params"]["keywords"] for c in calls] == ["sales engineer", "ai engineer", "solutions engineer", "preventa"]
    assert not ctx.errors


def test_search_cut_short_with_results_is_not_repeated(cfg, http, linkedin_api):
    """LinkedIn deja pasar la primera página y corta en la segunda: la búsqueda trajo avisos, así que la
    corrida siguiente arranca por la próxima. Si la repitiera, nunca se llegaría a los otros términos."""
    calls, set_responder = linkedin_api
    queries = ["solutions engineer", "preventa", "sales engineer"]
    # Una página llena (10 avisos) hace que JobSpy pida la siguiente: ahí LinkedIn corta.
    full = PAGE + "\n" + "\n".join(card(str(4100 + i), "Consultor SAP HCM", "ADP", "Argentina") for i in range(3))
    set_responder(lambda call: FakeResponse(429) if int(call["params"].get("start") or 0) else FakeResponse(200, full))
    ctx = make_ctx(cfg, http, queries=queries, results_per_query=30)
    src = LinkedInSource()
    jobs = src.fetch(ctx)
    assert len(jobs) == 4 and len(calls) == 2                      # página 1 y el 429 de la página 2
    assert {c["params"]["keywords"] for c in calls} == {"solutions engineer"}
    assert "quedó incompleta" in ctx.errors[0] and "no se hicieron 2 más" in ctx.errors[0]
    assert "arranca por la siguiente" in ctx.errors[0] and src.last_stats["rate_limited"]
    assert read_cursor(ctx.cfg.data_dir / "linkedin_cursor.json") == 1
    calls.clear()
    LinkedInSource().fetch(make_ctx(cfg, http, queries=queries, results_per_query=30))
    assert calls[0]["params"]["keywords"] == "preventa"
    assert read_cursor(ctx.cfg.data_dir / "linkedin_cursor.json") == 2


def test_rate_limit_stops_the_source_and_keeps_what_it_got(cfg, http, linkedin_api):
    calls, set_responder = linkedin_api
    set_responder(lambda call: FakeResponse(429) if len(calls) >= 2 else FakeResponse(200, PAGE))
    ctx = make_ctx(cfg, http, queries=["solutions engineer", "preventa", "sales engineer", "ai engineer"])
    src = LinkedInSource()
    jobs = src.fetch(ctx)
    assert len(jobs) == 4                    # lo de la primera búsqueda se conserva
    assert len(calls) == 2                   # después del 429 no se le pide nada más a LinkedIn
    assert len(ctx.errors) == 1 and "limitó el ritmo" in ctx.errors[0] and "429" in ctx.errors[0]
    assert "no se hicieron 3 búsquedas" in ctx.errors[0] and src.last_stats["rate_limited"]


def test_blocked_from_the_start_is_an_error_not_an_empty_result(cfg, http, linkedin_api):
    calls, set_responder = linkedin_api
    set_responder(lambda call: FakeResponse(429))
    with pytest.raises(LinkedInError, match="429"):
        LinkedInSource().fetch(make_ctx(cfg, http, queries=["solutions engineer", "preventa"]))
    assert len(calls) == 1


def test_unexpected_page_is_reported(cfg, http, linkedin_api):
    _, set_responder = linkedin_api
    set_responder(lambda call: FakeResponse(200, "<html><body>Sign in to continue</body></html>"))
    with pytest.raises(LinkedInError, match="blocked"):
        LinkedInSource().fetch(make_ctx(cfg, http))


def test_no_results_is_not_an_error(cfg, http, linkedin_api):
    _, set_responder = linkedin_api
    set_responder(lambda call: FakeResponse(200, jobspy_linkedin.empty_page))
    ctx = make_ctx(cfg, http, queries=["solutions engineer", "preventa"])
    assert LinkedInSource().fetch(ctx) == [] and not ctx.errors


def test_missing_queries_and_missing_jobspy_are_clear_errors(cfg, http, monkeypatch):
    with pytest.raises(LinkedInError, match="no hay búsquedas"):
        LinkedInSource().fetch(SourceContext(http=http, cfg=load_config(
            root=cfg.root, overrides={**cfg.raw, "linkedin": {"queries": []}, "search_queries": []})))
    import sys

    monkeypatch.setitem(sys.modules, "jobspy.linkedin", None)
    with pytest.raises(LinkedInError, match="JobSpy"):
        LinkedInSource().fetch(make_ctx(cfg, http))


def test_failure_lands_in_source_runs_for_the_report(cfg, conn, http, linkedin_api):
    _, set_responder = linkedin_api
    set_responder(lambda call: FakeResponse(429))
    run_id = start_run(conn)
    stats = run_discovery(conn, make_ctx(cfg, http), [LinkedInSource()], run_id)
    assert any(e.startswith("linkedin:") for e in stats["errors"])
    row = conn.execute("SELECT fetched, error FROM source_runs WHERE run_id = ? AND source = 'linkedin'", (run_id,)).fetchone()
    assert row and "429" in row["error"]


def test_rate_limit_after_some_results_is_a_partial_error_in_source_runs(cfg, conn, http, linkedin_api):
    calls, set_responder = linkedin_api
    set_responder(lambda call: FakeResponse(429) if len(calls) >= 2 else FakeResponse(200, PAGE))
    run_id = start_run(conn)
    stats = run_discovery(conn, make_ctx(cfg, http, queries=["solutions engineer", "preventa"]), [LinkedInSource()], run_id)
    assert stats["sources"]["linkedin"]["new"] == 4 and stats["sources"]["linkedin"]["partial_errors"] == 1
    row = conn.execute("SELECT fetched, error FROM source_runs WHERE run_id = ? AND source = 'linkedin'", (run_id,)).fetchone()
    assert row["fetched"] == 4 and "limitó el ritmo" in row["error"]


def test_linkedin_errors_show_up_in_the_daily_report(cfg, conn, http, linkedin_api):
    from jobhunt import report
    from jobhunt.discovery import finish_run

    calls, set_responder = linkedin_api
    set_responder(lambda call: FakeResponse(429) if len(calls) >= 2 else FakeResponse(200, PAGE))
    run_id = start_run(conn)
    stats = run_discovery(conn, make_ctx(cfg, http, queries=["solutions engineer", "preventa"]), [LinkedInSource()], run_id)
    finish_run(conn, run_id, {"discovery": stats})
    text = report.to_text(report.collect(conn, cfg))
    assert "Fuente con error: linkedin" in text and "limitó el ritmo" in text


def test_linkedin_locations_and_the_geo_rules(cfg, http, linkedin_api):
    decisions = {j.source_id: apply_rules(j.title, j.location, j.remote, "", j.extra, j.source).decision
                 for j in LinkedInSource().fetch(make_ctx(cfg, http))}
    assert decisions == {"li-4001": "pass", "li-4002": "pass", "li-4003": "pass", "li-4004": "pass"}


# ---------------------------------------------------------------- texto completo desde la página pública del aviso

POSTING = (SRC / "linkedin_posting.html").read_text(encoding="utf-8")


def posting_http(status: int = 200) -> Http:
    return Http(transport=make_transport(extra={"linkedin.com/jobs-guest/jobs/api/jobPosting/": (status, POSTING, "text/html")}))


def test_description_comes_from_the_public_posting_page(monkeypatch):
    monkeypatch.setattr("jobhunt.http.HOST_MIN_INTERVAL", {})
    http = posting_http()
    text = fetch_description(http, "https://www.linkedin.com/jobs/view/4001")
    assert len(text) > 1000 and "Employment type: Full-time" in text and "Industries:" in text
    assert "<" not in text[:200]
    # También con el formato largo de la URL ("/jobs/view/titulo-en-empresa-4001").
    assert fetch_description(http, "https://ar.linkedin.com/jobs/view/sr-solutions-engineer-at-f5-4001?trk=x") == text
    assert fetch_description(http, "https://www.linkedin.com/company/f5") == ""


def test_linkedin_host_is_throttled():
    from jobhunt.http import HOST_MIN_INTERVAL

    assert HOST_MIN_INTERVAL["www.linkedin.com"] >= 4


def test_linkedin_job_gets_its_text_before_scoring(cfg, conn, profile, http, linkedin_api, monkeypatch):
    monkeypatch.setattr("jobhunt.http.HOST_MIN_INTERVAL", {})
    run_discovery(conn, make_ctx(cfg, http), [LinkedInSource()], start_run(conn))
    claude = FakeClaude(default_responder)
    stats = qualify_new_jobs(conn, cfg, profile, LLM(cfg, conn, client=claude), posting_http())
    assert stats["scored"] == 4 and stats["no_description"] == 0
    row = conn.execute("SELECT description, state FROM jobs WHERE primary_source = 'linkedin' AND company = 'F5'").fetchone()
    assert len(row["description"]) > 1000 and row["state"] == "qualified"
    assert all("Employment type" in str(c["messages"][0]["content"]) for c in claude.calls if "recruiter. score" in c["system"].lower())


def test_unreadable_posting_is_retried_then_discarded(cfg, conn, profile, http, linkedin_api, monkeypatch):
    monkeypatch.setattr("jobhunt.http.HOST_MIN_INTERVAL", {})
    monkeypatch.setattr("time.sleep", lambda s: None)
    run_discovery(conn, make_ctx(cfg, http), [LinkedInSource()], start_run(conn))
    llm = LLM(cfg, conn, client=FakeClaude(default_responder))
    for _ in range(2):
        stats = qualify_new_jobs(conn, cfg, profile, llm, posting_http(429))
        assert stats["scored"] == 0 and stats["no_description"] == 4
    assert conn.execute("SELECT COUNT(*) FROM jobs WHERE state = 'new'").fetchone()[0] == 4
    qualify_new_jobs(conn, cfg, profile, llm, posting_http(429))
    reasons = {r[0] for r in conn.execute("SELECT state_reason FROM jobs WHERE primary_source = 'linkedin'")}
    assert reasons == {"sin descripción: no pude leer el aviso completo"}

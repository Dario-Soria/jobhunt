"""Grupo 3: recolección (spec job-discovery)."""
import pytest

from jobhunt.db import loads
from jobhunt.discovery import (active_companies, approve_company, detect_closed, propose_company, run_discovery,
                               start_run, sync_registry, upsert_job)
from jobhunt.http import Http
from jobhunt.models import RawJob
from jobhunt.sources import SourceContext
from jobhunt.sources.ats import AshbySource, GreenhouseSource, LeverSource
from jobhunt.sources.boards import (GetOnBoardSource, GetroSource, HimalayasSource, RemoteOKSource,
                                    WeWorkRemotelySource, YCSource)
from jobhunt.sources.hn import HNSource, parse_header
from tests.conftest import make_transport


def ctx_for(cfg, conn, http, **over):
    sync_registry(conn, cfg.root / "companies.yaml")
    c = cfg
    if over:
        from jobhunt.config import load_config
        c = load_config(root=cfg.root, overrides={**cfg.raw, **over})
    return SourceContext(http=http, cfg=c, companies=active_companies(conn))


def test_ats_adapters_parse_real_fixtures(cfg, conn, http):
    ctx = ctx_for(cfg, conn, http)
    for src, ats in ((GreenhouseSource(), "greenhouse"), (LeverSource(), "lever"), (AshbySource(), "ashby")):
        jobs = src.fetch(ctx)
        assert jobs, ats
        j = jobs[0]
        assert j.ats == ats and j.company and j.title and j.url.startswith("https://") and j.description
    assert {("greenhouse", "koreaiinc"), ("lever", "netomi"), ("ashby", "vapi")} <= ctx.fetched_scopes


def test_hn_parses_who_is_hiring(cfg, conn, http):
    jobs = HNSource().fetch(ctx_for(cfg, conn, http))
    assert len(jobs) >= 5
    assert all(j.url.startswith("https://news.ycombinator.com/item?id=") for j in jobs)
    assert any(j.extra.get("emails") for j in jobs) or any(j.apply_url for j in jobs)


def test_hn_header_parsing():
    h = parse_header("Acme AI (YC W25) | Forward Deployed Engineer | REMOTE (Americas) | Full-time")
    assert h["company"] == "Acme AI" and "Forward Deployed" in h["role"] and h["remote"] and "Americas" in h["location"]


def test_board_adapters_parse_real_fixtures(cfg, conn, http):
    ctx = ctx_for(cfg, conn, http, search_queries=["forward deployed engineer"], yc_roles=["sales"],
                  getro_boards=["https://jobs.drivecapital.com"])
    for src in (YCSource(), GetOnBoardSource(), HimalayasSource(), RemoteOKSource(), WeWorkRemotelySource(), GetroSource()):
        jobs = src.fetch(ctx)
        assert jobs, src.name
        assert all(j.company and j.title and j.source == src.name for j in jobs), src.name


def test_getonbrd_also_searches_its_spanish_queries(cfg, conn):
    import httpx
    from urllib.parse import unquote

    seen = []
    inner = make_transport()

    def record(request):
        seen.append(unquote(str(request.url)))
        return inner.handle_request(request)

    h = Http(transport=httpx.MockTransport(record))
    try:
        ctx = ctx_for(cfg, conn, h, search_queries=["solutions engineer", "preventa"],
                      getonbrd_queries=["ingeniero de soluciones", "preventa", " "])
        assert GetOnBoardSource().fetch(ctx)
    finally:
        h.close()
    queries = [u.split("query=")[1].split("&")[0] for u in seen]
    assert queries == ["solutions engineer", "preventa", "ingeniero de soluciones"]


def test_same_job_in_two_sources_is_one_opportunity_preferring_ats_url(conn):
    run_id = start_run(conn)
    board = RawJob(source="himalayas", source_id="h1", company="Vapi", title="Solutions Engineer", url="https://himalayas.app/x")
    ats = RawJob(source="ashby", source_id="a1", company="Vapi Inc.", title="Solutions Engineer (Remote)",
                 url="https://jobs.ashbyhq.com/vapi/1", apply_url="https://jobs.ashbyhq.com/vapi/1/application", ats="ashby")
    id1, new1 = upsert_job(conn, board, run_id)
    id2, new2 = upsert_job(conn, ats, run_id)
    assert id1 == id2 and new1 and not new2
    row = conn.execute("SELECT * FROM jobs WHERE id = ?", (id1,)).fetchone()
    assert row["url"] == "https://jobs.ashbyhq.com/vapi/1" and set(loads(row["sources"])) == {"himalayas", "ashby"}


def test_known_job_is_not_reprocessed(conn):
    j = RawJob(source="lever", source_id="x", company="Netomi", title="Partner Solutions Architect")
    r1 = start_run(conn)
    jid, new = upsert_job(conn, j, r1)
    conn.execute("UPDATE jobs SET state = 'discarded', last_seen = '2000-01-01' WHERE id = ?", (jid,))
    r2 = start_run(conn)
    jid2, new2 = upsert_job(conn, j, r2)
    row = conn.execute("SELECT * FROM jobs WHERE id = ?", (jid,)).fetchone()
    assert jid2 == jid and not new2 and row["state"] == "discarded" and row["last_seen"] > "2000-01-01"


class StubBoard(LeverSource):
    """Board completo cuyo contenido controla el test."""

    def __init__(self, titles):
        self.titles = titles

    def fetch(self, ctx):
        ctx.fetched_scopes.add((self.name, "acme"))
        return [RawJob(source="lever", source_id=t, company="Acme", title=t, extra={"scope": "acme"}) for t in self.titles]


def test_job_missing_two_runs_is_closed_and_pending_cancelled(cfg, conn, http):
    ctx = ctx_for(cfg, conn, http)
    board = StubBoard(["Solutions Engineer", "Forward Deployed Engineer"])
    run_discovery(conn, ctx, [board], start_run(conn))
    jid = conn.execute("SELECT id FROM jobs WHERE title = 'Forward Deployed Engineer'").fetchone()["id"]
    conn.execute("INSERT INTO manual_queue(job_id, channel, reason, link, created_at) VALUES (?, 'ats', 'x', 'l', 'now')", (jid,))
    conn.commit()
    board.titles = ["Solutions Engineer"]  # el aviso deja de aparecer
    run_discovery(conn, ctx, [board], start_run(conn))
    assert conn.execute("SELECT state FROM jobs WHERE id = ?", (jid,)).fetchone()["state"] == "new"  # 1 corrida: todavía no
    run_discovery(conn, ctx, [board], start_run(conn))
    assert conn.execute("SELECT state FROM jobs WHERE id = ?", (jid,)).fetchone()["state"] == "closed"
    assert conn.execute("SELECT resolved FROM manual_queue WHERE job_id = ?", (jid,)).fetchone()["resolved"] == 1
    other = conn.execute("SELECT state FROM jobs WHERE title = 'Solutions Engineer'").fetchone()["state"]
    assert other == "new"


def test_failed_scope_does_not_close_jobs(cfg, conn, http):
    ctx = ctx_for(cfg, conn, http)
    board = StubBoard(["Solutions Engineer"])
    run_discovery(conn, ctx, [board], start_run(conn))

    class Down(StubBoard):
        def fetch(self, ctx):
            raise RuntimeError("caído")

    for _ in range(3):
        run_discovery(conn, ctx, [Down([])], start_run(conn))
    assert conn.execute("SELECT state FROM jobs").fetchone()["state"] == "new"


def test_failing_source_does_not_stop_run(cfg, conn):
    http = Http(transport=make_transport(fail={"api.lever.co"}))
    ctx = ctx_for(cfg, conn, http)
    stats = run_discovery(conn, ctx, [LeverSource(), AshbySource()], start_run(conn))
    assert stats["sources"]["ashby"]["fetched"] > 0
    assert stats["sources"]["lever"]["fetched"] == 0 and stats["errors"]
    err = conn.execute("SELECT error FROM source_runs WHERE source = 'lever'").fetchone()["error"]
    assert err


def test_proposed_company_needs_approval(cfg, conn):
    sync_registry(conn, cfg.root / "companies.yaml")
    assert propose_company(conn, "Acme Voice", 2, "hn", "FDE (90)")
    assert "acme voice" not in {c["norm_name"] for c in active_companies(conn)}
    assert not propose_company(conn, "Acme Voice", 2, "hn")  # no duplica
    approve_company(conn, cfg.root / "companies.yaml", "Acme Voice", "ashby", "acmevoice", 2)
    assert "acme voice" in {c["norm_name"] for c in active_companies(conn)}
    assert "acmevoice" in (cfg.root / "companies.yaml").read_text(encoding="utf-8")


def test_same_role_per_country_keeps_argentina_variant(cfg, conn):
    from jobhunt.state import transition

    run_id = start_run(conn)
    base = dict(source="greenhouse", company="Sezzle", title="Solutions Engineer", ats="greenhouse", description="d")
    jid, new = upsert_job(conn, RawJob(source_id="1", location="Bogota, Colombia",
                                       url="https://job-boards.greenhouse.io/sezzle/jobs/1", **base), run_id)
    assert new
    transition(conn, jid, "discarded", "no elegible: ubicación (restringido a Bogota, Colombia)")
    # Otra variante no elegible no cambia nada.
    upsert_job(conn, RawJob(source_id="2", location="Mexico, Remote", url="u2", **base), run_id)
    assert conn.execute("SELECT state FROM jobs WHERE id = ?", (jid,)).fetchone()["state"] == "discarded"
    # La región LATAM supera a Colombia y reabre el aviso.
    upsert_job(conn, RawJob(source_id="3", location="Latin America", url="u3", **base), run_id)
    row = conn.execute("SELECT * FROM jobs WHERE id = ?", (jid,)).fetchone()
    assert (row["state"], row["location"], row["url"]) == ("new", "Latin America", "u3")
    # Argentina supera a LATAM; una variante peor posterior no la pisa.
    upsert_job(conn, RawJob(source_id="4", location="Argentina, Remote", url="u4", **base), run_id)
    upsert_job(conn, RawJob(source_id="5", location="Brazil, Remote", url="u5", **base), run_id)
    row = conn.execute("SELECT * FROM jobs WHERE id = ?", (jid,)).fetchone()
    assert (row["location"], row["url"], row["state"]) == ("Argentina, Remote", "u4", "new")
    assert conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 1


def test_variant_switch_replaces_location_metadata_and_ats_does_not_downgrade(cfg, conn):
    from jobhunt.qualify.rules import geo_check

    run_id = start_run(conn)
    hb = dict(source="himalayas", company="Open", title="Customer Engineer", description="d", remote=True)
    jid, _ = upsert_job(conn, RawJob(source_id="eu", location="Austria, Belgium", url="eu",
                                     extra={"location_restrictions": ["Austria", "Belgium"]}, **hb), run_id)
    upsert_job(conn, RawJob(source_id="gl", location="Argentina, Austria", url="gl",
                            extra={"location_restrictions": ["Argentina", "Austria"]}, **hb), run_id)
    row = conn.execute("SELECT * FROM jobs WHERE id = ?", (jid,)).fetchone()
    extra = loads(row["extra"])
    assert row["url"] == "gl" and extra["location_restrictions"] == ["Argentina", "Austria"]
    assert geo_check(row["location"], True, "", extra, row["primary_source"])[0] == "eligible"
    # El board del ATS con una variante de otro país no pisa la de Argentina.
    upsert_job(conn, RawJob(source="greenhouse", source_id="co", company="Open", title="Customer Engineer",
                            location="Bogota, Colombia", url="co", ats="greenhouse"), run_id)
    row = conn.execute("SELECT * FROM jobs WHERE id = ?", (jid,)).fetchone()
    assert row["url"] == "gl" and row["location"] == "Argentina, Austria"


@pytest.mark.parametrize("region,country,state,expected", [
    ("Anywhere in the World", "🇺🇸 United States of America", "", "United States of America"),
    ("Anywhere in the World", "🇺🇸 United States of America", "California", "California, United States of America"),
    ("Anywhere in the World", "", "", "Anywhere in the World"),
    ("USA Only", None, None, "USA Only"),
])
def test_wwr_location_prefers_country_over_default_region(region, country, state, expected):
    assert WeWorkRemotelySource.location(region, country, state) == expected

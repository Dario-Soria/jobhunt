"""Registro orientado a Argentina (cambio fuentes-argentina): alta automática de empresas y primera lectura."""
import json
from datetime import datetime, timedelta, timezone

from jobhunt import digest, report
from jobhunt.cli import cmd_companies
from jobhunt.deliver.resolve import resolve_to_company_ats
from jobhunt.discovery import (active_companies, propose_company, register_company, reject_company, start_run, sync_registry,
                               upsert_job)
from jobhunt.http import Http
from jobhunt.llm import LLM
from jobhunt.models import RawJob
from jobhunt.qualify.pipeline import qualify_new_jobs
from jobhunt.text import norm_company
from tests.conftest import make_transport

BOARD = {"jobs": [
    {"id": 201, "title": "Senior Solutions Engineer", "location": {"name": "Buenos Aires, Argentina"},
     "absolute_url": "https://www.acme.io/jobs?gh_jid=201", "content": ""},
    {"id": 202, "title": "Implementation Engineer", "location": {"name": "United States - Remote"},
     "absolute_url": "https://www.acme.io/jobs?gh_jid=202", "content": ""},
]}
DESC = "Build and demo AI agents for enterprise customers across Latin America. " * 8


class CountingHttp(Http):
    """Http simulado que cuenta los pedidos a los portales."""

    def __init__(self, board=BOARD, fail=None):
        extra = {"boards-api.greenhouse.io/v1/boards/acme/jobs": (200, json.dumps(board), "application/json")}
        super().__init__(transport=make_transport(extra=extra, fail=fail))
        self.probes = 0

    def get(self, url, **kw):
        self.probes += 1
        return super().get(url, **kw)


def _add(conn, **kw):
    base = dict(source="linkedin", source_id=kw.pop("sid", "li-1"), company="Acme", title="Sr. Solutions Engineer",
                location="Buenos Aires, Buenos Aires Province, Argentina", ats="linkedin", description=DESC,
                url="https://www.linkedin.com/jobs/view/1", apply_url="https://www.linkedin.com/jobs/view/1")
    base.update(kw)
    return upsert_job(conn, RawJob(**base), start_run(conn))[0]


def _company(conn, norm):
    row = conn.execute("SELECT * FROM companies WHERE norm_name = ?", (norm,)).fetchone()
    return dict(row) if row else None


# ---------------------------------------------------------------- los tres casos del alta automática

def test_posting_found_on_company_board_registers_the_company(cfg, conn, profile, fake_claude):
    jid = _add(conn)
    stats = qualify_new_jobs(conn, cfg, profile, LLM(cfg, conn, client=fake_claude), CountingHttp())
    assert stats["auto_companies"] == 1 and stats["qualified"] == 1
    c = _company(conn, "acme")
    assert (c["status"], c["origin"], c["ats"], c["slug"]) == ("active", "auto", "greenhouse", "acme")
    assert "Senior Solutions Engineer" in c["note"] and "linkedin" in c["note"]
    # La postulación apunta al portal de la empresa, y el portal se lee desde la próxima corrida.
    job = conn.execute("SELECT ats, apply_url, extra FROM jobs WHERE id = ?", (jid,)).fetchone()
    assert job["ats"] == "greenhouse" and job["apply_url"].endswith("for=acme&token=201")
    assert json.loads(job["extra"])["resolved_from"] == "https://www.linkedin.com/jobs/view/1"
    assert any(x["norm_name"] == "acme" for x in active_companies(conn))
    # No toca el archivo curado, y sincronizarlo de nuevo no la da de baja.
    assert "Acme" not in (cfg.root / "companies.yaml").read_text(encoding="utf-8")
    sync_registry(conn, cfg.root / "companies.yaml")
    assert _company(conn, "acme")["status"] == "active"


def test_board_without_the_posting_leaves_the_company_proposed(cfg, conn, profile, fake_claude):
    jid = _add(conn, title="Forward Deployed Engineer")
    stats = qualify_new_jobs(conn, cfg, profile, LLM(cfg, conn, client=fake_claude), CountingHttp())
    assert stats["auto_companies"] == 0 and stats["qualified"] == 1
    c = _company(conn, "acme")
    assert (c["status"], c["ats"], c["slug"]) == ("proposed", "greenhouse", "acme")
    assert "greenhouse/acme" in c["note"] and "Forward Deployed Engineer" in c["note"]
    assert conn.execute("SELECT ats FROM jobs WHERE id = ?", (jid,)).fetchone()["ats"] == "linkedin"
    assert not any(x["norm_name"] == "acme" for x in active_companies(conn))


def test_company_without_board_is_remembered_and_not_probed_again(cfg, conn, profile, fake_claude):
    llm = LLM(cfg, conn, client=fake_claude)
    http = CountingHttp()
    _add(conn, company="Nobody Corp", sid="li-2", url="https://www.linkedin.com/jobs/view/2")
    assert qualify_new_jobs(conn, cfg, profile, llm, http)["qualified"] == 1
    c = _company(conn, norm_company("Nobody Corp"))
    assert c["status"] == "unlisted" and not c["ats"]
    first = http.probes
    assert first >= 3
    _add(conn, company="Nobody Corp", sid="li-3", title="Solutions Architect", url="https://www.linkedin.com/jobs/view/3")
    assert qualify_new_jobs(conn, cfg, profile, llm, http)["qualified"] == 1
    assert http.probes == first                      # no se volvió a probar ningún portal
    # Al preparar o enviar tampoco: el resolvedor respeta la memoria.
    job = dict(conn.execute("SELECT * FROM jobs WHERE company = 'Nobody Corp' LIMIT 1").fetchone())
    assert resolve_to_company_ats(conn, http, job).status == "no_board" and http.probes == first
    # No es una propuesta ni aparece en el listado.
    assert not digest.collect(conn, cfg)["proposed"]


def test_unlisted_is_probed_again_after_a_month(cfg, conn):
    old = (datetime.now(timezone.utc) - timedelta(days=31)).isoformat(timespec="seconds")
    conn.execute("INSERT INTO companies(name, norm_name, status, origin, created_at) VALUES ('Acme', 'acme', 'unlisted', 'auto', ?)", (old,))
    jid = _add(conn)
    job = dict(conn.execute("SELECT * FROM jobs WHERE id = ?", (jid,)).fetchone())
    res = resolve_to_company_ats(conn, CountingHttp(), job)
    assert res.status == "resolved" and res.registered and _company(conn, "acme")["status"] == "active"


def test_portal_down_is_not_remembered_as_no_board(cfg, conn):
    jid = _add(conn, company="Flaky")
    job = dict(conn.execute("SELECT * FROM jobs WHERE id = ?", (jid,)).fetchone())
    http = CountingHttp(fail={"api.ashbyhq.com"})
    assert resolve_to_company_ats(conn, http, job).status == "no_board"
    assert _company(conn, "flaky") is None           # un portal no respondió: no se sabe, se prueba otra vez


def test_same_title_in_another_country_is_not_the_same_posting(cfg, conn, profile, fake_claude):
    """LinkedIn dice Argentina; el portal tiene el mismo título solo en EE. UU.: no se apunta a ese aviso."""
    jid = _add(conn, title="Implementation Engineer")
    stats = qualify_new_jobs(conn, cfg, profile, LLM(cfg, conn, client=fake_claude), CountingHttp())
    assert stats["auto_companies"] == 0 and stats["qualified"] == 1
    assert conn.execute("SELECT ats FROM jobs WHERE id = ?", (jid,)).fetchone()["ats"] == "linkedin"
    assert _company(conn, "acme")["status"] == "proposed"


def test_board_posting_outside_scope_discards_and_does_not_register(cfg, conn, profile, fake_claude):
    """Agregador que dice "Anywhere" y portal que dice EE. UU. (caso Grafana): se descarta antes de puntuar."""
    jid = _add(conn, source="himalayas", sid="h-1", ats="himalayas", title="Implementation Engineer", location="Anywhere",
               url="https://himalayas.app/x", apply_url="https://himalayas.app/x")
    stats = qualify_new_jobs(conn, cfg, profile, LLM(cfg, conn, client=fake_claude), CountingHttp())
    row = conn.execute("SELECT state, state_reason FROM jobs WHERE id = ?", (jid,)).fetchone()
    assert row["state"] == "discarded" and "portal de la empresa" in row["state_reason"]
    assert stats["auto_companies"] == 0 and stats["scored"] == 0
    assert _company(conn, "acme")["status"] == "proposed"


def test_rejected_and_registry_companies_are_left_alone(cfg, conn, profile, fake_claude):
    propose_company(conn, "Acme", 2, "hn")
    reject_company(conn, "Acme")
    assert not register_company(conn, "Acme", "greenhouse", "acme", None)
    assert _company(conn, "acme")["status"] == "rejected"
    # Con fila en el registro (rechazada) la calificación ni siquiera busca el portal.
    http = CountingHttp()
    _add(conn)
    qualify_new_jobs(conn, cfg, profile, LLM(cfg, conn, client=fake_claude), http)
    assert http.probes == 0 and _company(conn, "acme")["status"] == "rejected"


def test_jobs_from_supported_boards_do_not_probe(cfg, conn, profile, fake_claude):
    http = CountingHttp()
    upsert_job(conn, RawJob(source="ashby", source_id="a1", company="Somebody", title="Solutions Engineer", ats="ashby",
                            location="Remote - LATAM", remote=True, description=DESC), start_run(conn))
    assert qualify_new_jobs(conn, cfg, profile, LLM(cfg, conn, client=fake_claude), http)["qualified"] == 1
    assert http.probes == 0 and _company(conn, "somebody") is None


def test_hn_company_without_board_is_still_proposed(cfg, conn, profile, fake_claude):
    upsert_job(conn, RawJob(source="hn", source_id="hn1", company="Acme Voice", title="Forward Deployed Engineer",
                            location="REMOTE (Americas)", description=DESC,
                            extra={"header": "Acme Voice | FDE | REMOTE (Americas)"}), start_run(conn))
    stats = qualify_new_jobs(conn, cfg, profile, LLM(cfg, conn, client=fake_claude), CountingHttp())
    assert stats["proposed_companies"] == 1 and _company(conn, "acme voice")["status"] == "proposed"


# ---------------------------------------------------------------- el alta se ve

def test_auto_registration_shows_in_summaries_and_companies_list(cfg, conn, profile, fake_claude, capsys):
    _add(conn)
    _add(conn, company="Nobody Corp", sid="li-2", url="https://www.linkedin.com/jobs/view/2")
    qualify_new_jobs(conn, cfg, profile, LLM(cfg, conn, client=fake_claude), CountingHttp())
    daily = report.collect(conn, cfg)
    assert [c["name"] for c in daily["auto_companies"]] == ["Acme"]
    text = report.to_text(daily)
    assert "Empresas que sumé al registro: 1" in text and "Acme (greenhouse/acme)" in text
    assert "Empresas que sumé al registro" in report.render(daily) and "greenhouse/acme" in report.render(daily)
    data = digest.collect(conn, cfg)
    assert [c["name"] for c in data["auto_companies"]] == ["Acme"] and not data["proposed"]
    assert "Empresas que sumé al registro (1)" in digest.render(data)

    class Args:
        action = "list"

    cmd_companies(cfg, Args())
    out = capsys.readouterr().out
    assert "active*" in out and "Acme" in out and "entró sola al registro" in out
    assert "Nobody Corp" not in out and "unlisted" not in out


def test_summaries_without_auto_registrations_say_nothing(cfg, conn):
    assert "sumé al registro" not in report.to_text(report.collect(conn, cfg))
    assert "sumé al registro" not in digest.render(digest.collect(conn, cfg))


# ---------------------------------------------------------------- primera lectura de una empresa nueva

def _days_ago(days: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")


def _board_job(conn, company, sid, days, title="Solutions Engineer"):
    return upsert_job(conn, RawJob(source="ashby", source_id=sid, company=company, title=title, ats="ashby",
                                   location="Remote - LATAM", remote=True, description=DESC, posted_at=_days_ago(days)),
                      start_run(conn))[0]


def test_new_company_gets_a_longer_first_read(cfg, conn, profile, fake_claude):
    sync_registry(conn, cfg.root / "companies.yaml")          # Vapi recién sembrada
    week_old = _board_job(conn, "Vapi", "v1", 6)
    too_old = _board_job(conn, "Vapi", "v2", 20, title="Sales Engineer")
    other = _board_job(conn, "Stranger", "s1", 6)             # empresa que no está en el registro
    stats = qualify_new_jobs(conn, cfg, profile, LLM(cfg, conn, client=fake_claude))
    states = {r["id"]: r["state"] for r in conn.execute("SELECT id, state FROM jobs")}
    assert states[week_old] == "qualified"
    assert states[too_old] == "discarded" and states[other] == "discarded"
    assert stats["too_old"] == 2


def test_company_older_than_three_days_uses_the_normal_window(cfg, conn, profile, fake_claude):
    sync_registry(conn, cfg.root / "companies.yaml")
    conn.execute("UPDATE companies SET created_at = ? WHERE norm_name = 'vapi'", (_days_ago(4),))
    conn.commit()
    jid = _board_job(conn, "Vapi", "v1", 6)
    stats = qualify_new_jobs(conn, cfg, profile, LLM(cfg, conn, client=fake_claude))
    row = conn.execute("SELECT state, state_reason FROM jobs WHERE id = ?", (jid,)).fetchone()
    assert row["state"] == "discarded" and "más de 36 hs" in row["state_reason"] and stats["too_old"] == 1


def test_proposed_company_that_enters_the_registry_counts_as_new(cfg, conn, profile, fake_claude):
    conn.execute("INSERT INTO companies(name, norm_name, segment, status, origin, created_at) VALUES ('Vapi', 'vapi', 2, 'proposed', 'hn', ?)",
                 (_days_ago(40),))
    conn.commit()
    sync_registry(conn, cfg.root / "companies.yaml")          # ahora está en el archivo: pasa a activa
    first = _company(conn, "vapi")["created_at"]
    assert first > _days_ago(1)
    conn.execute("UPDATE companies SET created_at = ? WHERE norm_name = 'vapi'", (_days_ago(2),))
    conn.commit()
    sync_registry(conn, cfg.root / "companies.yaml")          # ya activa: sincronizar de nuevo no renueva la fecha
    assert _company(conn, "vapi")["created_at"] < _days_ago(1)
    jid = _board_job(conn, "Vapi", "v1", 6)
    qualify_new_jobs(conn, cfg, profile, LLM(cfg, conn, client=fake_claude))
    assert conn.execute("SELECT state FROM jobs WHERE id = ?", (jid,)).fetchone()["state"] == "qualified"


def test_auto_registered_company_also_gets_the_first_read(cfg, conn, profile, fake_claude):
    register_company(conn, "Acme", "greenhouse", "acme", None, "alta de prueba")
    jid = _board_job(conn, "Acme", "a1", 10)
    qualify_new_jobs(conn, cfg, profile, LLM(cfg, conn, client=fake_claude))
    assert conn.execute("SELECT state FROM jobs WHERE id = ?", (jid,)).fetchone()["state"] == "qualified"


def test_backlog_window_can_be_turned_off(cfg, conn, profile, fake_claude):
    from jobhunt.config import load_config

    off = load_config(root=cfg.root, overrides={**cfg.raw, "limits": {**cfg.raw["limits"], "new_company_backlog_days": 0}})
    sync_registry(conn, off.root / "companies.yaml")
    jid = _board_job(conn, "Vapi", "v1", 6)
    qualify_new_jobs(conn, off, profile, LLM(off, conn, client=fake_claude))
    assert conn.execute("SELECT state FROM jobs WHERE id = ?", (jid,)).fetchone()["state"] == "discarded"


# ------------------------------------------------------------------ intermediarias: sin corte por antigüedad

def _limits(cfg, **limits):
    from jobhunt.config import load_config

    return load_config(root=cfg.root, overrides={**cfg.raw, "limits": {**cfg.raw["limits"], **limits}})


def test_intermediary_postings_are_scored_whatever_their_age(cfg, conn, profile, fake_claude, http):
    from jobhunt.prepare.pipeline import prepare_qualified

    on = _limits(cfg, no_age_limit_companies=["Silver.dev"])
    old = _board_job(conn, "Silver.dev", "s1", 200)
    other = _board_job(conn, "Stranger", "x1", 200)
    stats = qualify_new_jobs(conn, on, profile, LLM(on, conn, client=fake_claude))
    states = {r["id"]: r["state"] for r in conn.execute("SELECT id, state FROM jobs")}
    assert states[old] == "qualified" and states[other] == "discarded" and stats["too_old"] == 1
    # La preparación tampoco lo corta por viejo (sin LLM no prepara nada: solo se mira el corte).
    assert prepare_qualified(conn, on, profile, None, http)["too_old"] == 0
    assert conn.execute("SELECT state FROM jobs WHERE id = ?", (old,)).fetchone()["state"] == "qualified"
    # Para una empresa que no está en la lista, el corte de la preparación sigue.
    assert prepare_qualified(conn, _limits(cfg, no_age_limit_companies=[]), profile, None, http)["too_old"] == 1


def test_old_postings_come_back_when_the_company_stops_being_cut(cfg, conn, profile, fake_claude):
    off = _limits(cfg, no_age_limit_companies=[])
    jid = _board_job(conn, "Coderio", "c1", 60)
    kept = _board_job(conn, "Stranger", "x1", 60)
    qualify_new_jobs(conn, off, profile, LLM(off, conn, client=fake_claude))
    assert conn.execute("SELECT state_reason FROM jobs WHERE id = ?", (jid,)).fetchone()[0].startswith("aviso publicado hace más de")
    on = _limits(cfg, no_age_limit_companies=["Coderio"])
    stats = qualify_new_jobs(conn, on, profile, LLM(on, conn, client=fake_claude))
    states = {r["id"]: r["state"] for r in conn.execute("SELECT id, state FROM jobs")}
    assert stats["reconsidered"]["age"] == 1 and states[jid] == "qualified" and states[kept] == "discarded"


def test_example_config_lists_the_intermediaries(cfg):
    from jobhunt.config import load_config
    from jobhunt.qualify.pipeline import evergreen_companies

    assert {"silver dev", "hire hangar", "truelogic", "coderio"} <= evergreen_companies(load_config())

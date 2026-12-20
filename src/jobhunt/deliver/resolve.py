"""Avisos de agregadores (Himalayas, Get on Board, RemoteOK, WWR, HN, YC…): buscar el mismo aviso en el ATS de
la empresa para llenarlo en piloto automático en lugar de derivarlo a la cola manual."""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Optional

from jobhunt.db import dumps, loads
from jobhunt.qualify.rules import role_in_argentina_scope
from jobhunt.text import norm_company

SUPPORTED = ("greenhouse", "lever", "ashby")
UNLISTED_RECHECK_DAYS = 30      # una empresa anotada "sin portal" se vuelve a probar pasado este plazo
_NAMES_ARGENTINA = re.compile(r"argentina|buenos\s+aires", re.I)

_PROBES = (
    ("ashby", "https://api.ashbyhq.com/posting-api/job-board/{slug}"),
    ("greenhouse", "https://boards-api.greenhouse.io/v1/boards/{slug}/jobs"),
    ("lever", "https://api.lever.co/v0/postings/{slug}?mode=json"),
)


@dataclass
class Resolution:
    status: str                 # resolved | not_on_board | no_board
    ats: str = ""
    slug: str = ""
    apply_url: str = ""
    matched_title: str = ""
    reason: str = ""
    location: str = ""          # la ubicación que publica la empresa en su propio portal
    registered: bool = False    # la empresa entró al registro (alta automática) con esta resolución


def slug_candidates(name: str) -> list[str]:
    base = re.sub(r"[^a-z0-9]", "", (name or "").lower())
    hyphen = re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")
    return [s for s in dict.fromkeys([base, base + "ai", hyphen, base + "hq"]) if s]


def probe_board(http, name: str) -> tuple[Optional[str], Optional[str], bool]:
    """Prueba los boards públicos de Ashby, Greenhouse y Lever con slugs derivados del nombre. Devuelve
    (ats, slug, concluyente): si no encontró nada, `concluyente` dice si todos los portales respondieron (la empresa
    no tiene portal) o si alguno falló (no se sabe)."""
    conclusive = True
    for slug in slug_candidates(name):
        for ats, url in _PROBES:
            try:
                r = http.get(url.format(slug=slug), retries=0)
                if r.status_code == 200 and (r.json() if ats == "lever" else r.json().get("jobs") is not None):
                    return ats, slug, True
                if r.status_code == 429 or r.status_code >= 500:
                    conclusive = False
            except Exception:
                conclusive = False
    return None, None, conclusive


def detect_board(http, name: str) -> tuple[Optional[str], Optional[str]]:
    ats, slug, _ = probe_board(http, name)
    return ats, slug


def _recent(iso: str, days: int) -> bool:
    try:
        dt = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return False
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - dt < timedelta(days=days)


def find_board(conn, http, company: str) -> tuple[Optional[str], Optional[str], bool]:
    """(ats, slug, está_en_el_registro). Primero el registro de empresas; si no, se prueba por nombre. A una empresa
    anotada hace poco como "sin portal" no se la vuelve a probar."""
    row = conn.execute("SELECT ats, slug, status, created_at FROM companies WHERE norm_name = ?", (norm_company(company),)).fetchone()
    if row and row["ats"] in SUPPORTED and row["slug"]:
        return row["ats"], row["slug"], True
    if row and row["status"] == "unlisted" and _recent(row["created_at"], UNLISTED_RECHECK_DAYS):
        return None, None, False
    ats, slug, conclusive = probe_board(http, company)
    if not ats and conclusive:
        from jobhunt.discovery import remember_no_board

        remember_no_board(conn, company)
    return ats, slug, False


def board_jobs(http, ats: str, slug: str, company: str) -> list:
    from jobhunt.sources.ats import AshbySource, GreenhouseSource, LeverSource

    src = {"greenhouse": GreenhouseSource, "lever": LeverSource, "ashby": AshbySource}[ats]()
    return src.board_jobs(SimpleNamespace(http=http), {"slug": slug, "name": company})


_ABBR = {"sr": "senior", "jr": "junior", "mgr": "manager", "eng": "engineer", "&": "and"}


def norm_title(t: str) -> str:
    s = (t or "").lower().replace("&", " and ")
    s = re.sub(r"\(.*?\)|\[.*?\]", " ", s)          # "(LATAM)", "[Remote]"
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return " ".join(_ABBR.get(w, w) for w in s.split())


def match_job(title: str, location: str, candidates: list) -> Optional[object]:
    """El aviso del board con el mismo título. Entre varios iguales, el que está en el ámbito de Argentina."""
    want = norm_title(title)
    exact = [c for c in candidates if norm_title(c.title) == want]
    if not exact:
        scored = sorted(((difflib.SequenceMatcher(None, want, norm_title(c.title)).ratio(), i) for i, c in enumerate(candidates)),
                        reverse=True)
        if not scored or scored[0][0] < 0.9 or (len(scored) > 1 and scored[1][0] >= scored[0][0] - 0.02):
            return None
        exact = [candidates[scored[0][1]]]
    in_scope = [c for c in exact if role_in_argentina_scope(c.location or "", c.extra or {}, c.source)]
    return (in_scope or exact)[0]


def greenhouse_apply_url(slug: str, job_id) -> str:
    # El "embed" sirve el formulario directo, aunque la empresa publique sus avisos en su propio dominio.
    return f"https://job-boards.greenhouse.io/embed/job_app?for={slug}&token={job_id}"


def resolve_to_company_ats(conn, http, job: dict) -> Resolution:
    ats, slug, registered = find_board(conn, http, job["company"])
    if not ats:
        return Resolution("no_board", reason="no encontré un portal Greenhouse, Lever o Ashby de la empresa")
    try:
        jobs = board_jobs(http, ats, slug, job["company"])
    except Exception as e:
        return Resolution("no_board", ats, slug, reason=f"no pude leer el portal {ats}/{slug}: {str(e)[:80]}")
    from jobhunt.discovery import propose_company, register_company

    seen_on = job.get("primary_source") or job.get("ats") or "otra fuente"
    m = match_job(job["title"], job.get("location") or "", jobs)
    if (m is not None and _NAMES_ARGENTINA.search(job.get("location") or "")
            and not role_in_argentina_scope(m.location or "", m.extra or {}, m.source)):
        # El aviso dice Argentina y el del portal, con el mismo título, es de otro lugar: no es el mismo aviso.
        m = None
    if m is None:
        if not registered:
            # Hay un portal con ese nombre pero sin el aviso: puede ser otra empresa. Decide el candidato.
            propose_company(conn, job["company"], job.get("segment"), "agregador",
                            f"hay un portal {ats}/{slug}, pero no tiene «{job['title']}» (visto en {seen_on})", ats=ats, slug=slug)
        return Resolution("not_on_board", ats, slug,
                          reason=f"el aviso no está en el portal {ats} de {job['company']} (puede estar cerrado)")
    apply_url = greenhouse_apply_url(slug, m.extra["job_id"]) if ats == "greenhouse" else (m.apply_url or m.url)
    extra = loads(job.get("extra"), {}) if isinstance(job.get("extra"), str) else dict(job.get("extra") or {})
    extra.update({"resolved_from": job.get("apply_url") or job.get("url"), "board": slug, "resolved_ats": ats,
                  "resolved_location": m.location})
    if ats == "greenhouse":
        extra["job_id"] = m.extra["job_id"]
    conn.execute("UPDATE jobs SET ats = ?, apply_url = ?, extra = ? WHERE id = ?", (ats, apply_url, dumps(extra), job["id"]))
    conn.commit()
    res = Resolution("resolved", ats, slug, apply_url, m.title, location=m.location or "")
    note = f"«{m.title}» visto en {seen_on} y encontrado en su portal {ats}/{slug}"
    if resolved_location_problem(res):
        # El portal ubica el puesto fuera del alcance: no es una empresa que contrate en Argentina por este aviso.
        if not registered:
            propose_company(conn, job["company"], job.get("segment"), "agregador", note, ats=ats, slug=slug)
    else:
        # Alta automática: el aviso elegible está en el portal de la empresa (la identidad se confirma por el título).
        res.registered = register_company(conn, job["company"], ats, slug, job.get("segment"), note)
    return res


def resolved_location_problem(res: Resolution) -> str:
    """Motivo para descartar si el portal real de la empresa ubica el puesto fuera del alcance (p. ej. un agregador
    dice "Anywhere in the World" y Greenhouse dice "Sweden (Remote)"); "" si no hay problema."""
    from jobhunt.qualify.rules import geo_check

    if res.status != "resolved" or not res.location.strip():
        return ""
    geo, why = geo_check(res.location, None, "", {}, res.ats)
    return f"no elegible: ubicación en el portal de la empresa ({why})" if geo == "not_eligible" else ""

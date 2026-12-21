"""Indeed, vía JobSpy (github.com/speedyapply/JobSpy, MIT).

Indeed no tiene una API pública de búsqueda: JobSpy usa la misma API GraphQL que la app móvil de Indeed. No pide
cuenta ni login. No es oficial: si Indeed la cambia, la fuente falla, y esa falla tiene que llegar al resumen por
mail (JobSpy, cuando falla, registra el error y devuelve una lista vacía, así que acá se convierte en excepción).

Se usa el scraper de Indeed de JobSpy directamente (no `scrape_jobs`), por dos motivos: `scrape_jobs` se traga los
errores, y redondea la fecha de publicación al día; acá se guarda la hora exacta para el filtro de 24 hs.
"""
from __future__ import annotations

import re
import time
from datetime import datetime, timezone
from typing import Any

from jobhunt.models import RawJob, detect_ats
from jobhunt.sources import Source, SourceContext

DEFAULT_SEARCHES = [{"country": "argentina", "location": "Argentina", "onsite_states": ["B", "C"]}]
DEFAULT_RESULTS = 50
# Ubicaciones que Indeed usa para trabajo remoto en los distintos países ("Desde casa, Argentina").
REMOTE_PLACE = re.compile(r"desde\s+casa|remot[eo]|home\s*office|teletrabajo|trabajo\s+desde\s+casa|home\s+based", re.I)


class IndeedError(RuntimeError):
    pass


def _scraper_class():
    """El scraper de Indeed de JobSpy, con la hora exacta de publicación de cada aviso."""
    from jobspy.indeed import Indeed

    class _Indeed(Indeed):
        def __init__(self) -> None:
            super().__init__()
            self.published: dict[str, int] = {}

        def _process_job(self, raw):
            if isinstance(raw, dict) and raw.get("key") and raw.get("dateOnIndeed"):
                self.published[f"in-{raw['key']}"] = int(raw["dateOnIndeed"])
            return super()._process_job(raw)

    return _Indeed


def _iso_ms(ms: int | None) -> str:
    if not ms:
        return ""
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).isoformat()


def _salary(p) -> dict[str, Any]:
    out = {k: getattr(p, k, None) for k in ("min_amount", "max_amount", "currency")}
    interval = getattr(p, "interval", None)
    out["interval"] = getattr(interval, "value", interval)
    return {k: v for k, v in out.items() if v not in (None, "")}


def _enum_value(v):
    if isinstance(v, list):
        return [_enum_value(x) for x in v]
    return getattr(v, "value", v)


AR_PLACE = re.compile(r"buenos\s+aires", re.I)


def to_raw_job(p, published_ms: int | None, search: dict, query: str) -> RawJob:
    loc = p.location
    location = loc.display_location() if loc else ""
    city = (getattr(loc, "city", "") or "") if loc else ""
    if loc and city and AR_PLACE.search(city) and str(search.get("country", "argentina")).lower() != "argentina":
        # Hay barrios "Buenos Aires" en otros países (p. ej. en Ciudad de México): sin el barrio, la ubicación no
        # parece Argentina a los filtros.
        location = loc.model_copy(update={"city": None}).display_location()
    remote = bool(p.is_remote) or bool(REMOTE_PLACE.search(city))
    direct = p.job_url_direct or ""
    salary = _salary(p)
    posted = _iso_ms(published_ms) or (p.date_posted.isoformat() if p.date_posted else "")
    return RawJob(
        source="indeed",
        source_id=str(p.id),
        company=p.company or "",
        title=p.title or "",
        location=location,
        remote=remote,
        url=p.job_url,
        # Si el aviso manda al sitio de la empresa, esa es la URL de postulación (puede ser un ATS conocido).
        # Si no, se postula dentro de Indeed ("Postularse con Indeed").
        apply_url=direct or p.job_url,
        ats=detect_ats(direct) if direct else "indeed",
        description=p.description or "",
        posted_at=posted,
        extra={
            "emails": list(p.emails or []),
            "indeed_country": search.get("country"),
            "indeed_state": (getattr(loc, "state", "") or "") if loc else "",
            "query": query,
            "salary": salary or None,
            "job_type": _enum_value(p.job_type) if p.job_type else None,
            "company_url": p.company_url_direct or p.company_url,
            "apply_on_indeed": not direct,
        },
    )


def keep_job(job: RawJob, search: dict) -> bool:
    """Con `remote: true`, solo remotos (Indeed ya los filtra; esto es por si el filtro no se aplica). Con
    `onsite_states`, un aviso presencial o híbrido solo sirve si está en esas provincias (Indeed AR: B = provincia de
    Buenos Aires, C = CABA). Los remotos se quedan siempre: la elegibilidad geográfica la decide qualify."""
    if search.get("remote") and not job.remote:
        return False
    states = [str(s).upper() for s in (search.get("onsite_states") or [])]
    if not states or job.remote:
        return True
    return str(job.extra.get("indeed_state") or "").upper() in states


class IndeedSource(Source):
    name = "indeed"
    pause_seconds = 1.0      # entre búsquedas, para no gatillar el bloqueo de Indeed

    def _config(self, ctx: SourceContext) -> tuple[list[dict], list[str], int, int | None]:
        searches = ctx.cfg.get("indeed.searches") or DEFAULT_SEARCHES
        queries = list(ctx.cfg.get("indeed.queries") or ctx.cfg.get("search_queries", []) or [])
        results = int(ctx.cfg.get("indeed.results_per_query", DEFAULT_RESULTS) or DEFAULT_RESULTS)
        # Indeed filtra por antigüedad del lado del servidor: se pide un poco más que el corte de qualify, que es
        # el que decide con la hora exacta.
        max_age = float(ctx.cfg.get("limits.max_post_age_hours", 36) or 0)
        hours_old = int(max_age + 12) if max_age else None
        return searches, queries, results, hours_old

    def search(self, search: dict, query: str, results: int, hours_old: int | None) -> tuple[list, dict[str, int], str | None]:
        from jobspy.model import ScraperInput, Site

        scraper = _scraper_class()()
        params = ScraperInput(
            site_name=[Site.INDEED],
            search_term=query,
            location=search.get("location") or None,
            country_indeed=search.get("country", "argentina"),
            is_remote=bool(search.get("remote", False)),
            distance=search.get("distance"),
            results_wanted=results,
            hours_old=hours_old,
            description_format="markdown",
            verbose=0,
        )
        posts = scraper.scrape(params)
        return posts, scraper.published, scraper.error

    def fetch(self, ctx: SourceContext) -> list[RawJob]:
        searches, queries, results, hours_old = self._config(ctx)
        if not queries:
            raise IndeedError("no hay búsquedas configuradas (indeed.queries o search_queries)")
        try:
            _scraper_class()
        except ImportError as e:
            raise IndeedError(f"falta la librería JobSpy en el entorno del agente ({e}); "
                              "instalala con: .venv\\Scripts\\python -m pip install -e .") from e
        out: list[RawJob] = []
        seen: set[str] = set()
        errors: list[str] = []
        calls = 0
        dropped = 0
        for s in searches:
            label = f"{s.get('country', 'argentina')}/{s.get('location') or ('remoto' if s.get('remote') else 'todo')}"
            for q in queries:
                if calls and self.pause_seconds:
                    time.sleep(self.pause_seconds)
                calls += 1
                try:
                    posts, published, err = self.search(s, q, results, hours_old)
                except Exception as e:      # parámetro inválido (país desconocido), error de red, etc.
                    posts, published, err = [], {}, f"{type(e).__name__}: {e}"
                if err:
                    errors.append(f"indeed {label} «{q}»: {str(err).splitlines()[0][:200]}")
                    continue
                for p in posts:
                    if str(p.id) in seen:
                        continue
                    seen.add(str(p.id))
                    j = to_raw_job(p, published.get(str(p.id)), s, q)
                    if not keep_job(j, s):
                        dropped += 1
                        continue
                    out.append(j)
        if errors and len(errors) == calls:
            # Todas las búsquedas fallaron: es la fuente entera la que está caída (o Indeed la bloqueó).
            raise IndeedError(f"fallaron las {calls} búsquedas; la primera: {errors[0]}")
        ctx.errors.extend(errors)
        self.last_stats = {"calls": calls, "errors": len(errors), "dropped_onsite": dropped, "kept": len(out)}
        return out

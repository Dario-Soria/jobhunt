"""LinkedIn: búsqueda pública de empleos, vía JobSpy (github.com/speedyapply/JobSpy, MIT).

Es la búsqueda que LinkedIn muestra sin iniciar sesión. No usa la cuenta, la sesión, las cookies ni las credenciales
del candidato (spec job-discovery): todo lo que necesite la cuenta (Easy Apply, mensajes, invitaciones) sigue siendo
manual. No es oficial: si LinkedIn la cambia o bloquea, la fuente falla, y esa falla tiene que llegar al resumen por
mail.

Tres decisiones (design del cambio fuentes-argentina):
- Solo se leen las tarjetas de la búsqueda, no la descripción: cada descripción es un pedido más y LinkedIn frena a
  los pocos pedidos seguidos. El texto lo lee `qualify/fulltext.py`, y solo para los avisos que pasaron las reglas.
- La búsqueda es laxa (en la prueba, 137 de 174 avisos no tenían nada que ver con el término): acá solo pasan los
  títulos de rol objetivo o adyacente.
- Hay un tope de búsquedas por corrida y, ante el primer límite de ritmo, no se le pide nada más a LinkedIn. La
  corrida siguiente arranca por la búsqueda que quedó sin hacer (el punto se guarda en data/linkedin_cursor.json),
  así ningún término queda siempre afuera.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Optional

from jobhunt.models import RawJob
from jobhunt.qualify.rules import portuguese_reason, role_check
from jobhunt.sources import Source, SourceContext

DEFAULT_SEARCHES = [{"location": "Argentina"}]
DEFAULT_RESULTS = 30
DEFAULT_MAX_QUERIES = 12
DEFAULT_PAUSE = 6.0
# Lo que JobSpy informa cuando LinkedIn frena o bloquea: "response status code 429 (blocked: use a proxy)",
# "unexpected page with no jobs (blocked?)".
RATE_LIMITED = re.compile(r"status code (429|403|999)|blocked|throttl", re.I)


class LinkedInError(RuntimeError):
    pass


def rotate(items: list, cap: int, start: int = 0) -> list:
    """Hasta `cap` elementos, empezando por el número `start` y dando la vuelta."""
    if not items:
        return []
    start %= len(items)
    turned = items[start:] + items[:start]
    return turned[:cap] if cap > 0 else turned


def read_cursor(path: Path) -> int:
    try:
        return int(json.loads(path.read_text(encoding="utf-8")).get("next", 0))
    except (OSError, ValueError, TypeError, AttributeError):
        return 0


def write_cursor(path: Path, value: int) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"next": value}), encoding="utf-8")
    except OSError:
        pass        # sin el archivo, la próxima corrida arranca por la primera búsqueda


def to_raw_job(p, search: dict, query: str) -> RawJob:
    location = p.location.display_location() if p.location else ""
    return RawJob(
        source="linkedin",
        source_id=str(p.id),
        company=p.company or "",
        title=p.title or "",
        location=location,
        # La tarjeta no dice la modalidad: solo se sabe "remoto" si el título o la ubicación lo dicen.
        remote=True if p.is_remote else None,
        url=p.job_url,
        # Se postula desde el aviso (Easy Apply o el link al sitio de la empresa): al enviar, el agente busca el
        # mismo aviso en el portal de la empresa y, si no está, lo deja en la cola manual.
        apply_url=p.job_url,
        ats="linkedin",
        description="",
        posted_at=p.date_posted.isoformat() if p.date_posted else "",
        extra={"query": query, "linkedin_location": search.get("location"), "company_url": p.company_url},
    )


def keep_title(title: str) -> bool:
    kind, _ = role_check(title)
    return kind in ("target", "adjacent") and not portuguese_reason(title)


class LinkedInSource(Source):
    name = "linkedin"

    def _config(self, ctx: SourceContext) -> tuple[list[dict], list[str], int, Optional[int], int, float]:
        searches = ctx.cfg.get("linkedin.searches") or DEFAULT_SEARCHES
        queries = list(ctx.cfg.get("linkedin.queries") or ctx.cfg.get("search_queries", []) or [])
        results = int(ctx.cfg.get("linkedin.results_per_query", DEFAULT_RESULTS) or DEFAULT_RESULTS)
        # LinkedIn filtra por antigüedad del lado del servidor y solo informa el día de publicación: se pide un poco
        # más que el corte de qualify.
        max_age = float(ctx.cfg.get("limits.max_post_age_hours", 36) or 0)
        hours_old = int(max_age + 12) if max_age else None
        cap = int(ctx.cfg.get("linkedin.max_queries_per_run", DEFAULT_MAX_QUERIES) or 0)
        pause = float(ctx.cfg.get("linkedin.pause_seconds", DEFAULT_PAUSE) or 0)
        return searches, queries, results, hours_old, cap, pause

    def search(self, search: dict, query: str, results: int, hours_old: Optional[int]) -> tuple[list, Optional[str]]:
        """Una búsqueda. Devuelve (avisos, error): puede haber avisos Y error si LinkedIn cortó a mitad de camino."""
        from jobspy.linkedin import LinkedIn
        from jobspy.model import ScraperInput, Site

        scraper = LinkedIn()
        params = ScraperInput(
            site_name=[Site.LINKEDIN],
            search_term=query,
            location=search.get("location") or None,
            distance=search.get("distance"),
            results_wanted=results,
            hours_old=hours_old,
            fetch_description=False,
            verbose=0,
        )
        posts = scraper.scrape(params)
        return posts, scraper.error

    def fetch(self, ctx: SourceContext) -> list[RawJob]:
        searches, queries, results, hours_old, cap, pause = self._config(ctx)
        if not queries:
            raise LinkedInError("no hay búsquedas configuradas (linkedin.queries o search_queries)")
        try:
            import jobspy.linkedin  # noqa: F401
        except ImportError as e:
            raise LinkedInError(f"falta la librería JobSpy en el entorno del agente ({e}); "
                                "instalala con: .venv\\Scripts\\python -m pip install -e .") from e
        pairs = [(s, q) for s in searches for q in queries]
        cursor_file = ctx.cfg.data_dir / "linkedin_cursor.json"
        start = read_cursor(cursor_file) % len(pairs)
        todo = rotate(pairs, cap, start)
        out: list[RawJob] = []
        seen: set[str] = set()
        errors: list[str] = []
        calls = done = fetched = off_list = 0
        limited = False
        for s, q in todo:
            if calls and pause:
                time.sleep(pause)
            calls += 1
            done = calls        # búsquedas que ya no hay que repetir en la próxima corrida
            label = f"linkedin {s.get('location') or 'sin ubicación'} «{q}»"
            try:
                posts, err = self.search(s, q, results, hours_old)
            except Exception as e:      # parámetro inválido, error de red, etc.
                posts, err = [], f"{type(e).__name__}: {e}"
            for p in posts or []:
                if str(p.id) in seen:
                    continue
                seen.add(str(p.id))
                fetched += 1
                if not keep_title(p.title or ""):
                    off_list += 1
                    continue
                out.append(to_raw_job(p, s, q))
            if err:
                first = str(err).splitlines()[0][:200]
                if RATE_LIMITED.search(first):
                    limited = True
                    left = len(todo) - calls
                    if posts:
                        # Cortó a mitad de la búsqueda pero trajo avisos: se da por hecha. Si se repitiera
                        # y LinkedIn deja pasar una sola página por corrida, nunca se llegaría a las demás.
                        errors.append(f"{label}: LinkedIn limitó el ritmo ({first}); esta búsqueda quedó incompleta "
                                      f"y no se hicieron {left} más de esta corrida (la próxima arranca por la siguiente)")
                    else:
                        done = calls - 1        # no trajo nada: la próxima corrida arranca por ella
                        errors.append(f"{label}: LinkedIn limitó el ritmo ({first}); no se hicieron "
                                      f"{left + 1} búsquedas de esta corrida (la próxima arranca por esta)")
                    break
                errors.append(f"{label}: {first}")
        write_cursor(cursor_file, (start + done) % len(pairs))
        if errors and not fetched and (limited or len(errors) == calls):
            # Ninguna búsqueda trajo nada y todas fallaron (o LinkedIn bloqueó de entrada): la fuente está caída.
            raise LinkedInError(f"fallaron las búsquedas ({calls} de {len(todo)} intentadas); la primera: {errors[0]}")
        ctx.errors.extend(errors)
        self.last_stats = {"calls": calls, "planned": len(todo), "of_total": len(pairs), "errors": len(errors),
                           "fetched": fetched, "dropped_title": off_list, "kept": len(out), "rate_limited": limited}
        return out

"""Adaptadores de fuentes de avisos (spec job-discovery, design D3)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from jobhunt.config import Config
from jobhunt.http import Http
from jobhunt.models import RawJob


@dataclass
class SourceContext:
    http: Http
    cfg: Config
    companies: list[dict] = field(default_factory=list)   # registro activo
    errors: list[str] = field(default_factory=list)       # errores parciales (p.ej. una empresa)
    fetched_scopes: set[tuple[str, str]] = field(default_factory=set)  # (source, scope) obtenidos completos


class Source:
    name: str = ""
    # True si la fuente devuelve el listado completo de un scope (board de ATS, hilo de HN):
    # sólo ahí "dejar de aparecer" significa que el aviso se cerró.
    complete_listing: bool = False

    def fetch(self, ctx: SourceContext) -> list[RawJob]:  # pragma: no cover - interfaz
        raise NotImplementedError


def registry() -> dict[str, Callable[[], Source]]:
    from jobhunt.sources.ats import AshbySource, GreenhouseSource, LeverSource
    from jobhunt.sources.boards import (
        GetOnBoardSource,
        GetroSource,
        HimalayasSource,
        RemoteOKSource,
        WeWorkRemotelySource,
        YCSource,
    )
    from jobhunt.sources.hn import HNSource
    from jobhunt.sources.indeed import IndeedSource
    from jobhunt.sources.linkedin import LinkedInSource

    return {
        "greenhouse": GreenhouseSource,
        "lever": LeverSource,
        "ashby": AshbySource,
        "hn": HNSource,
        "yc": YCSource,
        "getonbrd": GetOnBoardSource,
        "himalayas": HimalayasSource,
        "remoteok": RemoteOKSource,
        "weworkremotely": WeWorkRemotelySource,
        "getro": GetroSource,
        "indeed": IndeedSource,
        "linkedin": LinkedInSource,
    }


def enabled_sources(cfg: Config) -> list[Source]:
    return [factory() for name, factory in registry().items() if cfg.source_enabled(name)]

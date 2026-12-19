"""Modelo normalizado de aviso (spec job-discovery)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from jobhunt.text import norm_company, norm_title

# Fuentes que son el ATS original del aviso: su URL se prefiere al deduplicar.
ATS_SOURCES = ("greenhouse", "lever", "ashby")


@dataclass
class RawJob:
    source: str
    source_id: str
    company: str
    title: str
    location: str = ""
    remote: Optional[bool] = None
    url: str = ""
    apply_url: str = ""
    ats: str = ""
    description: str = ""
    posted_at: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def company_norm(self) -> str:
        return norm_company(self.company)

    @property
    def dedup_key(self) -> str:
        return f"{self.company_norm}|{norm_title(self.title)}"

    @property
    def is_ats_source(self) -> bool:
        return self.source in ATS_SOURCES


def detect_ats(url: str) -> str:
    u = (url or "").lower()
    if "greenhouse.io" in u:
        return "greenhouse"
    if "lever.co" in u:
        return "lever"
    if "ashbyhq.com" in u:
        return "ashby"
    if "myworkdayjobs" in u or "workday" in u:
        return "workday"
    if "linkedin.com" in u:
        return "linkedin"
    if "indeed.com" in u:
        return "indeed"
    if "workable.com" in u:
        return "workable"
    if "smartrecruiters" in u:
        return "smartrecruiters"
    if "workatastartup.com" in u or "ycombinator.com" in u:
        return "yc"
    if u.startswith("mailto:"):
        return "email"
    return "other" if u else ""

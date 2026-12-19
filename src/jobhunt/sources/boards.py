"""Boards con buscador o feed: YC, Get on Board, Himalayas, RemoteOK, We Work Remotely, Getro."""
from __future__ import annotations

import html
import json
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import Optional
from email.utils import parsedate_to_datetime
from urllib.parse import quote, urljoin

from jobhunt.models import RawJob, detect_ats
from jobhunt.sources import Source, SourceContext
from jobhunt.text import html_to_text


def _epoch_iso(v) -> str:
    try:
        return datetime.fromtimestamp(int(v), tz=timezone.utc).isoformat()
    except (TypeError, ValueError, OSError):
        return ""


def _queries(ctx: SourceContext, extra_key: str = "") -> list[str]:
    """search_queries más, si se pide, los términos propios de una fuente (sin repetir)."""
    qs = list(ctx.cfg.get("search_queries", []) or []) + (list(ctx.cfg.get(extra_key, []) or []) if extra_key else [])
    return list(dict.fromkeys(q.strip() for q in qs if q and q.strip()))


class YCSource(Source):
    """Páginas públicas de YC Jobs (datos en el atributo data-page)."""

    name = "yc"

    def fetch(self, ctx):
        out, seen = [], set()
        for role in ctx.cfg.get("yc_roles", []) or []:
            page = ctx.http.get_text(f"https://www.ycombinator.com/jobs/role/{role}/remote")
            m = re.search(r'data-page="([^"]+)"', page)
            if not m:
                ctx.errors.append(f"yc/{role}: sin data-page")
                continue
            props = json.loads(html.unescape(m.group(1))).get("props", {})
            for j in props.get("jobPostings", []):
                if j["id"] in seen:
                    continue
                seen.add(j["id"])
                url = urljoin("https://www.ycombinator.com", j.get("url", ""))
                company = j.get("companyName") or ""
                if not company and isinstance(j.get("company"), dict):
                    company = j["company"].get("name", "")
                company = company or re.sub(r"^/companies/([^/]+)/.*$", r"\1", j.get("url", "")).replace("-", " ").title()
                desc_bits = [
                    j.get("companyOneLiner") or "",
                    f"Location: {j.get('location', '')}",
                    f"Type: {j.get('type', '')}",
                    f"Salary: {j.get('salaryRange', '')}",
                    f"Min experience: {j.get('minExperience', '')}",
                    f"Visa: {j.get('visa', '')}",
                    f"Skills: {', '.join(j.get('skills') or [])}",
                ]
                out.append(
                    RawJob(
                        source=self.name,
                        source_id=str(j["id"]),
                        company=company,
                        title=j.get("title", ""),
                        location=j.get("location", ""),
                        remote="remote" in (j.get("location") or "").lower(),
                        url=url,
                        apply_url=url,
                        ats="yc",
                        description="\n".join(b for b in desc_bits if b and not b.endswith(": ")),
                        extra={"visa": j.get("visa"), "batch": j.get("companyBatchName"), "type": j.get("type"), "role": j.get("role"),
                               "hiring_manager": j.get("hiringManager"), "company_url": j.get("companyUrl")},
                    )
                )
        return out


class GetOnBoardSource(Source):
    """Get on Board: casi todo LATAM y en español, así que además de search_queries usa getonbrd_queries."""

    name = "getonbrd"

    def fetch(self, ctx):
        out, seen = [], set()
        for q in _queries(ctx, "getonbrd_queries"):
            url = f"https://www.getonbrd.com/api/v0/search/jobs?query={quote(q)}&per_page=50&expand=[%22company%22]"
            d = ctx.http.get_json(url)
            for item in d.get("data", []):
                if item["id"] in seen:
                    continue
                seen.add(item["id"])
                a = item.get("attributes", {})
                comp = (((a.get("company") or {}).get("data") or {}).get("attributes") or {}).get("name", "")
                desc = "\n\n".join(
                    html_to_text(a.get(k, "")) for k in ("description", "projects", "functions", "desirable", "benefits") if a.get(k)
                )
                countries = a.get("countries") or []
                out.append(
                    RawJob(
                        source=self.name,
                        source_id=item["id"],
                        company=comp,
                        title=a.get("title", ""),
                        location=", ".join(countries) if isinstance(countries, list) else str(countries),
                        remote=bool(a.get("remote")),
                        url=(item.get("links") or {}).get("public_url", ""),
                        apply_url=(item.get("links") or {}).get("public_url", ""),
                        ats="getonbrd",
                        description=desc,
                        posted_at=_epoch_iso(a.get("published_at")),
                        extra={"remote_modality": a.get("remote_modality"), "remote_zone": a.get("remote_zone"), "countries": countries},
                    )
                )
        return out


class HimalayasSource(Source):
    name = "himalayas"

    def fetch(self, ctx):
        out, seen = [], set()
        for q in _queries(ctx):
            d = ctx.http.get_json(f"https://himalayas.app/jobs/api/search?q={quote(q)}&limit=50")
            for j in d.get("jobs", []):
                gid = j.get("guid") or j.get("applicationLink")
                if not gid or gid in seen:
                    continue
                seen.add(gid)
                locs = j.get("locationRestrictions") or []
                out.append(
                    RawJob(
                        source=self.name,
                        source_id=gid,
                        company=j.get("companyName", ""),
                        title=j.get("title", ""),
                        location=", ".join(locs) if locs else "Anywhere",
                        remote=True,
                        url=j.get("guid", ""),
                        apply_url=j.get("applicationLink", ""),
                        ats="himalayas",
                        description=html_to_text(j.get("description", "")),
                        posted_at=_epoch_iso(j.get("pubDate")),
                        extra={
                            "location_restrictions": locs,
                            "timezone_restrictions": j.get("timezoneRestrictions") or [],
                            "seniority": j.get("seniority"),
                            "employment_type": j.get("employmentType"),
                            "expires_at": _epoch_iso(j.get("expiryDate")),
                        },
                    )
                )
        return out


class RemoteOKSource(Source):
    """Remote OK pide atribución: el digest enlaza al aviso en remoteok.com."""

    name = "remoteok"

    def fetch(self, ctx):
        d = ctx.http.get_json("https://remoteok.com/api")
        out = []
        for j in d[1:] if isinstance(d, list) else []:
            if not isinstance(j, dict) or not j.get("id"):
                continue
            out.append(
                RawJob(
                    source=self.name,
                    source_id=str(j["id"]),
                    company=j.get("company", ""),
                    title=j.get("position", ""),
                    location=j.get("location") or "Anywhere",
                    remote=True,
                    url=j.get("url", ""),
                    apply_url=j.get("apply_url") or j.get("url", ""),
                    ats=detect_ats(j.get("apply_url", "")) or "remoteok",
                    description=html_to_text(j.get("description", "")),
                    posted_at=j.get("date", ""),
                    extra={"tags": j.get("tags") or [], "attribution": "Remote OK"},
                )
            )
        return out


class WeWorkRemotelySource(Source):
    name = "weworkremotely"
    FEED = "https://weworkremotely.com/remote-jobs.rss"
    _FLAGS = re.compile("[\U0001F1E6-\U0001F1FF]")

    @classmethod
    def location(cls, region: str, country: Optional[str], state: Optional[str]) -> str:
        """WWR pone "Anywhere in the World" por defecto aunque el aviso tenga país (y estado) cargado: el país manda."""
        parts = [cls._FLAGS.sub("", p or "").strip() for p in (state, country)]
        parts = [p for p in parts if p]
        return ", ".join(parts) if parts else region

    def fetch(self, ctx):
        root = ET.fromstring(ctx.http.get_text(self.FEED).encode("utf-8"))
        out = []
        for it in root.iter("item"):
            title = (it.findtext("title") or "").strip()
            company, _, role = title.partition(":")
            link = (it.findtext("link") or "").strip()
            pub = it.findtext("pubDate") or ""
            try:
                posted = parsedate_to_datetime(pub).isoformat() if pub else ""
            except (TypeError, ValueError):
                posted = ""
            region = (it.findtext("region") or "").strip()
            out.append(
                RawJob(
                    source=self.name,
                    source_id=(it.findtext("guid") or link).strip(),
                    company=company.strip(),
                    title=role.strip() or title,
                    location=self.location(region, it.findtext("country"), it.findtext("state")),
                    remote=True,
                    url=link,
                    apply_url=link,
                    ats="weworkremotely",
                    description=html_to_text(it.findtext("description") or ""),
                    posted_at=posted,
                    extra={"category": it.findtext("category") or "", "region": region},
                )
            )
        return out


class GetroSource(Source):
    """Boards de portfolio de VCs hechos con Getro (datos en __NEXT_DATA__)."""

    name = "getro"
    NEXT_RE = re.compile(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', re.S)

    def fetch(self, ctx):
        out, seen = [], set()
        for board in ctx.cfg.get("getro_boards", []) or []:
            for q in _queries(ctx):
                try:
                    page = ctx.http.get_text(f"{board.rstrip('/')}/jobs?q={quote(q)}")
                except Exception as e:
                    ctx.errors.append(f"getro/{board}: {e}")
                    break
                m = self.NEXT_RE.search(page)
                if not m:
                    ctx.errors.append(f"getro/{board}: sin __NEXT_DATA__")
                    break
                state = json.loads(m.group(1)).get("props", {}).get("pageProps", {}).get("initialState", {})
                for j in (state.get("jobs") or {}).get("found") or []:
                    if j["id"] in seen:
                        continue
                    seen.add(j["id"])
                    org = j.get("organization") or {}
                    locs = j.get("searchableLocations") or []
                    mode = j.get("workMode") or ""
                    url = j.get("url", "")
                    out.append(
                        RawJob(
                            source=self.name,
                            source_id=str(j["id"]),
                            company=org.get("name", ""),
                            title=j.get("title", ""),
                            location=", ".join(locs[:6]) or mode,
                            remote=mode == "remote",
                            url=url,
                            apply_url=url,
                            ats=detect_ats(url),
                            description="",
                            posted_at=_epoch_iso(j.get("createdAt")),
                            extra={"board": board, "work_mode": mode, "org_slug": org.get("slug"), "stage": org.get("stage"), "query": q},
                        )
                    )
        return out

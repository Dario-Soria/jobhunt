"""Boards públicos de Greenhouse, Lever y Ashby sobre el registro curado."""
from __future__ import annotations

from datetime import datetime, timezone

from jobhunt.models import RawJob
from jobhunt.sources import Source, SourceContext
from jobhunt.text import html_to_text


class _ATSSource(Source):
    complete_listing = True
    ats = ""

    def board_jobs(self, ctx: SourceContext, company: dict) -> list[RawJob]:  # pragma: no cover
        raise NotImplementedError

    def fetch(self, ctx: SourceContext) -> list[RawJob]:
        companies = [c for c in ctx.companies if c.get("ats") == self.ats and c.get("slug")]
        out: list[RawJob] = []
        failures = 0
        for c in companies:
            try:
                jobs = self.board_jobs(ctx, c)
            except Exception as e:  # una empresa caída no frena la fuente
                failures += 1
                ctx.errors.append(f"{self.name}/{c['slug']}: {e}")
                continue
            ctx.fetched_scopes.add((self.name, c["slug"]))
            for j in jobs:
                j.extra.setdefault("scope", c["slug"])
                j.extra.setdefault("registry_segment", c.get("segment"))
            out.extend(jobs)
        if companies and failures == len(companies):
            raise RuntimeError(f"todas las empresas de {self.name} fallaron")
        return out


class GreenhouseSource(_ATSSource):
    name = "greenhouse"
    ats = "greenhouse"

    def board_jobs(self, ctx, company):
        d = ctx.http.get_json(f"https://boards-api.greenhouse.io/v1/boards/{company['slug']}/jobs?content=true")
        out = []
        for j in d.get("jobs", []):
            meta = {m.get("name"): m.get("value") for m in j.get("metadata") or [] if isinstance(m, dict)}
            loc = (j.get("location") or {}).get("name", "")
            loc_type = str(meta.get("Location Type") or meta.get("Workplace Type") or "")
            remote = "remote" in (loc + " " + loc_type).lower()
            absolute = j.get("absolute_url", "")
            # Empresas que publican en su propio dominio (p. ej. phdata.io/jobs?gh_jid=) embeben el formulario en un
            # iframe; el "embed" de Greenhouse sirve el mismo formulario directo.
            apply_url = absolute if "greenhouse.io" in absolute else \
                f"https://job-boards.greenhouse.io/embed/job_app?for={company['slug']}&token={j['id']}"
            out.append(
                RawJob(
                    source=self.name,
                    source_id=str(j["id"]),
                    company=j.get("company_name") or company["name"],
                    title=j.get("title", "").strip(),
                    location=loc,
                    remote=remote,
                    url=absolute,
                    apply_url=apply_url,
                    ats="greenhouse",
                    description=html_to_text(j.get("content", "")),
                    posted_at=j.get("first_published") or j.get("updated_at") or "",
                    extra={"workplace_type": loc_type, "board": company["slug"], "job_id": j["id"]},
                )
            )
        return out


class LeverSource(_ATSSource):
    name = "lever"
    ats = "lever"

    def board_jobs(self, ctx, company):
        d = ctx.http.get_json(f"https://api.lever.co/v0/postings/{company['slug']}?mode=json")
        out = []
        for j in d:
            cats = j.get("categories") or {}
            loc = cats.get("location") or ", ".join(cats.get("allLocations") or [])
            wt = j.get("workplaceType") or ""
            created = j.get("createdAt")
            posted = datetime.fromtimestamp(created / 1000, tz=timezone.utc).isoformat() if created else ""
            desc = "\n\n".join(
                x for x in [j.get("openingPlain"), j.get("descriptionPlain"), j.get("descriptionBodyPlain"), j.get("additionalPlain")] if x
            )
            for lst in j.get("lists") or []:
                desc += f"\n\n{lst.get('text', '')}\n{html_to_text(lst.get('content', ''))}"
            out.append(
                RawJob(
                    source=self.name,
                    source_id=j["id"],
                    company=company["name"],
                    title=j.get("text", "").strip(),
                    location=loc,
                    remote=(wt == "remote") or "remote" in loc.lower(),
                    url=j.get("hostedUrl", ""),
                    apply_url=j.get("applyUrl", ""),
                    ats="lever",
                    description=desc.strip(),
                    posted_at=posted,
                    extra={"workplace_type": wt, "commitment": cats.get("commitment", ""), "country": j.get("country"), "board": company["slug"]},
                )
            )
        return out


class AshbySource(_ATSSource):
    name = "ashby"
    ats = "ashby"

    def board_jobs(self, ctx, company):
        d = ctx.http.get_json(f"https://api.ashbyhq.com/posting-api/job-board/{company['slug']}?includeCompensation=true")
        out = []
        for j in d.get("jobs", []):
            if j.get("isListed") is False:
                continue
            locs = [j.get("location") or ""] + [s.get("location", "") for s in j.get("secondaryLocations") or [] if isinstance(s, dict)]
            addr = ((j.get("address") or {}).get("postalAddress") or {}).get("addressCountry", "")
            loc = " / ".join(l for l in locs if l)
            out.append(
                RawJob(
                    source=self.name,
                    source_id=j["id"],
                    company=company["name"],
                    title=j.get("title", "").strip(),
                    location=loc + (f" ({addr})" if addr and addr not in loc else ""),
                    remote=bool(j.get("isRemote")) or j.get("workplaceType") == "Remote",
                    url=j.get("jobUrl", ""),
                    apply_url=j.get("applyUrl", ""),
                    ats="ashby",
                    description=j.get("descriptionPlain") or html_to_text(j.get("descriptionHtml", "")),
                    posted_at=j.get("publishedAt", ""),
                    extra={
                        "workplace_type": j.get("workplaceType"),
                        "employment_type": j.get("employmentType"),
                        "compensation": (j.get("compensation") or {}).get("compensationTierSummary"),
                        "board": company["slug"],
                    },
                )
            )
        return out

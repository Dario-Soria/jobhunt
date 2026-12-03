"""HN "Ask HN: Who is hiring?" vía la API pública de Algolia."""
from __future__ import annotations

import html
import re

from jobhunt.models import RawJob, detect_ats
from jobhunt.sources import Source, SourceContext
from jobhunt.text import find_emails, html_to_text

SEARCH = "https://hn.algolia.com/api/v1/search_by_date?tags=story,author_whoishiring&hitsPerPage=12"
ITEM = "https://hn.algolia.com/api/v1/items/{id}"
URL_RE = re.compile(r"https?://[^\s<>\"')]+")
ROLE_WORDS = re.compile(
    r"engineer|developer|architect|scientist|manager|designer|lead|head|director|founding|sre|devops|analyst|"
    r"solutions|sales|success|support|deployed|consultant|researcher|recruiter|product|ops|marketing|account",
    re.I,
)
LOC_WORDS = re.compile(r"remote|onsite|on-site|hybrid|\b[A-Z]{2}\b|san francisco|new york|london|berlin|nyc|sf\b", re.I)


def parse_header(first_line: str) -> dict:
    parts = [p.strip() for p in first_line.split("|") if p.strip()]
    company = parts[0] if parts else ""
    company = re.sub(r"\s*\(.*?\)\s*$", "", company).strip()
    role, locs = "", []
    for p in parts[1:]:
        if len(p) > 90 or p.startswith("http"):
            continue  # frases largas o links no son rol ni ubicación
        if LOC_WORDS.search(p) and not ROLE_WORDS.search(p):
            locs.append(p)
        elif not role and ROLE_WORDS.search(p):
            role = p
        elif LOC_WORDS.search(p):
            locs.append(p)
    return {"company": company, "role": role, "location": " | ".join(locs), "remote": bool(re.search(r"remote", first_line, re.I))}


def parse_comment(c: dict, thread_id: str) -> RawJob | None:
    raw = c.get("text") or ""
    if not raw or not c.get("author"):
        return None
    first_html = re.split(r"<p>|\n", raw, maxsplit=1)[0]
    first_line = html.unescape(re.sub(r"<[^>]+>", "", first_html)).strip()
    if "|" not in first_line:
        return None
    h = parse_header(first_line)
    if not h["company"]:
        return None
    text = html_to_text(raw)
    urls = [html.unescape(u) for u in URL_RE.findall(html.unescape(raw))]
    emails = find_emails(text)
    apply = next((u for u in urls if detect_ats(u) in ("greenhouse", "lever", "ashby", "workable", "workday")), "")
    if not apply:
        apply = urls[0] if urls else (f"mailto:{emails[0]}" if emails else "")
    item_url = f"https://news.ycombinator.com/item?id={c['id']}"
    return RawJob(
        source="hn",
        source_id=str(c["id"]),
        company=h["company"],
        title=h["role"] or "(varios roles)",
        location=h["location"],
        remote=h["remote"],
        url=item_url,
        apply_url=apply,
        ats=detect_ats(apply),
        description=text,
        posted_at=c.get("created_at", ""),
        extra={"emails": emails, "urls": urls[:10], "hn_author": c.get("author"), "scope": thread_id, "header": first_line},
    )


class HNSource(Source):
    name = "hn"
    complete_listing = True
    threads = 2  # mes actual y anterior

    def fetch(self, ctx: SourceContext) -> list[RawJob]:
        hits = ctx.http.get_json(SEARCH).get("hits", [])
        threads = [h for h in hits if h.get("title", "").startswith("Ask HN: Who is hiring?")][: self.threads]
        out: list[RawJob] = []
        for t in threads:
            item = ctx.http.get_json(ITEM.format(id=t["objectID"]))
            ctx.fetched_scopes.add((self.name, str(t["objectID"])))
            for c in item.get("children") or []:
                j = parse_comment(c, str(t["objectID"]))
                if j:
                    j.extra["thread_title"] = t.get("title")
                    out.append(j)
        return out

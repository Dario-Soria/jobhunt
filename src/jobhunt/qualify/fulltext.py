"""Texto completo del aviso antes de puntuar: Getro no trae descripción y YC solo trae un resumen.
Puntuar con el título solo da notas al azar (el caso Rwazi: 72 con la descripción vacía)."""
from __future__ import annotations

import html
import json
import re

from jobhunt.models import detect_ats
from jobhunt.text import html_to_text

MIN_DESC = 300          # menos que esto no alcanza para puntuar
MAX_FETCH_ATTEMPTS = 3  # corridas seguidas sin poder leer el aviso => se descarta con el motivo a la vista

_GH = re.compile(r"greenhouse\.io/(?:embed/job_app\?for=)?([\w-]+)(?:/jobs/|&token=)(\d+)", re.I)
_LEVER = re.compile(r"jobs\.lever\.co/([\w-]+)/([0-9a-f-]{36})", re.I)
_ASHBY = re.compile(r"jobs\.ashbyhq\.com/([\w.%-]+)/([0-9a-f-]{36})", re.I)
_LINKEDIN = re.compile(r"linkedin\.com/jobs/view/(?:[^/?#]*-)?(\d+)", re.I)
_LD = re.compile(r'<script[^>]+type="application/ld\+json"[^>]*>(.*?)</script>', re.S | re.I)


def needs_description(job: dict, extra: dict) -> bool:
    if extra.get("full_description"):
        return False
    source = job.get("primary_source") or ""
    if source == "hn":           # en HN el comentario ES el aviso
        return False
    if source == "yc":           # el listado de YC solo trae un resumen armado con campos sueltos
        return True
    return len((job.get("description") or "").strip()) < MIN_DESC


def _greenhouse(http, slug: str, job_id: str) -> str:
    d = http.get_json(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs/{job_id}")
    return html_to_text(d.get("content", ""))


def _lever(http, slug: str, job_id: str) -> str:
    j = http.get_json(f"https://api.lever.co/v0/postings/{slug}/{job_id}")
    desc = "\n\n".join(x for x in [j.get("openingPlain"), j.get("descriptionPlain"), j.get("descriptionBodyPlain"),
                                   j.get("additionalPlain")] if x)
    for lst in j.get("lists") or []:
        desc += f"\n\n{lst.get('text', '')}\n{html_to_text(lst.get('content', ''))}"
    return desc.strip()


def _ashby(http, slug: str, job_id: str) -> str:
    d = http.get_json(f"https://api.ashbyhq.com/posting-api/job-board/{slug}")
    for j in d.get("jobs", []):
        if j.get("id") == job_id:
            return j.get("descriptionPlain") or html_to_text(j.get("descriptionHtml", ""))
    return ""


def _linkedin(http, job_id: str) -> str:
    """La página pública del aviso, la que LinkedIn muestra sin iniciar sesión (no usa la cuenta del candidato)."""
    from bs4 import BeautifulSoup

    page = http.get_text(f"https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{job_id}")
    soup = BeautifulSoup(page, "html.parser")
    body = soup.find("div", class_="show-more-less-html__markup")
    if body is None:
        return ""
    text = html_to_text(str(body))
    criteria = []
    for item in soup.find_all("li", class_="description__job-criteria-item"):
        head, value = item.find("h3"), item.find("span")
        if head and value:
            criteria.append(f"{head.get_text(strip=True)}: {value.get_text(strip=True)}")
    return (text + ("\n\n" + "\n".join(criteria) if criteria else "")).strip()


def _yc(page: str) -> str:
    m = re.search(r'data-page="([^"]+)"', page)
    if not m:
        return ""
    job = (json.loads(html.unescape(m.group(1))).get("props") or {}).get("job") or {}
    parts = [job.get("description") or ""]
    for label, key in (("Location", "location"), ("Visa", "visa"), ("Salary", "salaryRange"), ("Min experience", "minExperience")):
        if job.get(key):
            parts.append(f"{label}: {job[key]}")
    return "\n\n".join(p for p in parts if p).strip()


def _json_ld(page: str) -> str:
    """La mayoría de los portales (Workable, Teamtailor, Recruitee, SmartRecruiters…) publican el aviso como JobPosting."""
    for m in _LD.finditer(page):
        try:
            data = json.loads(m.group(1).strip())
        except ValueError:
            continue
        items = data if isinstance(data, list) else (data.get("@graph") or [data])
        for it in items:
            if isinstance(it, dict) and it.get("@type") == "JobPosting" and it.get("description"):
                loc = it.get("jobLocation") or it.get("applicantLocationRequirements")
                text = html_to_text(it["description"])
                return text + (f"\n\nLocation data: {json.dumps(loc, ensure_ascii=False)[:500]}" if loc else "")
    return ""


def _page_text(page: str) -> str:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(page, "html.parser")
    for t in soup(["script", "style", "nav", "header", "footer", "noscript", "svg", "form"]):
        t.decompose()
    return html_to_text(str(soup.body or soup))[:12000]


def fetch_description(http, url: str) -> str:
    """El texto completo del aviso, o "" si no se pudo leer. Puede lanzar errores de red."""
    url = url or ""
    ats = detect_ats(url)
    if ats == "linkedin":
        m = _LINKEDIN.search(url)
        return _linkedin(http, m.group(1)) if m else ""
    if ats == "indeed" or not url.startswith("http"):
        return ""          # Indeed bloquea bots: el texto ya viene de la fuente
    if ats == "greenhouse" and (m := _GH.search(url)):
        return _greenhouse(http, m.group(1), m.group(2))
    if ats == "lever" and (m := _LEVER.search(url)):
        return _lever(http, m.group(1), m.group(2))
    if ats == "ashby" and (m := _ASHBY.search(url)):
        return _ashby(http, m.group(1), m.group(2))
    page = http.get_text(url)
    if ats == "yc":
        return _yc(page)
    return _json_ld(page) or _page_text(page)

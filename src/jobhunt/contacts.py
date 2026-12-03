"""Descubrimiento de contactos: referidos y quien contrata (spec contact-discovery, design D10)."""
from __future__ import annotations

import html
import json
import random
import re
import smtplib
import socket
import sqlite3
import string
from dataclasses import dataclass
from typing import Optional
from urllib.parse import urlparse

from jobhunt.connections import connections_at
from jobhunt.db import loads, now_iso
from jobhunt.http import Http
from jobhunt.text import find_emails, html_to_text, strip_accents

GENERIC_LOCALPARTS = {"jobs", "careers", "hiring", "recruiting", "talent", "hr", "hello", "info", "team", "apply", "work", "contact"}
LEADER_TITLES = re.compile(
    r"founder|co-?founder|\bceo\b|\bcto\b|\bcoo\b|head of (solutions|customer|deployment|sales engineering|field|gtm|engineering)|"
    r"vp,? (solutions|customer|sales|engineering|field)|director,? (solutions|sales engineering|customer)|"
    r"(solutions|forward deployed|sales) engineering (manager|lead)",
    re.I,
)
ATS_HOSTS = ("greenhouse.io", "lever.co", "ashbyhq.com", "ycombinator.com", "workatastartup.com", "news.ycombinator.com",
             "linkedin.com", "getonbrd.com", "himalayas.app", "remoteok.com", "weworkremotely.com", "github.com", "twitter.com", "x.com")


@dataclass
class Person:
    name: str
    role: str = ""
    profile_url: str = ""
    origin: str = ""


# ---------------------------------------------------------------- referidos

def find_referrals(conn: sqlite3.Connection, job: dict) -> list[dict]:
    out = []
    for c in connections_at(conn, job["company_norm"]):
        name = f"{c['first_name']} {c['last_name']}".strip()
        exists = conn.execute(
            "SELECT 1 FROM contacts WHERE job_id = ? AND kind = 'referral' AND name = ?", (job["id"], name)
        ).fetchone()
        if not exists:
            conn.execute(
                """INSERT INTO contacts(job_id, company_norm, kind, name, role, email, email_status, origin, profile_url, created_at)
                   VALUES (?, ?, 'referral', ?, ?, ?, ?, 'linkedin_connections', ?, ?)""",
                (job["id"], job["company_norm"], name, c["position"], c["email"] or None,
                 "published" if c["email"] else None, c["profile_url"], now_iso()),
            )
        out.append({"name": name, "role": c["position"], "profile_url": c["profile_url"]})
    conn.commit()
    return out


# ---------------------------------------------------------------- dominio y personas

def company_domain(job: dict, extra: dict, website: str = "") -> str:
    candidates = [website] + list(extra.get("urls") or []) + [extra.get("company_url") or ""]
    for u in candidates:
        if not u:
            continue
        host = urlparse(u if "://" in u else f"https://{u}").netloc.lower()
        host = host.removeprefix("www.")
        if host and not any(host.endswith(h) for h in ATS_HOSTS):
            return host
    for e in extra.get("emails") or []:
        return e.split("@", 1)[1]
    return ""


def yc_company(http: Http, job: dict) -> dict:
    m = re.search(r"/companies/([^/]+)/", job.get("url") or "")
    if not m:
        return {}
    page = http.get_text(f"https://www.ycombinator.com/companies/{m.group(1)}")
    dm = re.search(r'data-page="([^"]+)"', page)
    if not dm:
        return {}
    return json.loads(html.unescape(dm.group(1))).get("props", {}).get("company", {}) or {}


def people_from_team_pages(http: Http, domain: str) -> list[Person]:
    out: list[Person] = []
    for path in ("/about", "/team", "/company", "/about-us"):
        try:
            r = http.get(f"https://{domain}{path}")
        except Exception:
            continue
        if r.status_code != 200 or "text/html" not in r.headers.get("content-type", ""):
            continue
        text = html_to_text(r.text)
        lines = [l.strip() for l in text.splitlines() if l.strip()]
        for i, line in enumerate(lines):
            if LEADER_TITLES.search(line) and len(line) < 80 and i > 0:
                name = lines[i - 1]
                if re.fullmatch(r"[A-ZÁÉÍÓÚÑ][\w'’.-]+(\s[A-ZÁÉÍÓÚÑ][\w'’.-]+){1,3}", name):
                    out.append(Person(name=name, role=line, origin=f"sitio:{path}"))
        if out:
            break
    return out[:5]


def people_from_github(http: Http, org_hint: str) -> list[Person]:
    """Miembros públicos de la organización de GitHub (API sin auth: 60 req/h, se usa con moderación)."""
    if not org_hint:
        return []
    try:
        r = http.get(f"https://api.github.com/orgs/{org_hint}/public_members?per_page=10")
        if r.status_code != 200:
            return []
        out = []
        for m in r.json()[:5]:
            u = http.get(m["url"])
            if u.status_code == 200:
                d = u.json()
                if d.get("name"):
                    out.append(Person(name=d["name"], role=(d.get("bio") or "")[:80], profile_url=d.get("html_url", ""), origin="github"))
        return out
    except Exception:
        return []


# ---------------------------------------------------------------- emails

def email_candidates(full_name: str, domain: str) -> list[str]:
    parts = [p for p in re.split(r"[\s-]+", strip_accents(full_name).lower()) if p.isalpha()]
    if len(parts) < 2 or not domain:
        return [f"{parts[0]}@{domain}"] if parts and domain else []
    f, l = parts[0], parts[-1]
    return [f"{f}@{domain}", f"{f}.{l}@{domain}", f"{f}{l}@{domain}", f"{f[0]}{l}@{domain}", f"{f}{l[0]}@{domain}"]


def _mx_hosts(domain: str) -> list[str]:
    try:
        import dns.resolver

        answers = dns.resolver.resolve(domain, "MX", lifetime=8)
        return [str(r.exchange).rstrip(".") for r in sorted(answers, key=lambda r: r.preference)]
    except Exception:
        return []


def smtp_check(addresses: list[str], domain: str, timeout: float = 8.0) -> dict:
    """Devuelve {'catch_all': bool|None, 'accepted': [..], 'reachable': bool}. No envía ningún mail."""
    mx = _mx_hosts(domain)
    if not mx:
        return {"catch_all": None, "accepted": [], "reachable": False, "mx": False}
    try:
        with smtplib.SMTP(mx[0], 25, timeout=timeout) as s:
            s.ehlo_or_helo_if_needed()
            s.mail("")
            rand = "".join(random.choices(string.ascii_lowercase, k=14)) + f"@{domain}"
            code, _ = s.rcpt(rand)
            catch_all = 200 <= code < 300
            accepted = []
            if not catch_all:
                for a in addresses:
                    c, _ = s.rcpt(a)
                    if 200 <= c < 300:
                        accepted.append(a)
            return {"catch_all": catch_all, "accepted": accepted, "reachable": True, "mx": True}
    except (OSError, smtplib.SMTPException, socket.timeout):
        # Muchos ISP residenciales bloquean el puerto 25: no se puede verificar.
        return {"catch_all": None, "accepted": [], "reachable": False, "mx": True}


def classify_email(email: str, origin: str, verification: Optional[dict] = None) -> str:
    if origin == "published":
        return "published"
    if verification and verification.get("reachable") and not verification.get("catch_all") and email in verification.get("accepted", []):
        return "verified"
    return "unverified"


# ---------------------------------------------------------------- orquestación

def _save_hiring(conn, job, person: Person | None, email: str | None, status: str | None, origin: str) -> None:
    exists = conn.execute(
        "SELECT 1 FROM contacts WHERE job_id = ? AND kind = 'hiring' AND COALESCE(email, '') = ? AND COALESCE(name, '') = ?",
        (job["id"], email or "", person.name if person else ""),
    ).fetchone()
    if exists:
        return
    conn.execute(
        """INSERT INTO contacts(job_id, company_norm, kind, name, role, email, email_status, origin, profile_url, created_at)
           VALUES (?, ?, 'hiring', ?, ?, ?, ?, ?, ?, ?)""",
        (job["id"], job["company_norm"], person.name if person else None, person.role if person else None,
         email, status, origin, person.profile_url if person else None, now_iso()),
    )


def discover_contacts(conn: sqlite3.Connection, http: Http, job: dict, verify_smtp: bool = True) -> dict:
    extra = loads(job["extra"], {})
    result = {"referrals": find_referrals(conn, job), "hiring": []}

    # (a) Email publicado en el aviso (HN, etc.).
    emails = [e for e in (extra.get("emails") or []) + find_emails(job.get("description") or "")[:3]]
    published = [e for e in dict.fromkeys(emails) if e.split("@")[0] not in GENERIC_LOCALPARTS] or list(dict.fromkeys(emails))
    for e in published[:2]:
        person = Person(name=extra.get("hn_author") or "", role="autor del aviso", origin="published")
        _save_hiring(conn, job, person, e, "published", "published")
        result["hiring"].append({"email": e, "status": "published"})

    # (b) YC: hiring manager y fundadores.
    website, people = "", []
    if job.get("primary_source") == "yc" or "ycombinator.com/companies" in (job.get("url") or ""):
        hm = extra.get("hiring_manager")
        if isinstance(hm, dict) and (hm.get("name") or hm.get("full_name")):
            people.append(Person(name=hm.get("name") or hm.get("full_name"), role=hm.get("title", "hiring manager"),
                                 profile_url=hm.get("linkedin_url") or "", origin="yc"))
        try:
            co = yc_company(http, job)
            website = co.get("website") or ""
            for f in co.get("founders") or []:
                people.append(Person(name=f.get("full_name", ""), role=f.get("title", ""), profile_url=f.get("linkedin_url") or "", origin="yc"))
        except Exception:
            pass
    domain = company_domain(job, extra, website)

    # (c) Páginas de equipo y GitHub de la organización.
    if not people and domain:
        people = people_from_team_pages(http, domain)
    if not people and domain and len(people) == 0 and extra.get("github_org"):
        people = people_from_github(http, extra["github_org"])

    # (d) Patrón de email + verificación.
    for p in people[:3]:
        if not p.name:
            continue
        cands = email_candidates(p.name, domain)
        if not cands:
            _save_hiring(conn, job, p, None, None, p.origin)
            continue
        ver = smtp_check(cands, domain) if verify_smtp else None
        accepted = (ver or {}).get("accepted") or []
        email = accepted[0] if accepted else cands[1] if len(cands) > 1 else cands[0]
        status = classify_email(email, p.origin, ver)
        _save_hiring(conn, job, p, email, status, p.origin)
        result["hiring"].append({"name": p.name, "role": p.role, "email": email, "status": status})
    conn.commit()
    return result


def best_email_contact(conn: sqlite3.Connection, job_id: int) -> Optional[dict]:
    r = conn.execute(
        """SELECT * FROM contacts WHERE job_id = ? AND kind = 'hiring' AND email IS NOT NULL
           ORDER BY CASE email_status WHEN 'published' THEN 0 WHEN 'verified' THEN 1 ELSE 2 END, id LIMIT 1""",
        (job_id,),
    ).fetchone()
    return dict(r) if r else None

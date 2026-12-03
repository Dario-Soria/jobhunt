"""Normalización de textos (empresas, títulos, HTML)."""
from __future__ import annotations

import html
import re
import unicodedata

from bs4 import BeautifulSoup

_COMPANY_SUFFIXES = re.compile(
    r"\b(inc|incorporated|llc|ltd|limited|corp|corporation|co|gmbh|s\.?a\.?|s\.?r\.?l\.?|plc|technologies|technology|labs|hq)\b\.?",
    re.I,
)


def strip_accents(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def norm_company(name: str | None) -> str:
    if not name:
        return ""
    s = strip_accents(name).lower()
    s = re.sub(r"\(.*?\)", " ", s)
    s = s.replace("&", " and ")
    s = _COMPANY_SUFFIXES.sub(" ", s)
    s = re.sub(r"\.(ai|io|com|co|app|dev)\b", r" \1", s)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    # "decagon ai" y "decagon" son la misma empresa para dedup/referidos.
    s = re.sub(r"\s(ai|io|hq)$", "", s)
    return s


def norm_title(title: str | None) -> str:
    if not title:
        return ""
    s = strip_accents(title).lower()
    s = re.sub(r"\(.*?\)|\[.*?\]", " ", s)
    s = re.sub(r"\b(remote|hybrid|on-?site|full[- ]?time|part[- ]?time|contract)\b", " ", s)
    s = re.sub(r"\b(sr)\b\.?", "senior", s)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def html_to_text(raw: str | None) -> str:
    if not raw:
        return ""
    if "&lt;" in raw and "<" not in raw:
        raw = html.unescape(raw)
    text = BeautifulSoup(raw, "html.parser").get_text("\n")
    text = html.unescape(text)
    text = re.sub(r"[ \t\xa0]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()


EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def find_emails(text: str) -> list[str]:
    seen: list[str] = []
    for e in EMAIL_RE.findall(text or ""):
        e = e.strip(".").lower()
        if e not in seen and not e.endswith((".png", ".jpg", ".gif")):
            seen.append(e)
    return seen

"""Asignación de segmento y prioridad (spec job-qualification)."""
from __future__ import annotations

import re
from typing import Optional

SEGMENT_NAMES = {
    1: "AI agents para CX",
    2: "Voice AI",
    3: "Automatización agéntica",
    4: "Startups YC/seed",
    5: "Part-time / contrato",
    0: "Otro",
}

VOICE = re.compile(r"voice\s+(ai|agent)|speech|text[\s-]to[\s-]speech|\btts\b|\basr\b|telephony|phone\s+agent|voice\s+platform|real[\s-]?time\s+audio", re.I)
CX = re.compile(r"customer\s+(support|service|experience)|\bcx\b|contact\s+center|help\s?desk|ticket(s|ing)?|support\s+agent", re.I)
AUTOMATION = re.compile(r"workflow\s+automation|agentic\s+automation|\bipaas\b|\brpa\b|integration\s+platform|process\s+automation|automation\s+platform", re.I)
YC_MARK = re.compile(r"\(yc\s*[swfx]\d{2}\)|y\s?combinator|\byc\s+[swfx]\d{2}\b", re.I)
PART_TIME = re.compile(r"part[\s-]?time|contract(or)?\b|freelance|fractional|hourly", re.I)
EARLY_STAGES = {"pre_seed", "seed", "series_a"}


def assign_segment(company_segment: Optional[int], title: str, description: str, source: str, extra: dict) -> int:
    candidates: list[int] = []
    if company_segment:
        candidates.append(int(company_segment))
    text = f"{title}\n{(description or '')[:8000]}"
    if VOICE.search(text):
        candidates.append(2)
    if CX.search(text) and re.search(r"\bai\b|agent|llm", text, re.I):
        candidates.append(1)
    if AUTOMATION.search(text):
        candidates.append(3)
    if source == "yc" or YC_MARK.search(text + " " + str(extra.get("header", ""))) or extra.get("stage") in EARLY_STAGES:
        candidates.append(4)
    emp = f"{extra.get('employment_type', '')} {extra.get('commitment', '')} {extra.get('type', '')} {title}"
    if PART_TIME.search(emp):
        candidates.append(5)
    real = [c for c in candidates if c]
    return min(real) if real else 0


def priority_key(segment: Optional[int], score: Optional[int]) -> tuple[int, int]:
    """Orden: segmento 1..5 primero (0 'otro' al final), luego mayor puntaje."""
    seg = segment if segment else 9
    return (seg, -(score or 0))

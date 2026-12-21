"""Elegibilidad ambigua y puntaje de encaje con el modelo chico (design D4)."""
from __future__ import annotations

from jobhunt.llm import LLM, obj
from jobhunt.profile import Profile

MAX_DESC = 24000

ELIGIBILITY_SCHEMA = obj(
    {
        "eligible": {"type": "boolean"},
        "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
        "reason": {"type": "string"},
    }
)

SCORE_SCHEMA = obj(
    {
        "score": {"type": "integer"},
        "justification": {"type": "string"},
        "matches": {"type": "array", "items": {"type": "string"}},
        "gaps": {"type": "array", "items": {"type": "string"}},
        "seniority_ok": {"type": "boolean"},
        "segment": {"type": "integer", "enum": [0, 1, 2, 3, 4, 5]},
        "customer_facing_ai_role": {"type": "boolean"},
    }
)

ELIGIBILITY_SYSTEM = (
    "You decide whether a job posting is open to a candidate who lives and works from Buenos Aires, Argentina "
    "(UTC-3), without visa sponsorship or relocation. Eligible means the posting accepts candidates in Argentina, LATAM, "
    "Latin/South America, or anywhere in the world, or only requires overlap with US time zones. Not eligible means it "
    "restricts candidates to specific countries that exclude Argentina, requires US/EU work authorization, residency or "
    "citizenship, or is on-site/hybrid anywhere other than the City of Buenos Aires or Buenos Aires Province (on-site "
    "or hybrid there is fine; on-site or hybrid in another Argentine province such as Cordoba, Santa Fe or Mendoza is "
    "not eligible, while a fully remote role open to all of Argentina is). A role based in the United States and/or "
    "Canada, or in 'North America', is not "
    "eligible. 'Americas' or 'AMER' alone is not enough: if the rest of the posting only mentions US/Canada (US states or "
    "cities, pay ranges or benefits only for the US or Canada such as 401(k), US work authorization) and never Latin "
    "America or other countries, answer not eligible. Words like 'global company' or 'international customers' say "
    "nothing about where the candidate may live. If the title, the location, a headquarters line or a pay range points "
    "to one specific country outside Latin America (for example 'Sweden', 'UK', 'Germany' or a salary only in SEK, "
    "GBP or EUR), answer not eligible, even if a job board says 'Anywhere in the World': boards often add that by "
    "default. If you are unsure whether candidates outside one specific country are accepted, answer not eligible. "
    "When the posting says only 'Remote' with no restriction or country signal anywhere in the text, answer eligible "
    "with low confidence."
)

SCORE_SYSTEM = (
    "You are a precise technical recruiter. Score how well the candidate fits the job from 0 to 100, using only the "
    "candidate facts given. 90+ = near-perfect fit, 75-89 = strong fit worth applying, 50-74 = partial, <50 = poor. "
    "The candidate targets four role families, all equally on target: (A) pre-sales and solutions engineering, "
    "(B) post-sales, implementation and delivery, (C) hands-on building of AI/LLM agents and products, (D) automation "
    "and integrations. Judge the fit against what this job asks for, whichever family it is: never lower the score "
    "because the role is internal engineering rather than customer-facing, or customer-facing rather than engineering. "
    "Weigh relevant experience, seniority and any hard requirements the candidate lacks; before listing a gap, check "
    "the candidate facts for it. Segment: 1 AI agents for customer support/CX, 2 voice AI, 3 agentic automation / "
    "iPaaS, 4 YC or seed-stage startup, 5 part-time or contract role, 0 other. Use the lowest applicable number. "
    "Write justification, matches and gaps in Spanish, briefly."
)


def _job_block(job: dict) -> str:
    desc = (job.get("description") or "")[:MAX_DESC]
    return (
        f"Company: {job['company']}\nTitle: {job['title']}\nLocation: {job.get('location') or ''}\n"
        f"Remote flag: {job.get('remote')}\nSource: {job.get('primary_source')}\n\nDescription:\n{desc}"
    )


def classify_eligibility(llm: LLM, job: dict) -> dict:
    return llm.json("small", ELIGIBILITY_SYSTEM, _job_block(job), ELIGIBILITY_SCHEMA, purpose="eligibility", max_tokens=1500, effort="low")


def score_job(llm: LLM, profile: Profile, job: dict, tier: str = "small") -> dict:
    """tier "small": el puntaje de todos los avisos. tier "medium": segunda opinión, más cuidadosa, para los que
    quedan apenas arriba del umbral (el modelo chico puntúa en escalones y le pone 72 a casi todo lo dudoso)."""
    prompt = f"<candidate>\n{profile.facts_text()}\n</candidate>\n\n<job>\n{_job_block(job)}\n</job>"
    if tier == "small":
        out = llm.json("small", SCORE_SYSTEM, prompt, SCORE_SCHEMA, purpose="score", max_tokens=3000, effort="low")
    else:
        out = llm.json(tier, SCORE_SYSTEM, prompt, SCORE_SCHEMA, purpose="score_review", max_tokens=4000, effort="medium")
    out["score"] = max(0, min(100, int(out.get("score", 0))))
    return out

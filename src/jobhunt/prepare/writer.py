"""RedacciÃ³n de respuestas, emails, borradores de LinkedIn y seguimientos (spec application-preparation)."""
from __future__ import annotations

from jobhunt.llm import LLM, obj
from jobhunt.profile import Profile

FACT_RULES = (
    "Truthfulness rules: use ONLY facts from the candidate profile (never invent experience, metrics, employers, tools, "
    "degrees or dates). Attribute each fact only to the role or project where the profile states it; never move a detail "
    "(a region, a metric, a tool) from one role to another. Today is {today}: a role whose end date has passed is a "
    "former role, so describe it in the past tense and never imply the candidate still works there. Never state or "
    "promise availability, start dates, willingness to travel or relocate, on-site or in-office attendance, salary "
    "expectations or visa / work-authorization status: only the candidate answers those."
)

BASE_SYSTEM = (
    "You write job-search materials for the candidate below. " + FACT_RULES + " Mention something concrete from the job "
    "or company; be specific, warm and direct; no buzzword filler, no flattery, no emojis, no placeholders like [Name]. "
    "If you lack a fact, leave it out."
)


def system_prompt(template: str = BASE_SYSTEM) -> str:
    from datetime import date

    return template.replace("{today}", date.today().isoformat())


def _ctx(profile: Profile, job: dict) -> str:
    return (
        f"<candidate_profile>\n{profile.facts_text()}\nLinks: LinkedIn {profile.links.linkedin} | GitHub {profile.links.github} | "
        f"Portfolio {', '.join(profile.links.portfolio)}\n</candidate_profile>\n\n"
        f"<job>\nCompany: {job['company']}\nTitle: {job['title']}\nLocation: {job.get('location') or ''}\nURL: {job.get('url') or ''}\n"
        f"{(job.get('description') or '')[:12000]}\n</job>"
    )


def _feedback(feedback: str) -> str:
    return f"\n\nA reviewer rejected the previous draft. Fix exactly these problems:\n{feedback}" if feedback else ""


EMAIL_SCHEMA = obj({"subject": {"type": "string"}, "body": {"type": "string"}})


def write_email(llm: LLM, profile: Profile, job: dict, contact: dict, feedback: str = "") -> dict:
    who = f"{contact.get('name') or 'the hiring contact'} ({contact.get('role') or 'role unknown'})"
    prompt = (
        f"{_ctx(profile, job)}\n\nWrite a short cold email to {who} about this exact role, in the language of the job "
        "posting (a posting in Spanish gets natural rioplatense Spanish). Under 150 words in the body. Reference the "
        "role by name, connect ONE concrete piece of relevant proof of work from the profile "
        "(with its link when it has one), and end with a clear ask for a short call. Greet by first name if known. "
        f"Sign as {profile.name} with the LinkedIn URL.{_feedback(feedback)}"
    )
    return llm.json("large", system_prompt(), prompt, EMAIL_SCHEMA, purpose="write_email", max_tokens=4000, effort="medium")


ANSWERS_SCHEMA = obj({"answers": {"type": "array", "items": obj({"question": {"type": "string"}, "answer": {"type": "string"}})}})


def write_answers(llm: LLM, profile: Profile, job: dict, questions: list[str], feedback: str = "") -> dict:
    qs = "\n".join(f"- {q}" for q in questions)
    prompt = (
        f"{_ctx(profile, job)}\n\nAnswer these application form questions, one answer per question, in the language of "
        f"the job posting. 60-150 words each unless the question asks for less.\n{qs}{_feedback(feedback)}"
    )
    return llm.json("large", system_prompt(), prompt, ANSWERS_SCHEMA, purpose="write_answers", max_tokens=6000, effort="medium")


MESSAGE_SCHEMA = obj({"message": {"type": "string"}})


def write_linkedin_referral(llm: LLM, profile: Profile, job: dict, connection: dict, language: str = "es", feedback: str = "") -> dict:
    lang = "Spanish (rioplatense, voseo, natural)" if language == "es" else "English"
    prompt = (
        f"{_ctx(profile, job)}\n\nWrite a LinkedIn message in {lang} to {connection['name']} ({connection.get('role') or ''}), "
        f"a 1st-degree connection who works at {job['company']}. Ask whether they would be open to referring the "
        "candidate for this specific role or pointing him to the hiring manager. Under 120 words, friendly, "
        f"make it easy to say no, include the job URL.{_feedback(feedback)}"
    )
    return llm.json("large", system_prompt(), prompt, MESSAGE_SCHEMA, purpose="write_linkedin_referral", max_tokens=3000, effort="medium")


def write_linkedin_note(llm: LLM, profile: Profile, job: dict, person: dict, feedback: str = "") -> dict:
    prompt = (
        f"{_ctx(profile, job)}\n\nWrite a LinkedIn connection-request note, in the language of the job posting, "
        f"to {person.get('name')} ({person.get('role') or ''}) at {job['company']} about this role. HARD LIMIT: 280 characters.{_feedback(feedback)}"
    )
    return llm.json("large", system_prompt(), prompt, MESSAGE_SCHEMA, purpose="write_linkedin_note", max_tokens=2000, effort="medium")


def write_followup(llm: LLM, profile: Profile, job: dict, original: str, feedback: str = "") -> dict:
    prompt = (
        f"{_ctx(profile, job)}\n\n<previous_email>\n{original}\n</previous_email>\n\nWrite a brief, polite follow-up "
        "(under 70 words) to send in the same thread, adding one new relevant detail from the profile and restating the "
        f"ask for a short call. No guilt-tripping.{_feedback(feedback)}"
    )
    return llm.json("large", system_prompt(), prompt, MESSAGE_SCHEMA, purpose="write_followup", max_tokens=2000, effort="medium")

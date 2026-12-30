"""Juez LLM con rúbrica y un único reintento (design D7)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable

from jobhunt.llm import LLM, obj
from jobhunt.profile import Profile

JUDGE_SCHEMA = obj(
    {
        "approved": {"type": "boolean"},
        "problems": {"type": "array", "items": {"type": "string"}},
        "unsupported_claims": {"type": "array", "items": {"type": "string"}},
    }
)

JUDGE_SYSTEM = (
    "You are a strict reviewer of job-application materials. Today is {today}. Approve ONLY if all hold: (1) truthfulness: "
    "every claim about the candidate is supported by the candidate profile facts and attributed to the right role or "
    "project, and nothing implies the candidate currently holds a role whose end date has passed (present tense like "
    "'At X I lead...' for a former role is an unsupported claim), and nothing states or promises availability, start "
    "dates, travel, relocation, on-site attendance, salary or visa status (each of those is an unsupported claim); "
    "list any unsupported claim verbatim; "
    "(2) specificity: it references something concrete about this company or role; (3) correct names: company, role and "
    "recipient names match the job and contact given; (4) tone: professional, warm, no flattery, no filler, no "
    "placeholders; (5) length and format constraints given are met. Reject otherwise and list concrete, fixable problems."
)

LIMITS = {
    "email": "Body under 150 words; must include a clear ask for a call.",
    "answers": "Each answer directly answers its question.",
    "linkedin_referral": "Under 120 words; includes the job URL; easy to decline.",
    "linkedin_note": "At most 300 characters.",
    "followup": "Under 70 words.",
    "cv": (
        "This is a resume. The opening section is printed under the heading 'Why <company> should hire me'. Reject if: "
        "(a) the opening section does not reference something concrete from this job posting, or could be sent unchanged "
        "to a different company; (b) it states anything about the company (mission, values, product, customers) that the "
        "job posting does not say; (c) there is any spelling or typing error anywhere, naming the word; (d) any experience "
        "or project bullet is written in the first person (I, my, we, our), quoting the bullet. First person IS allowed in "
        "the opening section; (e) the Skills line lists anything that is not a technology, tool, language, platform or "
        "technical domain: a company name, a process, a methodology, a soft skill or a job function, naming each item. "
        "Bullets and certifications are copied from the profile: do not reject them for being generic, and do not ask for "
        "the opening section to mention more of them. Also reject if (f) the opening section makes the role, job, "
        "posting or project the subject of something only a person does (for example 'This role picks the best "
        "model'), quoting it."
    ),
}


@dataclass
class Verdict:
    approved: bool
    problems: list[str] = field(default_factory=list)
    unsupported: list[str] = field(default_factory=list)

    @property
    def notes(self) -> str:
        return "\n".join([*self.problems, *(f"No respaldado: {u}" for u in self.unsupported)])


def judge(llm: LLM, profile: Profile, job: dict, kind: str, text: str, recipient: str = "") -> Verdict:
    prompt = (
        f"<candidate_profile_facts>\n{profile.facts_text()}\n</candidate_profile_facts>\n\n"
        f"<job>\nCompany: {job['company']}\nTitle: {job['title']}\n{(job.get('description') or '')[:6000]}\n</job>\n\n"
        f"<material kind=\"{kind}\" recipient=\"{recipient}\">\n{text}\n</material>\n\nConstraints: {LIMITS.get(kind, '')}"
    )
    from datetime import date

    system = JUDGE_SYSTEM.replace("{today}", date.today().isoformat())
    out = llm.json("large", system, prompt, JUDGE_SCHEMA, purpose=f"judge_{kind}", max_tokens=3000, effort="high")
    v = Verdict(bool(out["approved"]), list(out.get("problems") or []), list(out.get("unsupported_claims") or []))
    if v.unsupported:
        v.approved = False
    return v


# Tercera persona hablando del candidato. La sección inicial del CV va en primera persona, con una sola voz.
# "their" y "its" quedan afuera: suelen referirse a clientes o sistemas.
_CV_THIRD_PERSON = re.compile(r"\b(?:[Hh]e|[Ss]he|[Hh]im|[Hh]is|[Hh]er|[Hh]ers)\b")


def hard_checks(kind: str, text: str) -> list[str]:
    """Chequeos deterministas que no dependen del juez."""
    problems = []
    words = len(text.split())
    if kind == "email" and words > 190:  # cuerpo + firma
        problems.append(f"el email tiene {words} palabras (máximo 150 en el cuerpo)")
    if kind == "linkedin_note" and len(text) > 300:
        problems.append(f"la nota tiene {len(text)} caracteres (máximo 300)")
    if kind == "followup" and words > 90:
        problems.append(f"el seguimiento tiene {words} palabras (máximo 70)")
    if kind == "cv":
        m = re.search(r"^Opening section \(heading: [^\n]*?\): (.*)$", text, re.M)
        n = len(m.group(1).split()) if m else 0
        if n == 0:
            problems.append("falta el texto de la sección inicial del CV")
        elif n > 60:
            problems.append(f"la sección inicial del CV tiene {n} palabras (máximo 60)")
        # Solo la sección inicial, que es lo que redacta el modelo: logros y skills salen textuales del perfil.
        found = sorted({x.group(0).lower() for x in _CV_THIRD_PERSON.finditer(m.group(1))}) if m else []
        if found:
            problems.append("the opening section must use one voice, the first person; remove the third person: " + ", ".join(found))
    if "[" in text and "]" in text and any(p in text for p in ("[Name]", "[Company]", "[name]", "[company]")):
        problems.append("quedó un placeholder sin completar")
    return problems


def generate_with_judge(
    generate: Callable[[str], str], review: Callable[[str], Verdict], kind: str
) -> tuple[str, Verdict, int]:
    """Genera, juzga; si falla, reescribe UNA vez con el feedback. Devuelve (texto, veredicto, intentos)."""
    text = generate("")
    v = review(text)
    extra = hard_checks(kind, text)
    if extra:
        v = Verdict(False, v.problems + extra, v.unsupported)
    if v.approved:
        return text, v, 1
    text2 = generate(v.notes)
    v2 = review(text2)
    extra2 = hard_checks(kind, text2)
    if extra2:
        v2 = Verdict(False, v2.problems + extra2, v2.unsupported)
    return text2, v2, 2

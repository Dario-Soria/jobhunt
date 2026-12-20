"""CV adaptado: selecciona y reordena hechos del perfil (design D5). Nunca agrega hechos nuevos."""
from __future__ import annotations

import logging
import re
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from jobhunt.llm import LLM, obj
from jobhunt.profile import Profile

TEMPLATES = Path(__file__).resolve().parent.parent / "templates"
log = logging.getLogger("jobhunt")

SELECTION_SCHEMA = obj(
    {
        "headline": {"type": "string"},
        "summary": {"type": "string"},
        "experience_bullets": {
            "type": "array",
            "items": obj({"experience_index": {"type": "integer"}, "bullet_indices": {"type": "array", "items": {"type": "integer"}}}),
        },
        "project_order": {"type": "array", "items": {"type": "integer"}},
        "skills": {"type": "array", "items": {"type": "string"}},
    }
)

SYSTEM = (
    "You tailor a resume to a job WITHOUT inventing anything. You may only (1) reorder and select bullets by their "
    "indices, (2) reorder projects by index, (3) choose and order skills from the allowed list, and (4) write a headline "
    "and a 2-3 sentence summary in English that only restate facts present in the candidate profile. Never add "
    "employers, titles, metrics, years, tools, certifications or degrees that are not in the profile. Attribute each "
    "detail only to the role or project where the profile states it (e.g. a region mentioned for one role must not be "
    "attached to another). Roles with a past end date are former roles: use the past tense. "
    "Rules for the summary, each one a reason reviewers reject it: "
    "(a) One voice: resume style with no pronouns at all (no I, my, he, she, his, her, they) and no candidate name; "
    "every sentence starts with a verb or a noun phrase ('Led...', 'Built...', 'Solutions Engineer with...'). "
    "(b) One source per claim: do not merge two bullets into one clause. A customer, system, API list or metric named "
    "in one bullet belongs only to the thing that bullet describes; if two kinds of work are mentioned together, give "
    "each its own clause with its own details. "
    "(c) Same strength as the profile: keep the profile's own verb for authorship and responsibility ('primary author "
    "of', 'contributed to', 'led', 'managed'); never turn it into a stronger or broader one such as 'built' or 'owned'. "
    "(d) Same events as the profile: do not rephrase what happened into something else. If a customer asked for X and "
    "the candidate also built Y, do not write that X was turned into, replaced by or became Y. When unsure, reuse "
    "the bullet's wording. "
    "(e) Time: use words like 'earlier', 'previously' or 'currently' only where the dates shown support them. Each "
    "project is independent work with its own role and dates: give it its own sentence and never present it as part "
    "of a job, or as before or after one, unless its dates say so."
)


def _indexed_profile(p: Profile) -> str:
    lines = []
    for i, e in enumerate(p.experience):
        lines.append(f"EXPERIENCE {i}: {e.title} — {e.company} ({e.start} – {e.end})")
        lines.extend(f"  bullet {j}: {b.text}" for j, b in enumerate(e.bullets))
    for i, pr in enumerate(p.projects):
        # Con rol y fechas: sin ellos el redactor adivina cuándo fue el proyecto y de quién era.
        when = f"{pr.start} – {pr.end}" if pr.start else "no dates given"
        role = f" — {pr.role}" if pr.role else ""
        lines.append(f"PROJECT {i}: {pr.name}{role} ({when}; independent project, not part of any employer above) ({pr.url})")
        lines.extend(f"  bullet {j}: {b.text}" for j, b in enumerate(pr.bullets))
    lines.append("ALLOWED SKILLS: " + " | ".join(p.skills + p.stack))
    lines.append(f"CURRENT HEADLINE: {p.headline}")
    lines.append(f"CURRENT SUMMARY: {p.summary}")
    return "\n".join(lines)


def select_content(llm: LLM, profile: Profile, job: dict, feedback: str = "") -> dict:
    prompt = (
        f"<profile>\n{_indexed_profile(profile)}\n</profile>\n\n<job>\nCompany: {job['company']}\nTitle: {job['title']}\n"
        f"{(job.get('description') or '')[:12000]}\n</job>\n\n"
        "Return experience_bullets for EVERY experience index (keep 1-6 most relevant bullets each, most relevant first), "
        "project_order with every project index (most relevant first), 10-16 skills."
    )
    if feedback:
        prompt += f"\n\nA reviewer rejected the previous version. Fix these problems:\n{feedback}"
    return llm.json("large", SYSTEM, prompt, SELECTION_SCHEMA, purpose="cv_select", max_tokens=6000, effort="medium")


def build_cv_data(profile: Profile, sel: dict) -> dict:
    """Arma el contenido del CV copiando bullets textuales del perfil según los índices elegidos."""
    allowed_skills = {s.lower(): s for s in profile.skills + profile.stack}
    by_exp = {}
    for item in sel.get("experience_bullets", []):
        i = item.get("experience_index")
        if isinstance(i, int) and 0 <= i < len(profile.experience):
            n = len(profile.experience[i].bullets)
            idx = [b for b in item.get("bullet_indices", []) if isinstance(b, int) and 0 <= b < n]
            by_exp[i] = list(dict.fromkeys(idx))
    experience = []
    for i, e in enumerate(profile.experience):  # se mantienen todas, en orden cronológico
        idx = by_exp.get(i) or list(range(len(e.bullets)))
        experience.append({"title": e.title, "company": e.company, "start": e.start, "end": e.end,
                           "location": e.location, "bullets": [e.bullets[j].text for j in idx]})
    order = [i for i in sel.get("project_order", []) if isinstance(i, int) and 0 <= i < len(profile.projects)]
    order = list(dict.fromkeys(order)) + [i for i in range(len(profile.projects)) if i not in order]
    projects = [{"name": profile.projects[i].name, "url": profile.projects[i].url,
                 "bullets": [b.text for b in profile.projects[i].bullets]} for i in order]
    skills = [allowed_skills[s.lower()] for s in sel.get("skills", []) if s.lower() in allowed_skills]
    skills = list(dict.fromkeys(skills)) or list(profile.skills)  # copia: nunca compartir la lista del perfil
    return {"headline": sel.get("headline") or profile.headline, "summary": sel.get("summary") or profile.summary,
            "experience": experience, "projects": projects, "skills": skills}


def render_html(profile: Profile, data: dict) -> str:
    env = Environment(loader=FileSystemLoader(str(TEMPLATES)), autoescape=select_autoescape(["html", "j2"]))
    return env.get_template("cv.html.j2").render(p=profile, **data)


def render_pdf(html: str, out_path: Path) -> Path:
    from playwright.sync_api import sync_playwright

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch(headless=True)
        except Exception as e:
            # Sin el navegador de Playwright, el Chrome instalado en Windows también imprime PDF.
            from jobhunt.deliver.browser import _CANDIDATES

            exe = next((p for p in _CANDIDATES if p.is_file()), None)
            if exe is None:
                raise
            log.warning("navegador de Playwright no disponible (%s); uso %s", str(e).splitlines()[0], exe)
            browser = pw.chromium.launch(headless=True, executable_path=str(exe))
        page = browser.new_page()
        page.set_content(html, wait_until="load")
        page.pdf(path=str(out_path), format="Letter", print_background=True, prefer_css_page_size=True)
        browser.close()
    return out_path


def cv_filename(profile: Profile, job: dict) -> str:
    comp = re.sub(r"[^A-Za-z0-9]+", "_", job["company"]).strip("_")[:30]
    return f"{profile.first_name}_{profile.last_name}_CV_{comp}_{job['id']}.pdf"


def unsupported_cv_facts(profile: Profile, data: dict) -> list[str]:
    """Chequeo determinista: todo bullet/skill/empleo del CV existe textual en el perfil."""
    known_bullets = {b.text for e in profile.experience for b in e.bullets} | {b.text for p in profile.projects for b in p.bullets}
    known_roles = {(e.title, e.company) for e in profile.experience}
    allowed = {s for s in profile.skills + profile.stack}
    problems = []
    for e in data["experience"]:
        if (e["title"], e["company"]) not in known_roles:
            problems.append(f"empleo no está en el perfil: {e['title']} — {e['company']}")
        problems += [f"bullet no está en el perfil: {b[:60]}" for b in e["bullets"] if b not in known_bullets]
    for p in data["projects"]:
        problems += [f"bullet no está en el perfil: {b[:60]}" for b in p["bullets"] if b not in known_bullets]
    problems += [f"skill no está en el perfil: {s}" for s in data["skills"] if s not in allowed]
    return problems

"""CV adaptado de una página (change cv-una-pagina): selecciona hechos del perfil, nunca agrega hechos nuevos.

Se compone con el template silver-dev-cv de Typst (copia local en templates/). Los puestos consecutivos en una misma
empresa se muestran como un solo bloque; el perfil conserva cada puesto por separado.
"""
from __future__ import annotations

import copy
import json
import logging
import re
import shutil
import tempfile
from datetime import date
from pathlib import Path

from jobhunt.llm import LLM, obj
from jobhunt.profile import Profile, norm_name

TEMPLATES = Path(__file__).resolve().parent.parent / "templates"
TYPST_FILES = ("cv.typ", "silver-dev-cv.typ")
log = logging.getLogger("jobhunt")

# Versión del formato del CV. Sube cada vez que cambian las reglas de formato o contenido: un CV guardado con otra
# versión no se envía ni se ofrece para postular a mano, y se vuelve a generar (design D11).
FORMAT = 5

# Topes de partida (design D3). La escalera de recortes (TRIM_STEPS) solo actúa si el PDF pasa de una página.
MAX_RECENT_BULLETS = 5      # puesto o bloque más reciente: es el que más pesa (design D13)
MAX_GROUP_BULLETS = 3       # bloque con varios puestos en la misma empresa, o puesto anterior que terminó hace poco
MAX_OTHER_BULLETS = 1       # puestos restantes
RECENT_MONTHS = 12          # un puesto que terminó hace 12 meses o menos todavía cuenta como reciente (design D13)
MAX_PROJECTS = 2
MAX_PROJECT_BULLETS = 2
MAX_SKILLS = 12             # una sola línea de Skills
MAX_GROUPED_SKILLS = 24     # Skills en grupos (perfil con skill_groups): una línea por grupo
OTHER_SKILLS = "Other"      # línea para lo elegido que no está en ningún grupo
MAX_CERTIFICATIONS = 3
WHY_HIRE_MAX_WORDS = 60

SELECTION_SCHEMA = obj(
    {
        "why_hire": {"type": "string"},
        "experience_bullets": {
            "type": "array",
            "items": obj({"experience_index": {"type": "integer"}, "bullet_indices": {"type": "array", "items": {"type": "integer"}}}),
        },
        "project_order": {"type": "array", "items": {"type": "integer"}},
        "project_bullets": {
            "type": "array",
            "items": obj({"project_index": {"type": "integer"}, "bullet_indices": {"type": "array", "items": {"type": "integer"}}}),
        },
        "focus": {"type": "string", "enum": ["experience", "current_role", "projects"]},
        "skills": {"type": "array", "items": {"type": "string"}},
        "certification_order": {"type": "array", "items": {"type": "integer"}},
    }
)

SYSTEM = (
    "You tailor a one-page resume to a job WITHOUT inventing anything. You may only (1) reorder and select bullets by "
    "their indices, (2) reorder projects by index and order each project's bullets by index, (3) choose and order skills from the allowed list, (4) order "
    "certifications by index, and (5) write `why_hire`: the opening section of the resume, printed under the heading "
    "'Why <company> should hire me'. `why_hire` is 2-3 sentences and at most 60 words, in English, first person "
    "allowed. It must connect one or two concrete facts from the candidate profile with something THIS job posting says "
    "the company is looking for or values (its mission, product, customers or the requirements of the role). Everything "
    "it says about the company must come from the job posting: if the posting states no mission or values, build it on "
    "what the role requires and do not attribute a mission or values to the company. If the posting comes from a "
    "staffing firm or talent platform that does not name the end client, focus on what the role requires. It must not "
    "be reusable for a different company, and it must not repeat the heading. `skills` is the Skills section: choose "
    "only technologies, tools, languages, platforms and technical domains from the allowed list. Never list a process, "
    "methodology, soft skill or job function there, and never list the hiring company itself as a skill. Never add "
    "employers, titles, metrics, years, tools, certifications or degrees that are not in the profile. Attribute each detail only to the role or "
    "project where the profile states it (e.g. a region mentioned for one role must not be attached to another). Roles "
    "with a past end date are former roles: use the past tense. Never state or promise availability, start dates, "
    "relocation, salary or visa status. "
    "Within one job, never put two bullets that make the same point next to each other (for example two that both say "
    "the candidate led a team): the second must add evidence the first does not, such as the technology, the scale "
    "or the result. "
    "When the posting lists mandatory or required qualifications, order each job's bullets so that the ones proving "
    "those qualifications come first: the resume keeps only the first few. "
    "For an engineering role (AI, ML, software, backend, data or platform engineering), order each job's bullets so "
    "that what the candidate designed, built, integrated or deployed comes before pre-sales, consulting, delivery or "
    "management work, and choose first the skills the posting names or a technical reader would search for: "
    "languages, frameworks, libraries, models, APIs and cloud services. "
    "`focus` says which section carries the strongest evidence for THIS job and therefore loses content last when "
    "the resume has to be shortened to one page: 'projects' when what the posting requires most is shown mainly by "
    "the projects, 'current_role' when it is shown mainly by the most recent job, 'experience' otherwise. "
    "Rules for `why_hire`, each one a reason reviewers reject it: "
    "(a) One voice: first person throughout ('I built...'), never the third person (he, she, his, her) and never the "
    "candidate's name. "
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
    "of a job, or as before or after one, unless its dates say so. "
    "(f) Only people act: never make the role, the job, the posting or the project the subject of something only a "
    "person does ('This role picks the best model' is wrong). Say what the work requires or what its challenge is "
    "('A core challenge here is choosing...'), and make the candidate the one who acts."
)


# ------------------------------------------------------------------ agrupado de puestos (design D4)

def plain_dashes(text: str) -> str:
    """Guion simple en lugar de rayas tipográficas: algunos lectores de PDF las extraen duplicadas ("-–")."""
    return re.sub(r"[\u2010-\u2015\u2212]", "-", text or "")


def date_range(start: str, end: str) -> str:
    """Único formato de rango de fechas del CV: "Mar 2025 - Nov 2026"."""
    return f"{start} - {end}" if start and end else (start or end or "")


def _year(s: str) -> str:
    m = re.search(r"\d{4}", s or "")
    return m.group(0) if m else (s or "")


def group_experience(profile: Profile) -> list[dict]:
    """Agrupa puestos consecutivos de una misma empresa. Es una vista: el perfil no cambia."""
    groups: list[dict] = []
    for e in profile.experience:
        role = {"title": e.title, "start": e.start, "end": e.end}
        if groups and groups[-1]["company"] == e.company:
            g = groups[-1]
            g["titles"].append(role)
            g["start"] = e.start  # el perfil va del puesto más reciente al más antiguo
            g["bullets"].extend(b.text for b in e.bullets)
        else:
            groups.append({"company": e.company, "position": e.title, "titles": [role], "start": e.start, "end": e.end,
                           "location": e.location, "url": e.url, "bullets": [b.text for b in e.bullets]})
    return groups


def _previous_titles(titles: list[dict]) -> str:
    """Progresión de cargos de un bloque agrupado; el más reciente ya va en el encabezado del bloque."""
    if len(titles) < 2:
        return ""
    return "Previously: " + "; ".join(f"{t['title']} ({_year(t['start'])}-{_year(t['end'])})" for t in titles[1:])


# ------------------------------------------------------------------ selección con el LLM

def _indexed_profile(p: Profile) -> str:
    lines = []
    for i, g in enumerate(group_experience(p)):
        titles = " / ".join(t["title"] for t in g["titles"])
        lines.append(f"EXPERIENCE {i}: {titles} — {g['company']} ({date_range(g['start'], g['end'])})")
        lines.extend(f"  bullet {j}: {b}" for j, b in enumerate(g["bullets"]))
    for i, pr in enumerate(p.projects):
        # Con rol y fechas: sin ellos el redactor adivina cuándo fue el proyecto y de quién era.
        when = date_range(pr.start, pr.end) if pr.start else "no dates given"
        role = f" — {pr.role}" if pr.role else ""
        lines.append(f"PROJECT {i}: {pr.name}{role} ({when}; independent project, not part of any employer above) ({pr.url})")
        lines.extend(f"  bullet {j}: {b.text}" for j, b in enumerate(pr.bullets))
    lines.extend(f"CERTIFICATION {i}: {c.label}" for i, c in enumerate(p.certifications))
    lines.append("ALLOWED SKILLS: " + " | ".join(p.technical_skills))
    lines.append(f"CANDIDATE SUMMARY (facts only, not shown on the resume): {p.summary}")
    return "\n".join(lines)


def select_content(llm: LLM, profile: Profile, job: dict, feedback: str = "") -> dict:
    prompt = (
        f"<profile>\n{_indexed_profile(profile)}\n</profile>\n\n<job>\nCompany: {job['company']}\nTitle: {job['title']}\n"
        f"{(job.get('description') or '')[:12000]}\n</job>\n\n"
        "Return experience_bullets for EVERY experience index (bullet indices ordered most relevant first; the resume "
        "keeps only the first few), project_order with every project index (most relevant first), project_bullets for "
        "EVERY project index (bullet indices ordered most relevant first; the resume keeps only the first one or two), "
        "focus, certification_order "
        f"with every certification index (most relevant first), 10-{skills_cap(profile)} skills (most relevant first) "
        "and why_hire."
    )
    if feedback:
        prompt += f"\n\nA reviewer rejected the previous version. Fix these problems:\n{feedback}"
    sel = llm.json("large", SYSTEM, prompt, SELECTION_SCHEMA, purpose="cv_select", max_tokens=6000, effort="medium")
    missing = selection_problems(profile, sel)
    if missing:  # un solo reintento; si sigue incompleta, el CV se rechaza (ver prepare/pipeline.py)
        prompt += "\n\nYour previous answer was incomplete. Fix these problems:\n" + "\n".join(missing)
        sel = llm.json("large", SYSTEM, prompt, SELECTION_SCHEMA, purpose="cv_select", max_tokens=6000, effort="medium")
    return sel


def selection_problems(profile: Profile, sel: dict) -> list[str]:
    """Chequeo determinista: la selección ordena por relevancia los logros de cada proyecto que se muestra y dice el foco.

    Sin ese orden el CV mostraría los primeros logros del perfil, sean o no los que pide el aviso.
    """
    n = len(profile.projects)
    shown = (_ordered(sel.get("project_order"), n) + list(range(n)))[:MAX_PROJECTS]
    shown = list(dict.fromkeys(shown))[:MAX_PROJECTS]
    ordered = {item.get("project_index") for item in sel.get("project_bullets") or []
               if isinstance(item, dict) and isinstance(item.get("project_index"), int)
               and 0 <= item["project_index"] < n
               and _ordered(item.get("bullet_indices"), len(profile.projects[item["project_index"]].bullets))}
    problems = [f"project_bullets no ordena los logros del proyecto {i} ({profile.projects[i].name})"
                for i in shown if profile.projects[i].bullets and i not in ordered]
    if sel.get("focus") not in TRIM_LADDERS:
        problems.append("falta `focus` (experience o projects)")
    return problems


def clean_company_name(name: str) -> str:
    """Nombre de la empresa para el título de la sección inicial: sin sufijos societarios ni todo en mayúsculas."""
    out = " ".join((name or "").split())
    suffix = re.compile(r"[,\s]+(?:inc|corp|corporation|llc|ltd|limited|gmbh|s\.a\.|s\.r\.l\.|plc|co)\.?$", re.I)
    while suffix.search(out) and len(suffix.sub("", out)) > 1:
        out = suffix.sub("", out)
    words = out.split()
    if len(words) > 1 and out.upper() == out and any(len(w) > 3 for w in words):
        keep_lower = {"THE", "AND", "FOR", "OF"}
        words = [w.capitalize() if len(w) > 3 or w in keep_lower else w for w in words]
        out = " ".join(words)
    return out


def skills_cap(profile: Profile) -> int:
    """Tope de habilidades: con grupos entran más, porque cada grupo va en su propia línea."""
    return MAX_GROUPED_SKILLS if profile.skill_groups else MAX_SKILLS


_MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}


def _is_recent(end: str, today: date | None = None) -> bool:
    """Puesto actual o que terminó hace RECENT_MONTHS meses o menos. Sin mes ("2012"), cuenta como diciembre."""
    if not end or end.strip().lower() == "present":
        return True
    m = re.search(r"\d{4}", end)
    if not m:
        return False
    month = next((n for name, n in _MONTHS.items() if name in end.lower()), 12)
    today = today or date.today()
    return (today.year - int(m.group(0))) * 12 + today.month - month <= RECENT_MONTHS


def skill_lines(profile: Profile, skills: list[str]) -> list[dict]:
    """Líneas de la sección Skills. Sin grupos, una sola línea "Skills" en el orden elegido.

    Con grupos, una línea por grupo: los grupos van en el orden de su habilidad más relevante y, dentro de cada uno, en
    el orden elegido. Lo que no está en ningún grupo va al final, en "Other".
    """
    if not profile.skill_groups:
        return [{"title": "Skills", "items": list(skills)}] if skills else []
    group_of = {}
    for group, items in profile.skill_groups.items():
        for item in items:
            group_of.setdefault(item.lower(), group)
    lines: dict[str, list[str]] = {}
    for s in skills:
        lines.setdefault(group_of.get(s.lower(), OTHER_SKILLS), []).append(s)
    other = lines.pop(OTHER_SKILLS, [])
    out = [{"title": g, "items": items} for g, items in lines.items()]
    return out + ([{"title": OTHER_SKILLS, "items": other}] if other else [])


def _ordered(indices, n: int) -> list[int]:
    seen = [i for i in indices or [] if isinstance(i, int) and not isinstance(i, bool) and 0 <= i < n]
    return list(dict.fromkeys(seen))


def build_cv_data(profile: Profile, sel: dict, company: str = "") -> dict:
    """Arma el contenido del CV copiando hechos textuales del perfil según los índices elegidos, con los topes D3."""
    groups = group_experience(profile)
    chosen = {}
    for item in sel.get("experience_bullets") or []:
        i = item.get("experience_index")
        if isinstance(i, int) and 0 <= i < len(groups):
            chosen[i] = _ordered(item.get("bullet_indices"), len(groups[i]["bullets"]))
    experience = []
    for i, g in enumerate(groups):  # todas las empresas, en orden cronológico
        if i == 0:
            cap = MAX_RECENT_BULLETS
        elif len(g["titles"]) > 1 or _is_recent(g["end"]):
            cap = MAX_GROUP_BULLETS
        else:
            cap = MAX_OTHER_BULLETS
        idx = chosen.get(i) or list(range(len(g["bullets"])))
        experience.append({"company": g["company"], "position": g["position"], "titles": g["titles"], "start": g["start"],
                           "end": g["end"], "location": g["location"], "url": g["url"],
                           "bullets": [g["bullets"][j] for j in idx[:cap]]})

    order = _ordered(sel.get("project_order"), len(profile.projects))
    order += [i for i in range(len(profile.projects)) if i not in order]
    # Los logros de cada proyecto van en el orden de relevancia elegido para el aviso, igual que los de cada empleo:
    # los topes y el recorte quitan desde el final, así que el orden decide qué logro sobrevive.
    picked = {}
    for item in sel.get("project_bullets") or []:
        i = item.get("project_index")
        if isinstance(i, int) and not isinstance(i, bool) and 0 <= i < len(profile.projects):
            picked[i] = _ordered(item.get("bullet_indices"), len(profile.projects[i].bullets))
    projects = []
    for i in order[:MAX_PROJECTS]:
        pr = profile.projects[i]
        idx = picked.get(i) or list(range(len(pr.bullets)))
        projects.append({"name": pr.name, "url": pr.url, "start": pr.start, "end": pr.end,
                         "bullets": [pr.bullets[j].text for j in idx[:MAX_PROJECT_BULLETS]]})

    # Solo habilidades técnicas del perfil (nunca `practices`), y nunca la empresa a la que se postula.
    target = {norm_name(company), norm_name(clean_company_name(company))} - {""}
    allowed_skills = {s.lower(): s for s in profile.technical_skills if norm_name(s) not in target}
    skills = [allowed_skills[s.lower()] for s in sel.get("skills") or [] if isinstance(s, str) and s.lower() in allowed_skills]
    skills = (list(dict.fromkeys(skills)) or list(allowed_skills.values()))[:skills_cap(profile)]

    corder = _ordered(sel.get("certification_order"), len(profile.certifications))
    corder += [i for i in range(len(profile.certifications)) if i not in corder]
    certifications = [profile.certifications[i].label for i in corder[:MAX_CERTIFICATIONS]]

    focus = sel.get("focus") if sel.get("focus") in TRIM_LADDERS else "experience"
    return {"format": FORMAT, "focus": focus, "company": clean_company_name(company), "why_hire": " ".join((sel.get("why_hire") or "").split()),
            "experience": experience, "projects": projects, "skills": skills, "certifications": certifications}


def is_current(material: dict | None) -> bool:
    """True si el material de CV guardado se generó con el formato vigente."""
    if not material:
        return False
    try:
        content = json.loads(material.get("content") or "{}")
    except (TypeError, ValueError):
        return False
    return isinstance(content, dict) and content.get("format") == FORMAT


def cv_text(data: dict) -> str:
    """Texto completo del CV para el juez: sección inicial, habilidades, logros y certificaciones."""
    lines = [f"Opening section (heading: Why {data['company']} should hire me): {data['why_hire']}",
             "Skills: " + ", ".join(data["skills"])]
    for e in data["experience"]:
        titles = " / ".join(t["title"] for t in e["titles"])
        lines.append(f"Experience: {titles} — {e['company']} ({date_range(e['start'], e['end'])})")
        lines.extend(f"- {b}" for b in e["bullets"])
    for p in data["projects"]:
        lines.append(f"Project: {p['name']}")
        lines.extend(f"- {b}" for b in p["bullets"])
    if data["certifications"]:
        lines.append("Certifications: " + "; ".join(data["certifications"]))
    return "\n".join(lines)


def why_hire_problems(data: dict) -> list[str]:
    """Chequeo determinista de la sección inicial (design D5)."""
    words = len(data["why_hire"].split())
    if not words:
        return ["falta el texto de la sección inicial (why_hire)"]
    if words > WHY_HIRE_MAX_WORDS:
        return [f"la sección inicial tiene {words} palabras (máximo {WHY_HIRE_MAX_WORDS})"]
    return []


def unsupported_cv_facts(profile: Profile, data: dict) -> list[str]:
    """Chequeo determinista: todo logro, cargo, empresa, proyecto, skill y certificación del CV existe en el perfil."""
    known_bullets = {b.text for e in profile.experience for b in e.bullets} | {b.text for p in profile.projects for b in p.bullets}
    known_roles = {(e.title, e.company) for e in profile.experience}
    known_projects = {p.name for p in profile.projects}
    allowed = set(profile.technical_skills)
    target = {norm_name(data.get("company", ""))} - {""}
    problems = []
    for e in data["experience"]:
        for t in e["titles"]:
            if (t["title"], e["company"]) not in known_roles:
                problems.append(f"empleo no está en el perfil: {t['title']} — {e['company']}")
        problems += [f"bullet no está en el perfil: {b[:60]}" for b in e["bullets"] if b not in known_bullets]
    for p in data["projects"]:
        if p["name"] not in known_projects:
            problems.append(f"proyecto no está en el perfil: {p['name']}")
        problems += [f"bullet no está en el perfil: {b[:60]}" for b in p["bullets"] if b not in known_bullets]
    problems += [f"skill no está en el perfil: {s}" for s in data["skills"] if s not in allowed]
    problems += [f"skill es el nombre de la empresa: {s}" for s in data["skills"] if norm_name(s) in target]
    known_certs = {c.label for c in profile.certifications}
    problems += [f"certificación no está en el perfil: {c}" for c in data.get("certifications", []) if c not in known_certs]
    return problems


# ------------------------------------------------------------------ recorte a una página (design D2)

def _cap_project_bullets(d: dict) -> None:
    for p in d["projects"]:
        del p["bullets"][1:]


def _cap_secondary_project_bullets(d: dict) -> None:
    for p in d["projects"][1:]:
        del p["bullets"][1:]


def _cap_recent_to_four(d: dict) -> None:
    del d["experience"][0]["bullets"][4:]


def _cap_recent_bullets(d: dict) -> None:
    del d["experience"][0]["bullets"][3:]


def _cap_recent_to_two(d: dict) -> None:
    del d["experience"][0]["bullets"][2:]


def _cap_group_to_one(d: dict) -> None:
    for e in d["experience"][1:]:
        del e["bullets"][1:]


def _cap_old_to_two(d: dict) -> None:
    """Puestos anteriores que no son recientes (un bloque agrupado): 3 a 2."""
    for e in d["experience"][1:]:
        if not _is_recent(e["end"]):
            del e["bullets"][2:]


def _cap_old_to_one(d: dict) -> None:
    """Puestos anteriores que no son recientes: un logro."""
    for e in d["experience"][1:]:
        if not _is_recent(e["end"]):
            del e["bullets"][1:]


def _cap_recent_previous_to_two(d: dict) -> None:
    for e in d["experience"][1:]:
        if _is_recent(e["end"]):
            del e["bullets"][2:]


def _cap_recent_previous_to_one(d: dict) -> None:
    for e in d["experience"][1:]:
        if _is_recent(e["end"]):
            del e["bullets"][1:]


def _cap_skills(d: dict) -> None:
    del d["skills"][len(d["skills"]) * 3 // 4:]  # 12 a 9; 24 a 18


def _cap_group_bullets(d: dict) -> None:
    """Puestos anteriores con más de dos logros (bloque agrupado o puesto reciente): 3 a 2."""
    for e in d["experience"][1:]:
        del e["bullets"][2:]


def _cap_projects(d: dict) -> None:
    del d["projects"][1:]


def _drop_projects(d: dict) -> None:
    d["projects"].clear()


def _cap_certifications(d: dict) -> None:
    del d["certifications"][1:]


def _drop_certifications(d: dict) -> None:
    d["certifications"].clear()


# Cada lista viene ordenada por relevancia, así que recortar desde el final quita lo menos relevante. Ningún paso
# quita una empresa.
# Un puesto anterior que terminó hace 12 meses o menos es experiencia tan vigente como el actual: pierde logros recién
# cuando ya no quedan proyectos ni certificaciones (design D13). Con un solo logro, DevRev se leía como "PM de AI".
# Con este foco la experiencia es la prueba: un logro de un puesto viejo pesa más que una certificación.
TRIM_STEPS = (_cap_project_bullets, _cap_recent_to_four, _cap_recent_bullets, _cap_skills, _cap_old_to_two, _cap_projects,
              _cap_certifications, _drop_certifications, _cap_old_to_one, _drop_projects, _cap_recent_previous_to_two,
              _cap_recent_previous_to_one)
# Cuando lo que pide el aviso se demuestra sobre todo con los proyectos, la escalera recorta primero la experiencia
# y deja los proyectos para el final.
PROJECT_FOCUS_STEPS = (_cap_recent_to_four, _cap_recent_bullets, _cap_skills, _cap_group_bullets, _cap_certifications, _cap_recent_to_two,
                       _cap_group_to_one, _cap_secondary_project_bullets, _cap_project_bullets, _cap_projects)
# Cuando lo que pide el aviso se demuestra sobre todo con el puesto actual, pierden contenido primero los proyectos, las
# certificaciones y los puestos viejos; un puesto anterior reciente sigue la historia técnica del actual, así que pierde
# logros recién después de los proyectos, y el puesto actual queda para el final (design D13).
CURRENT_ROLE_FOCUS_STEPS = (_cap_project_bullets, _cap_old_to_one, _cap_certifications, _cap_projects, _drop_certifications,
                            _drop_projects, _cap_skills, _cap_recent_previous_to_two, _cap_recent_to_four,
                            _cap_recent_previous_to_one, _cap_recent_bullets)
TRIM_LADDERS = {"experience": TRIM_STEPS, "current_role": CURRENT_ROLE_FOCUS_STEPS, "projects": PROJECT_FOCUS_STEPS}


def trim_steps(data: dict) -> tuple:
    """Escalera de recortes que le corresponde a este CV según su foco."""
    return TRIM_LADDERS.get(data.get("focus"), TRIM_STEPS)


def trim(data: dict, steps: int) -> dict:
    """Devuelve una copia de `data` con los primeros `steps` recortes de su escalera aplicados."""
    return apply_steps(data, range(steps))


def apply_steps(data: dict, indices) -> dict:
    """Copia de `data` con los recortes de su escalera de esos índices aplicados, en orden."""
    ladder, out = trim_steps(data), copy.deepcopy(data)
    for i in sorted(indices):
        ladder[i](out)
    return out


# ------------------------------------------------------------------ composición con Typst (design D1)

def _short_url(url: str) -> str:
    return re.sub(r"^https?://(www\.)?", "", url or "").strip("/")


def _plain(value):
    """Aplica plain_dashes a todo texto que va al template."""
    if isinstance(value, str):
        return plain_dashes(value)
    if isinstance(value, list):
        return [_plain(v) for v in value]
    if isinstance(value, dict):
        return {k: (v if k == "link" or k == "url" else _plain(v)) for k, v in value.items()}
    return value


def typst_data(profile: Profile, data: dict) -> dict:
    """Datos que lee templates/cv.typ. Todo es texto plano: Typst no lo interpreta como marcado."""
    contacts = [{"text": _short_url(profile.links.linkedin), "link": profile.links.linkedin}]
    if profile.links.show_github and profile.links.github.strip():
        contacts.append({"text": _short_url(profile.links.github), "link": profile.links.github})
    contacts.append({"text": profile.email, "link": f"mailto:{profile.email}"})
    if profile.phone:
        contacts.append({"text": profile.phone, "link": ""})
    return _plain({
        "name": profile.name,
        "address": profile.location,  # solo ciudad y país: sin zona horaria ni modalidad
        "contacts": contacts,
        "company": data["company"],
        "why_hire": data["why_hire"],
        "experience": [{"position": e["position"], "company": e["company"], "location": e["location"],
                        "url": e.get("url", ""), "url_text": _short_url(e.get("url", "")),
                        "dates": date_range(e["start"], e["end"]), "previous": _previous_titles(e["titles"]),
                        "bullets": e["bullets"]} for e in data["experience"]],
        "skills": skill_lines(profile, data["skills"]),
        "languages": ", ".join(f"{l.language} ({l.level.lower()})" for l in profile.languages),
        "projects": [{"name": p["name"], "url": p["url"], "url_text": _short_url(p["url"]),
                      "dates": date_range(p["start"], p["end"]) if p.get("start") else "", "bullets": p["bullets"]}
                     for p in data["projects"]],
        "education": list(profile.education),
        "certifications": data["certifications"],
    })


class CvCompileError(RuntimeError):
    pass


def compile_cv(profile: Profile, data: dict) -> tuple[bytes, int]:
    """Compila el CV y devuelve (PDF, cantidad de páginas). La cantidad la informa Typst, no se estima.

    Una advertencia de Typst (por ejemplo, una fuente que no está instalada y se reemplaza por otra) se trata como
    error: cambiaría el corte de página sin que nadie lo vea.
    """
    import typst

    with tempfile.TemporaryDirectory(prefix="jobhunt-cv-") as tmp:
        root = Path(tmp)
        for name in TYPST_FILES:
            shutil.copyfile(TEMPLATES / name, root / name)
        (root / "data.json").write_text(json.dumps(typst_data(profile, data), ensure_ascii=False), encoding="utf-8")
        compiler = typst.Compiler(str(root / "cv.typ"), root=str(root))
        pdf, warnings = compiler.compile_with_warnings(format="pdf")
        if warnings:
            raise CvCompileError("Typst advirtió al compilar el CV: " + "; ".join(str(w.message) for w in warnings)[:400])
        pages = json.loads(compiler.query("<page-count>", field="value", one=True))
    return pdf, int(pages)


def check_toolchain(profile: Profile) -> None:
    """Compila un CV mínimo sin LLM. Falla con un mensaje claro si falta Typst, el template o la fuente.

    Se llama antes de preparar postulaciones, para no gastar en el LLM cuando el CV no se va a poder generar.
    """
    data = trim(build_cv_data(profile, {"why_hire": "Toolchain check."}, "Check"), len(TRIM_STEPS))
    try:
        compile_cv(profile, data)
    except ImportError as e:
        raise CvCompileError('falta la dependencia "typst" para generar el CV: corré  pip install -e ".[dev]"  en el '
                             f"entorno del proyecto ({e})") from e
    except CvCompileError:
        raise
    except Exception as e:
        raise CvCompileError(f"no se puede compilar el CV con Typst: {str(e).splitlines()[0] if str(e) else type(e).__name__}") from e


def render_one_page(profile: Profile, data: dict, out_path: Path) -> tuple[Path | None, dict, int]:
    """Compila y, si pasa de una página, recorta paso a paso. Devuelve (ruta o None, datos usados, páginas).

    Solo escribe el PDF cuando entra en una página.
    """
    current, pages = data, 0
    for steps in range(len(trim_steps(data)) + 1):
        current = trim(data, steps)
        pdf, pages = compile_cv(profile, current)
        if pages == 1:
            current, pdf = _refill(profile, data, steps, current, pdf)
            out_path = Path(out_path)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_bytes(pdf)
            if steps:
                log.info("CV recortado %d paso(s) para entrar en una página: %s", steps, out_path.name)
            return out_path, current, 1
    return None, current, pages


def _refill(profile: Profile, data: dict, steps: int, current: dict, pdf: bytes) -> tuple[dict, bytes]:
    """Devuelve lo recortado que todavía entra en la página (design D13).

    La escalera recorta en orden y se detiene en el primer paso que entra, así que el último recorte puede dejar
    lugar libre. Se prueba deshacer cada recorte anterior, del más importante (el último aplicado) al menos
    importante, y se conserva cada uno que siga entrando en una página. El último paso no se prueba: sin él no entraba.
    """
    applied = set(range(steps))
    for k in reversed(range(steps - 1)):
        candidate = apply_steps(data, applied - {k})
        if candidate == current:
            continue  # un recorte posterior ya quita lo mismo
        candidate_pdf, pages = compile_cv(profile, candidate)
        if pages == 1:
            applied.discard(k)
            current, pdf = candidate, candidate_pdf
    return current, pdf


def cv_filename(profile: Profile, job: dict) -> str:
    comp = re.sub(r"[^A-Za-z0-9]+", "_", job["company"]).strip("_")[:30]
    return f"{profile.first_name}_{profile.last_name}_CV_{comp}_{job['id']}.pdf"

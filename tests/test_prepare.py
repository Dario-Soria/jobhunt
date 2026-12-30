"""Grupo 7: preparación de materiales (spec application-preparation)."""
import json

from jobhunt.discovery import start_run, upsert_job
from jobhunt.llm import LLM
from jobhunt.models import RawJob
from jobhunt.prepare import cv as cvmod
from jobhunt.prepare.judge import Verdict, generate_with_judge
from jobhunt.prepare.pipeline import prepare_job
from jobhunt.state import transition
from tests.conftest import FakeClaude, default_responder


def _qualified_job(conn, **kw):
    base = dict(source="ashby", source_id="1", company="Vapi", title="Solutions Engineer", location="Remote - LATAM",
                remote=True, url="https://jobs.ashbyhq.com/vapi/1", apply_url="https://jobs.ashbyhq.com/vapi/1/application",
                ats="ashby", description="Voice AI platform. Build agents with customers.")
    base.update(kw)
    jid = upsert_job(conn, RawJob(**base), start_run(conn))[0]
    conn.execute("INSERT INTO scores(job_id, score, at) VALUES (?, 90, 'now')", (jid,))
    transition(conn, jid, "qualified", "puntaje 90")
    return dict(conn.execute("SELECT j.*, s.score FROM jobs j JOIN scores s ON s.job_id = j.id WHERE j.id = ?", (jid,)).fetchone())


def _pdf_text(pdf) -> str:
    from pypdf import PdfReader

    return " ".join("\n".join(page.extract_text() for page in PdfReader(str(pdf)).pages).split())


def _long_profile(profile, roles=4, bullets=7):
    """Perfil con varios puestos consecutivos en Fortra y muchos logros largos (como el perfil real)."""
    from jobhunt.profile import Certification, Experience, Fact, Project

    text = "Delivered enterprise automation implementations across several regions with customers and engineering " * 2
    fortra = [Experience(company="Fortra", title=f"Role {i}", start=f"Jan {2020 - 2 * i}", end=f"Dec {2021 - 2 * i}",
                         location="Argentina", bullets=[Fact(text=f"{text}(fortra {i}.{j}).") for j in range(2)])
              for i in range(roles)]
    devrev = profile.experience[0].model_copy(update={"bullets": [Fact(text=f"{text}(devrev {j}).") for j in range(bullets)]})
    tango = Experience(company="Tango/04", title="Technical Consultant", start="2007", end="May 2012", location="Argentina",
                       bullets=[Fact(text="Delivered monitoring implementations.")])
    projects = [Project(name=f"Project {i}", url=f"https://example.com/{i}", start="2026",
                        bullets=[Fact(text=f"{text}(project {i}.{j}).") for j in range(3)]) for i in range(4)]
    return profile.model_copy(update={"experience": [devrev, *fortra, tango], "projects": projects,
                                      "certifications": [Certification(name=f"Certification {i}") for i in range(6)],
                                      "skills": [f"Skill {i}" for i in range(20)], "stack": []})


WHY = "I built voice AI agents for enterprise customers at DevRev, which is what this role does with customers."


def test_cv_copies_profile_facts_verbatim(profile):
    sel = {"why_hire": WHY, "experience_bullets": [{"experience_index": 0, "bullet_indices": [1, 99, 0]}],
           "project_order": [5, 0], "skills": ["Python", "Kubernetes", "voice ai"], "certification_order": [0]}
    data = cvmod.build_cv_data(profile, sel, "Vapi")
    assert data["experience"][0]["bullets"][0] == profile.experience[0].bullets[1].text  # reordenado
    assert len(data["experience"]) == len(profile.experience)  # no se quita ningún empleo
    assert data["skills"] == ["Python", "Voice AI"]  # Kubernetes no está en el perfil: se descarta
    assert data["why_hire"] == WHY and data["company"] == "Vapi"
    assert cvmod.unsupported_cv_facts(profile, data) == []


def test_cv_fact_check_detects_inventions(profile):
    data = cvmod.build_cv_data(profile, {"experience_bullets": [], "project_order": [], "skills": []})
    data["experience"][0]["bullets"].append("Grew revenue 300% at Google.")
    data["experience"][0]["titles"].append({"title": "VP of Engineering", "start": "2020", "end": "2021"})
    data["skills"].append("Rust")
    data["certifications"].append("AWS Solutions Architect")
    problems = cvmod.unsupported_cv_facts(profile, data)
    for invented in ("Grew revenue", "Rust", "VP of Engineering", "AWS Solutions Architect"):
        assert any(invented in p for p in problems)


# ---- puestos de una misma empresa agrupados (design D4)

def test_consecutive_roles_at_one_company_are_grouped(profile):
    groups = cvmod.group_experience(_long_profile(profile))
    assert [g["company"] for g in groups] == ["DevRev", "Fortra", "Tango/04"]
    fortra = groups[1]
    assert [t["title"] for t in fortra["titles"]] == ["Role 0", "Role 1", "Role 2", "Role 3"]
    assert (fortra["start"], fortra["end"]) == ("Jan 2014", "Dec 2021")  # inicio del más antiguo, fin del más reciente
    assert fortra["position"] == "Role 0" and len(fortra["bullets"]) == 8


def test_alternating_companies_are_not_grouped(profile):
    a, b = profile.experience
    p = profile.model_copy(update={"experience": [a, b, a]})
    assert [g["company"] for g in cvmod.group_experience(p)] == [a.company, b.company, a.company]


def test_single_role_is_its_own_group(profile):
    groups = cvmod.group_experience(profile)
    assert len(groups) == 2 and all(len(g["titles"]) == 1 for g in groups)


def test_profile_keeps_each_role_for_forms(profile):
    p = _long_profile(profile)
    cvmod.build_cv_data(p, {})
    assert len(p.experience) == 6 and p.experience[1].title == "Role 0"  # el agrupado es solo una vista


def test_selection_by_index_maps_to_grouped_bullets(profile):
    p = _long_profile(profile)
    assert "EXPERIENCE 1: Role 0 / Role 1 / Role 2 / Role 3 — Fortra (Jan 2014 - Dec 2021)" in cvmod._indexed_profile(p)
    data = cvmod.build_cv_data(p, {"experience_bullets": [{"experience_index": 1, "bullet_indices": [7, 0, 3, 5]}]})
    got = data["experience"][1]["bullets"]
    assert [b[-13:] for b in got] == ["(fortra 3.1).", "(fortra 0.0).", "(fortra 1.1)."]  # tope 3, en el orden pedido
    assert cvmod.unsupported_cv_facts(p, data) == []


def test_initial_caps(profile):
    p = _long_profile(profile)
    data = cvmod.build_cv_data(p, {"skills": [f"Skill {i}" for i in range(20)]})
    assert [len(e["bullets"]) for e in data["experience"]] == [5, 3, 1]
    assert [e["company"] for e in data["experience"]] == ["DevRev", "Fortra", "Tango/04"]  # todas las empresas
    assert len(data["projects"]) == 2 and all(len(pr["bullets"]) == 2 for pr in data["projects"])
    assert len(data["skills"]) == 12 and len(data["certifications"]) == 3


def test_projects_and_certifications_follow_relevance_order(profile):
    p = _long_profile(profile)
    data = cvmod.build_cv_data(p, {"project_order": [3, 1, 0, 2], "certification_order": [5, 2]})
    assert [pr["name"] for pr in data["projects"]] == ["Project 3", "Project 1"]
    assert data["certifications"] == ["Certification 5", "Certification 2", "Certification 0"]


# ---- logros de proyectos según el aviso (design D12)

def test_project_bullets_follow_the_relevance_order_for_the_job(profile):
    p = _long_profile(profile)
    sel = {"project_order": [1, 0], "project_bullets": [{"project_index": 1, "bullet_indices": [2, 99, 0, 1]},
                                                        {"project_index": 0, "bullet_indices": [1]}]}
    data = cvmod.build_cv_data(p, sel)
    texts = lambda i: [b.text for b in p.projects[i].bullets]
    assert data["projects"][0]["bullets"] == [texts(1)[2], texts(1)[0]]  # el más relevante primero; el tope corta el resto
    assert data["projects"][1]["bullets"] == [texts(0)[1]]
    assert cvmod.trim(data, 1)["projects"][0]["bullets"] == [texts(1)[2]]  # el recorte conserva el más relevante
    assert cvmod.unsupported_cv_facts(p, data) == []


def test_project_focus_trims_experience_before_projects(profile):
    p = _long_profile(profile)
    data = cvmod.build_cv_data(p, {"why_hire": WHY, "focus": "projects", "skills": [f"Skill {i}" for i in range(20)]}, "Vapi")

    def shape(d):
        return ([len(e["bullets"]) for e in d["experience"]], [len(pr["bullets"]) for pr in d["projects"]],
                len(d["skills"]), len(d["certifications"]))

    steps = cvmod.trim_steps(data)
    assert steps is cvmod.PROJECT_FOCUS_STEPS
    assert [shape(cvmod.trim(data, n)) for n in range(len(steps) + 1)] == [
        ([5, 3, 1], [2, 2], 12, 3),
        ([4, 3, 1], [2, 2], 12, 3),   # 1. puesto más reciente: 5 a 4
        ([3, 3, 1], [2, 2], 12, 3),   # 2. puesto más reciente: 4 a 3
        ([3, 3, 1], [2, 2], 9, 3),    # 3. habilidades: 12 a 9
        ([3, 2, 1], [2, 2], 9, 3),    # 4. puestos anteriores: 3 a 2
        ([3, 2, 1], [2, 2], 9, 1),    # 5. una sola certificación
        ([2, 2, 1], [2, 2], 9, 1),    # 6. puesto más reciente: 3 a 2
        ([2, 1, 1], [2, 2], 9, 1),    # 7. un logro por empresa anterior
        ([2, 1, 1], [2, 1], 9, 1),    # 8. recién acá los proyectos: un logro en el menos relevante
        ([2, 1, 1], [1, 1], 9, 1),    # 9. un logro por proyecto
        ([2, 1, 1], [1], 9, 1),       # 10. un solo proyecto
    ]
    last = cvmod.trim(data, len(steps))
    assert [e["company"] for e in last["experience"]] == ["DevRev", "Fortra", "Tango/04"]  # nunca quita una empresa


def test_unknown_focus_uses_the_default_ladder(profile):
    data = cvmod.build_cv_data(profile, {"why_hire": WHY, "focus": "certifications"}, "Vapi")
    assert data["focus"] == "experience" and cvmod.trim_steps(data) is cvmod.TRIM_STEPS
    assert cvmod.trim_steps({}) is cvmod.TRIM_STEPS  # CV guardado antes de que existiera el foco


def test_selection_must_order_the_bullets_of_every_shown_project(profile):
    p = _long_profile(profile)
    full = {"project_order": [3, 1], "focus": "projects",
            "project_bullets": [{"project_index": 3, "bullet_indices": [1, 0]}, {"project_index": 1, "bullet_indices": [0]}]}
    assert cvmod.selection_problems(p, full) == []
    partial = {**full, "project_bullets": [{"project_index": 3, "bullet_indices": [1]}, {"project_index": 1, "bullet_indices": [99]}]}
    assert cvmod.selection_problems(p, partial) == ["project_bullets no ordena los logros del proyecto 1 (Project 1)"]
    assert len(cvmod.selection_problems(p, {"project_order": [3, 1]})) == 3  # dos proyectos sin orden y sin foco


def test_incomplete_selection_is_asked_again_once(cfg, conn, profile):
    prompts = []

    def responder(system, prompt, kw):
        out = default_responder(system, prompt, kw)
        if "tailor a one-page resume" in system.lower():
            prompts.append(prompt)
            if len(prompts) == 1:
                out = {**out, "project_bullets": []}
        return out

    sel = cvmod.select_content(LLM(cfg, conn, client=FakeClaude(responder)), profile, {"company": "Vapi", "title": "SE"})
    assert len(prompts) == 2 and "project_bullets no ordena" in prompts[1]
    assert cvmod.selection_problems(profile, sel) == []


def test_cv_with_unordered_project_bullets_is_not_sent(cfg, conn, profile, http):
    def responder(system, prompt, kw):
        out = default_responder(system, prompt, kw)
        return {**out, "project_bullets": []} if "tailor a one-page resume" in system.lower() else out

    job = _qualified_job(conn)
    state = prepare_job(conn, cfg, profile, LLM(cfg, conn, client=FakeClaude(responder)), http, job)
    assert state == "manual"
    q = conn.execute("SELECT details FROM manual_queue WHERE job_id = ?", (job["id"],)).fetchone()
    assert "project_bullets no ordena" in q["details"]


# ---- sección inicial (design D5)

def test_company_name_is_cleaned_for_the_heading():
    assert cvmod.clean_company_name("OMNIX AI Corp") == "Omnix AI"
    assert cvmod.clean_company_name("THE CLEARPOINT AI") == "The Clearpoint AI"
    assert cvmod.clean_company_name("Grafana Labs") == "Grafana Labs"
    assert cvmod.clean_company_name("Acme, Inc.") == "Acme"
    assert cvmod.clean_company_name("WON") == "WON"  # una sola palabra: puede ser una sigla


def test_opening_section_over_60_words_is_rewritten(profile):
    from jobhunt.prepare.judge import hard_checks

    long = cvmod.build_cv_data(profile, {"why_hire": "word " * 61}, "Vapi")
    assert any("61 palabras" in p for p in hard_checks("cv", cvmod.cv_text(long)))
    assert any("61 palabras" in p for p in cvmod.why_hire_problems(long))
    ok = cvmod.build_cv_data(profile, {"why_hire": WHY}, "Vapi")
    assert hard_checks("cv", cvmod.cv_text(ok)) == [] and cvmod.why_hire_problems(ok) == []
    assert hard_checks("cv", cvmod.cv_text(cvmod.build_cv_data(profile, {}, "Vapi")))  # sin texto inicial

    drafts = iter([cvmod.cv_text(long), cvmod.cv_text(ok)])
    text, v, attempts = generate_with_judge(lambda fb: next(drafts), lambda t: Verdict(True), "cv")
    assert attempts == 2 and v.approved and WHY in text  # el exceso dispara una reescritura


def test_judge_sees_the_whole_cv(profile):
    text = cvmod.cv_text(cvmod.build_cv_data(profile, {"why_hire": WHY}, "Vapi"))
    assert text.startswith("Opening section (heading: Why Vapi should hire me): I built voice AI agents")
    assert profile.experience[0].bullets[0].text in text and profile.projects[0].bullets[0].text in text
    assert "Skills: " in text and "Certifications: Scrum Foundation (CertiProf)" in text


# ---- sección Skills: solo habilidades técnicas, nunca procesos ni empresas (design D9)

def test_practices_never_reach_the_skills_section(profile, tmp_path):
    assert profile.practices == ["Solutions Engineering", "Pre-Sales Engineering"]
    assert "Solutions Engineering" not in cvmod._indexed_profile(profile).split("ALLOWED SKILLS:")[1].split("\n")[0]
    # Aunque el LLM las pida, y aunque no pida nada, no entran.
    asked = cvmod.build_cv_data(profile, {"why_hire": WHY, "skills": ["Pre-Sales Engineering", "Python", "Solutions Engineering"]}, "Vapi")
    assert asked["skills"] == ["Python"]
    default = cvmod.build_cv_data(profile, {"why_hire": WHY}, "Vapi")
    assert default["skills"] == ["AI Agents", "Voice AI", "Python", "AWS", "Anthropic Claude"]
    pdf, _, _ = cvmod.render_one_page(profile, default, tmp_path / "cv.pdf")
    skills_line = _pdf_text(pdf).split("SKILLS")[1].split("PROJECTS")[0]
    assert "Solutions Engineering" not in skills_line and "Pre-Sales" not in skills_line
    assert any("Practices: Solutions Engineering" in f for f in profile.facts())  # siguen siendo hechos del perfil
    data = dict(default, skills=[*default["skills"], "Pre-Sales Engineering"])
    assert any("Pre-Sales Engineering" in p for p in cvmod.unsupported_cv_facts(profile, data))


def test_hiring_company_is_never_listed_as_a_skill(profile):
    p = profile.model_copy(update={"stack": ["Python", "ElevenLabs", "ElevenLabs API"]})
    for company in ("ElevenLabs", "ELEVENLABS Inc.", "Eleven Labs"):
        data = cvmod.build_cv_data(p, {"why_hire": WHY, "skills": ["ElevenLabs", "Python", "ElevenLabs API"]}, company)
        assert data["skills"] == ["Python", "ElevenLabs API"]
        assert "ElevenLabs" not in cvmod.build_cv_data(p, {"why_hire": WHY}, company)["skills"]
    other = cvmod.build_cv_data(p, {"why_hire": WHY, "skills": ["ElevenLabs"]}, "Vapi")
    assert other["skills"] == ["ElevenLabs"]
    forced = dict(other, company="ElevenLabs")
    assert any("nombre de la empresa" in x for x in cvmod.unsupported_cv_facts(p, forced))


def test_skills_are_not_repeated(profile):
    data = cvmod.build_cv_data(profile, {"why_hire": WHY}, "Vapi")  # "Python" está en skills y en stack
    assert data["skills"].count("Python") == 1


# ---- formato del texto: fechas, rayas y encabezado (design D10)

def test_dates_have_one_format_and_no_typographic_dashes(profile, tmp_path):
    import re

    from jobhunt.profile import Certification, Fact

    assert cvmod.date_range("Mar 2025", "Nov 2026") == "Mar 2025 - Nov 2026"
    assert cvmod.plain_dashes("2019–2020 — a‑b − c") == "2019-2020 - a-b - c"
    exp = profile.experience[0].model_copy(update={"bullets": [Fact(text="Cut handling time 20–30% — measured on real tickets.")]})
    p = profile.model_copy(update={"experience": [exp, profile.experience[1]], "name": "Jane Doe–Smith",
                                   "education": ["UTN — Coursework in Systems Engineering"],
                                   "certifications": [Certification(name="Scrum Foundation", issuer="Certi–Prof")]})
    data = cvmod.build_cv_data(p, {"why_hire": "I shipped agents – and tests — at DevRev for this role."}, "Vapi")
    pdf, _, _ = cvmod.render_one_page(p, data, tmp_path / "cv.pdf")
    text = _pdf_text(pdf)
    assert not re.search(r"[\u2010-\u2015\u2212]", text)  # ninguna raya tipográfica llega al PDF
    assert "--" not in text and "- -" not in text
    assert "Mar 2025 - Nov 2026" in text and "May 2012 - Jan 2025" in text
    assert "Cut handling time 20-30% - measured on real tickets." in text and "UTN - Coursework" in text
    assert cvmod.unsupported_cv_facts(p, data) == []  # el contenido se sigue comparando con el perfil original


def test_header_has_only_city_and_country(profile, tmp_path):
    p = profile.model_copy(update={"timezone": "UTC-3 (America/Argentina/Buenos_Aires)"})
    data = cvmod.build_cv_data(p, {"why_hire": WHY}, "Vapi")
    assert cvmod.typst_data(p, data)["address"] == "Buenos Aires, Argentina"
    pdf, _, _ = cvmod.render_one_page(p, data, tmp_path / "cv.pdf")
    text = _pdf_text(pdf)
    assert "UTC" not in text and "America/" not in text and "remote" not in text.lower()


def test_certifications_show_the_issuer_after_the_name(profile):
    from jobhunt.profile import Certification

    p = profile.model_copy(update={"certifications": [Certification(name="Workflows and Automation", issuer="DevRev"),
                                                      Certification(name="Scrum Foundation")]})
    data = cvmod.build_cv_data(p, {"why_hire": WHY}, "Vapi")
    assert data["certifications"] == ["Workflows and Automation (DevRev)", "Scrum Foundation"]
    assert cvmod.unsupported_cv_facts(p, data) == []


# ---- template silver-dev-cv con Typst (design D1)

def test_cv_pdf_follows_the_template_order(profile, tmp_path):
    data = cvmod.build_cv_data(profile, {"why_hire": WHY}, "Vapi")
    pdf, used, pages = cvmod.render_one_page(profile, data, tmp_path / "cv.pdf")
    assert pdf.exists() and pdf.read_bytes()[:4] == b"%PDF" and pages == 1 and used == data
    text = _pdf_text(pdf)
    order = ["Jane Doe", "Buenos Aires, Argentina", "WHY VAPI SHOULD HIRE ME", WHY, "EXPERIENCE", "SKILLS", "PROJECTS",
             "EDUCATION", "Certifications: Scrum Foundation (CertiProf)"]
    positions = [text.index(s) for s in order]
    assert positions == sorted(positions)
    assert "Languages: English (fluent), Spanish (native)" in text
    assert "Last updated" not in text and profile.summary not in text  # sin pie de fecha ni resumen genérico
    from pypdf import PdfReader

    assert all(not page.images for page in PdfReader(str(pdf)).pages)  # sin fotos ni imágenes


def test_template_is_compiled_offline_from_the_local_copy():
    main = (cvmod.TEMPLATES / "cv.typ").read_text(encoding="utf-8")
    assert '#import "silver-dev-cv.typ"' in main and "@preview" not in main
    assert "Version: 1.0.2" in (cvmod.TEMPLATES / "silver-dev-cv.typ").read_text(encoding="utf-8")
    assert "MIT License" in (cvmod.TEMPLATES / "silver-dev-cv.LICENSE").read_text(encoding="utf-8")
    assert not (cvmod.TEMPLATES / "cv.html.j2").exists()


def test_cv_without_projects_omits_the_section(profile, tmp_path):
    p = profile.model_copy(update={"projects": []})
    pdf, _, _ = cvmod.render_one_page(p, cvmod.build_cv_data(p, {"why_hire": WHY}, "Vapi"), tmp_path / "cv.pdf")
    text = _pdf_text(pdf)
    assert "PROJECTS" not in text and text.index("SKILLS") < text.index("EDUCATION")


def test_grouped_block_shows_every_title_and_the_full_range(profile, tmp_path):
    p = _long_profile(profile, bullets=1)
    data = cvmod.trim(cvmod.build_cv_data(p, {"why_hire": WHY}, "Vapi"), len(cvmod.TRIM_STEPS))
    pdf, _ = cvmod.compile_cv(p, data)
    (tmp_path / "cv.pdf").write_bytes(pdf)
    text = _pdf_text(tmp_path / "cv.pdf")
    assert "Jan 2014 - Dec 2021" in text and text.count("Fortra") == 1
    assert "Previously: Role 1 (2018-2019); Role 2 (2016-2017); Role 3 (2014-2015)" in text
    assert text.index("Role 0") < text.index("Previously:")


def test_typst_special_characters_come_out_literal(profile, tmp_path):
    from jobhunt.profile import Fact

    odd = "Cut costs by $1,200 with C# and *bold* _moves_ @scale #1 <tag> [x] \\ `code` ~ 50%."
    exp = profile.experience[0].model_copy(update={"bullets": [Fact(text=odd)]})
    p = profile.model_copy(update={"experience": [exp, profile.experience[1]]})
    data = cvmod.build_cv_data(p, {"why_hire": "Why #1 $pend *now* at @Vapi_AI?"}, "R&D #1 $ Co_op")
    pdf, _, pages = cvmod.render_one_page(p, data, tmp_path / "cv.pdf")
    text = _pdf_text(pdf)
    assert pages == 1 and odd in text and "Why #1 $pend *now* at @Vapi_AI?" in text and "WHY R&D #1 $ CO_OP SHOULD" in text


def test_github_link_is_optional(profile, tmp_path):
    def contacts(p):
        return [c["text"] for c in cvmod.typst_data(p, cvmod.build_cv_data(p, {"why_hire": WHY}, "Vapi"))["contacts"]]

    assert contacts(profile) == ["linkedin.com/in/janedoe", "github.com/janedoe", "jane.doe@example.com", "+54 11 0000-0000"]
    off = profile.model_copy(update={"links": profile.links.model_copy(update={"show_github": False})})
    assert contacts(off) == ["linkedin.com/in/janedoe", "jane.doe@example.com", "+54 11 0000-0000"]
    empty = profile.model_copy(update={"links": profile.links.model_copy(update={"github": ""})})
    assert "" not in contacts(empty) and len(contacts(empty)) == 3  # nunca un enlace vacío al template
    pdf, _, _ = cvmod.render_one_page(off, cvmod.build_cv_data(off, {"why_hire": WHY}, "Vapi"), tmp_path / "cv.pdf")
    text = _pdf_text(pdf)
    assert "github" not in text.lower() and "linkedin.com/in/janedoe" in text


def test_missing_font_is_an_error_not_a_silent_fallback(profile, monkeypatch, tmp_path):
    import pytest

    templates = tmp_path / "templates"
    templates.mkdir()
    for name in cvmod.TYPST_FILES:
        src = (cvmod.TEMPLATES / name).read_text(encoding="utf-8")
        (templates / name).write_text(src.replace('font-type: "Times New Roman"', 'font-type: "No Such Font XYZ"'), encoding="utf-8")
    monkeypatch.setattr(cvmod, "TEMPLATES", templates)
    with pytest.raises(cvmod.CvCompileError, match="unknown font family"):
        cvmod.compile_cv(profile, cvmod.build_cv_data(profile, {"why_hire": WHY}, "Vapi"))


# ---- una sola página (design D2)

def test_page_count_comes_from_the_compiled_document(profile):
    short = cvmod.build_cv_data(profile, {"why_hire": WHY}, "Vapi")
    assert cvmod.compile_cv(profile, short)[1] == 1
    p = _long_profile(profile)
    long = cvmod.build_cv_data(p, {"why_hire": WHY}, "Vapi")
    assert cvmod.compile_cv(p, long)[1] == 2


def test_trim_ladder_steps(profile):
    p = _long_profile(profile)
    data = cvmod.build_cv_data(p, {"why_hire": WHY, "skills": [f"Skill {i}" for i in range(20)]}, "Vapi")

    def shape(d):
        return ([len(e["bullets"]) for e in d["experience"]], [len(pr["bullets"]) for pr in d["projects"]],
                len(d["skills"]), len(d["certifications"]))

    assert [shape(cvmod.trim(data, n)) for n in range(len(cvmod.TRIM_STEPS) + 1)] == [
        ([5, 3, 1], [2, 2], 12, 3),
        ([5, 3, 1], [1, 1], 12, 3),   # 1. un logro por proyecto
        ([4, 3, 1], [1, 1], 12, 3),   # 2. puesto más reciente: 5 a 4
        ([3, 3, 1], [1, 1], 12, 3),   # 3. puesto más reciente: 4 a 3
        ([3, 3, 1], [1, 1], 9, 3),    # 4. habilidades: 12 a 9
        ([3, 2, 1], [1, 1], 9, 3),    # 5. puestos anteriores que no son recientes: 3 a 2
        ([3, 2, 1], [1], 9, 3),       # 6. un solo proyecto
        ([3, 2, 1], [1], 9, 1),       # 7. una sola certificación
        ([3, 2, 1], [1], 9, 0),       # 8. sin certificaciones
        ([3, 1, 1], [1], 9, 0),       # 9. un logro por puesto anterior que no es reciente
        ([3, 1, 1], [], 9, 0),        # 10. sin proyectos
        ([3, 1, 1], [], 9, 0),        # 11. puesto anterior reciente: 3 a 2 (acá no hay)
        ([3, 1, 1], [], 9, 0),        # 12. puesto anterior reciente: 2 a 1 (acá no hay)
    ]
    assert shape(data) == ([5, 3, 1], [2, 2], 12, 3)  # trim no modifica el original
    last = cvmod.trim(data, len(cvmod.TRIM_STEPS))
    assert [e["company"] for e in last["experience"]] == ["DevRev", "Fortra", "Tango/04"]  # nunca quita una empresa
    assert last["experience"][0]["bullets"] == data["experience"][0]["bullets"][:3]  # recorta desde el final
    assert cvmod.unsupported_cv_facts(p, last) == []


def test_overflowing_cv_is_trimmed_to_one_page(profile, tmp_path):
    p = _long_profile(profile)
    data = cvmod.build_cv_data(p, {"why_hire": WHY}, "Vapi")
    pdf, used, pages = cvmod.render_one_page(p, data, tmp_path / "cv.pdf")
    from pypdf import PdfReader

    assert pages == 1 and len(PdfReader(str(pdf)).pages) == 1
    assert used != data and [e["company"] for e in used["experience"]] == ["DevRev", "Fortra", "Tango/04"]


def test_cv_that_never_fits_goes_to_manual_queue_and_report(cfg, conn, profile, http, monkeypatch):
    from datetime import datetime

    from jobhunt import report

    monkeypatch.setattr(cvmod, "compile_cv", lambda p, d: (b"%PDF-1.7", 2))
    job = _qualified_job(conn)
    state = prepare_job(conn, cfg, profile, LLM(cfg, conn, client=FakeClaude(default_responder)), http, job)
    assert state == "manual"
    q = conn.execute("SELECT reason, details FROM manual_queue WHERE job_id = ?", (job["id"],)).fetchone()
    assert q["reason"] == "el CV no entra en una página" and "2 páginas" in q["details"]
    m = conn.execute("SELECT judge_ok, path FROM materials WHERE job_id = ? AND kind = 'cv'", (job["id"],)).fetchone()
    assert m["judge_ok"] == 0 and not m["path"] and not list((cfg.data_dir / "cvs").glob("*.pdf"))  # no se usa para postular
    d = report.collect(conn, cfg, now=datetime.now().astimezone())
    assert "el CV no entra en una página" in report.to_text(d)


def test_judge_rejects_invented_claim_then_rewrites_once():
    drafts = iter(["I led a team of 500 at Google.", "I built support agents at DevRev."])
    verdicts = iter([Verdict(False, ["afirmación inventada"], ["led a team of 500 at Google"]), Verdict(True)])
    feedbacks = []

    def gen(feedback):
        feedbacks.append(feedback)
        return next(drafts)

    text, v, attempts = generate_with_judge(gen, lambda t: next(verdicts), "email")
    assert attempts == 2 and v.approved and text.startswith("I built")
    assert "Google" in feedbacks[1]  # el feedback del juez llega a la reescritura


def test_double_rejection_goes_to_manual_queue(cfg, conn, profile, http):
    def responder(system, prompt, kw):
        if "strict reviewer" in system.lower():
            return {"approved": False, "problems": ["inventa métricas"], "unsupported_claims": ["300%"]}
        return default_responder(system, prompt, kw)

    job = _qualified_job(conn)
    state = prepare_job(conn, cfg, profile, LLM(cfg, conn, client=FakeClaude(responder)), http, job)
    assert state == "manual"
    q = conn.execute("SELECT reason, details FROM manual_queue WHERE job_id = ?", (job["id"],)).fetchone()
    assert "juez" in q["reason"] and "300%" in q["details"]
    assert conn.execute("SELECT attempts FROM materials WHERE kind = 'cv'").fetchone()["attempts"] == 2


def test_prepare_produces_all_materials(cfg, conn, profile, http, tmp_path):
    from tests.test_profile import CSV
    from jobhunt.connections import import_connections

    p = tmp_path / "Connections.csv"
    p.write_text(CSV.replace("DevRev", "Vapi"), encoding="utf-8")
    import_connections(conn, p)
    job = _qualified_job(conn, extra={"emails": ["ana@vapi.ai"]})
    state = prepare_job(conn, cfg, profile, LLM(cfg, conn, client=FakeClaude(default_responder)), http, job)
    assert state == "prepared"
    kinds = {r["kind"]: dict(r) for r in conn.execute("SELECT * FROM materials WHERE job_id = ?", (job["id"],))}
    assert {"cv", "email", "linkedin_referral"} <= set(kinds)
    # Ashby no publica sus preguntas: no se escriben respuestas genéricas (las reales se responden al llenar el formulario).
    assert "answers" not in kinds
    assert kinds["cv"]["path"].endswith(".pdf") and kinds["cv"]["judge_ok"] == 1
    cv = json.loads(kinds["cv"]["content"])
    assert cv["company"] == "Vapi" and cv["why_hire"] and "headline" not in cv
    assert kinds["email"]["target"] == "ana@vapi.ai" and kinds["email"]["content"].startswith("Subject:")
    assert kinds["linkedin_referral"]["target"] == "Ana Pérez"


def test_answers_only_for_real_greenhouse_questions(cfg, conn, profile):
    from jobhunt.http import Http
    from tests.conftest import make_transport

    questions = {"questions": [
        {"label": "First Name", "required": True, "fields": [{"type": "input_text"}]},
        {"label": "Why do you want to work at Kore.ai?", "required": True, "fields": [{"type": "textarea"}]},
    ]}
    http = Http(transport=make_transport({"jobs/77?questions=true": (200, json.dumps(questions), "application/json")}))
    job = _qualified_job(conn, source="greenhouse", source_id="77", company="Kore.ai", ats="greenhouse",
                         url="https://boards.greenhouse.io/koreaiinc/jobs/77", apply_url="https://boards.greenhouse.io/koreaiinc/jobs/77",
                         extra={"board": "koreaiinc", "job_id": 77})
    claude = FakeClaude(default_responder)
    assert prepare_job(conn, cfg, profile, LLM(cfg, conn, client=claude), http, job) == "prepared"
    row = conn.execute("SELECT content FROM materials WHERE job_id = ? AND kind = 'answers'", (job["id"],)).fetchone()
    answers = json.loads(row["content"])
    assert [a["question"] for a in answers] == ["Why do you want to work at Kore.ai?"]
    http.close()


def test_old_qualified_posts_are_not_prepared(cfg, conn, profile, http):
    """Caso del 19/12/2026: avisos de hace meses (A.Team de 2024, N-iX de agosto) se prepararon con el modelo grande."""
    from jobhunt.prepare.pipeline import prepare_qualified

    old = _qualified_job(conn, posted_at="2024-06-16T18:08:52+00:00")
    claude = FakeClaude(default_responder)
    stats = prepare_qualified(conn, cfg, profile, LLM(cfg, conn, client=claude), http)
    assert stats["too_old"] == 1 and stats["prepared"] == 0 and not claude.calls
    row = conn.execute("SELECT state, state_reason FROM jobs WHERE id = ?", (old["id"],)).fetchone()
    assert row["state"] == "discarded" and "más de 14 días" in row["state_reason"]


def test_aggregator_job_placed_elsewhere_on_company_portal_is_discarded_before_preparing(cfg, conn, profile, http):
    """Caso Grafana (18/12/2026): el agregador dice "Anywhere"/LATAM, el portal real de la empresa otro país."""
    from jobhunt.prepare.pipeline import prepare_qualified

    job = _qualified_job(conn, source="weworkremotely", ats="weworkremotely", url="https://weworkremotely.com/x",
                         apply_url="https://weworkremotely.com/x")
    claude = FakeClaude(default_responder)
    stats = prepare_qualified(conn, cfg, profile, LLM(cfg, conn, client=claude), http)
    assert stats["discarded_location"] == 1 and not claude.calls
    row = conn.execute("SELECT state, state_reason FROM jobs WHERE id = ?", (job["id"],)).fetchone()
    assert row["state"] == "discarded" and "portal de la empresa" in row["state_reason"] and "San Francisco" in row["state_reason"]


def test_company_in_cooldown_is_not_prepared(cfg, conn, profile, http):
    """Caso Niuro/Nortal (18/12/2026): con envío reciente a la empresa, no se gasta en preparar otro aviso suyo."""
    from jobhunt.db import now_iso
    from jobhunt.prepare.pipeline import prepare_qualified

    job = _qualified_job(conn)
    other = upsert_job(conn, RawJob(source="ashby", source_id="2", company="Vapi", title="AI Engineer", location="Remote",
                                    remote=True, description="x"), start_run(conn))[0]
    conn.execute("INSERT INTO deliveries(job_id, company_norm, channel, status, at) VALUES (?, ?, 'ats', 'sent', ?)",
                 (other, job["company_norm"], now_iso()))
    claude = FakeClaude(default_responder)
    stats = prepare_qualified(conn, cfg, profile, LLM(cfg, conn, client=claude), http)
    assert stats["waiting_cooldown"] == 1 and stats["prepared"] == 0 and claude.calls == []
    assert conn.execute("SELECT state FROM jobs WHERE id = ?", (job["id"],)).fetchone()["state"] == "qualified"


# ---- siempre el formato vigente: CV viejos, chequeo previo y bloqueos (design D11)

OLD_CV = '{"headline": "AI Solutions Engineer", "summary": "Old two-page format."}'


def _with_old_cv(conn, tmp_path, state, sid):
    job = _qualified_job(conn, source_id=sid, company=f"Co{sid}", url=f"https://jobs.ashbyhq.com/co/{sid}",
                         apply_url=f"https://jobs.ashbyhq.com/co/{sid}/application")
    old = tmp_path / f"old_{sid}.pdf"
    old.write_bytes(b"%PDF-1.4 old")
    conn.execute("INSERT INTO materials(job_id, kind, content, path, judge_ok, created_at) VALUES (?, 'cv', ?, ?, 1, 'old')",
                 (job["id"], OLD_CV, str(old)))
    transition(conn, job["id"], state, "test")
    if state == "manual":
        from jobhunt.prepare.pipeline import enqueue_manual

        enqueue_manual(conn, job["id"], "ats", "CAPTCHA", job["apply_url"])
    conn.commit()
    return job, old


def test_every_new_cv_carries_the_current_format(profile):
    data = cvmod.build_cv_data(profile, {"why_hire": WHY}, "Vapi")
    assert data["format"] == cvmod.FORMAT
    assert cvmod.is_current({"content": json.dumps(data)})
    for old in (None, {}, {"content": None}, {"content": "{}"}, {"content": OLD_CV}, {"content": "not json"},
                {"content": json.dumps({**data, "format": cvmod.FORMAT - 1})}):
        assert not cvmod.is_current(old)


def test_pending_applications_with_an_old_cv_are_regenerated(cfg, conn, profile, http, tmp_path):
    from jobhunt.prepare.pipeline import prepare_qualified, stale_cv_jobs

    prepared, _ = _with_old_cv(conn, tmp_path, "prepared", "10")
    manual, _ = _with_old_cv(conn, tmp_path, "manual", "11")
    assert {j["id"] for j in stale_cv_jobs(conn)} == {prepared["id"], manual["id"]}
    stats = prepare_qualified(conn, cfg, profile, LLM(cfg, conn, client=FakeClaude(default_responder)), http)
    assert stats["cv_refreshed"] == 2 and stats["cv_refresh_rejected"] == 0 and stale_cv_jobs(conn) == []
    for job, state in ((prepared, "prepared"), (manual, "manual")):
        m = dict(conn.execute("SELECT * FROM materials WHERE job_id = ? AND kind = 'cv' ORDER BY id DESC LIMIT 1", (job["id"],)).fetchone())
        assert cvmod.is_current(m) and m["judge_ok"] == 1 and _pdf_text(m["path"]).count("SHOULD HIRE ME") == 1
        assert conn.execute("SELECT state FROM jobs WHERE id = ?", (job["id"],)).fetchone()["state"] == state  # no cambia de estado
    # La segunda corrida no vuelve a gastar en ellas.
    claude = FakeClaude(default_responder)
    again = prepare_qualified(conn, cfg, profile, LLM(cfg, conn, client=claude), http)
    assert claude.calls == [] and "cv_refreshed" not in again


def test_old_cv_that_cannot_be_regenerated_is_never_used(cfg, conn, profile, http, tmp_path, monkeypatch):
    from jobhunt import pending
    from jobhunt.deliver.pipeline import deliver_ats, deliver_prepared
    from jobhunt.prepare.pipeline import prepare_qualified
    from tests.conftest import FakeFiller, FakeMailer

    job, old = _with_old_cv(conn, tmp_path, "prepared", "12")
    filler, mailer = FakeFiller(), FakeMailer()
    # Sin regenerar (por ejemplo, sin LLM): el envío queda bloqueado y el CV viejo no se sube ni se adjunta.
    assert deliver_ats(conn, cfg, profile, None, job, filler) == "blocked:cv_format"
    stats = deliver_prepared(conn, cfg, profile, None, mailer, filler)
    assert stats["blocked"].get("cv_format") and filler.calls == [] and mailer.sent == []
    assert prepare_qualified(conn, cfg, profile, None, http)["cv_stale_pending"] == 1  # y queda a la vista
    # Si al regenerarlo el juez lo rechaza, pasa a la cola manual y el viejo tampoco se ofrece ahí.
    def reject(system, prompt, kw):
        if "strict reviewer" in system.lower():
            return {"approved": False, "problems": ["texto inicial genérico"], "unsupported_claims": []}
        return default_responder(system, prompt, kw)

    out = prepare_qualified(conn, cfg, profile, LLM(cfg, conn, client=FakeClaude(reject)), http)
    assert out["cv_refresh_rejected"] == 1
    assert conn.execute("SELECT state FROM jobs WHERE id = ?", (job["id"],)).fetchone()["state"] == "manual"
    items = pending.collect(conn, cfg, profile)["items"]
    assert items[0]["cv_stale"] is True and items[0]["cv_path"] == "" and old.as_uri() not in pending.render(pending.collect(conn, cfg, profile))
    assert "formato anterior" in pending.render(pending.collect(conn, cfg, profile))


def test_broken_cv_toolchain_stops_before_spending_on_the_llm(cfg, conn, profile, http, monkeypatch):
    import builtins

    import pytest

    from jobhunt.prepare.pipeline import prepare_qualified

    _qualified_job(conn)
    cvmod.check_toolchain(profile)  # con todo instalado, no hace nada

    real_import = builtins.__import__

    def no_typst(name, *a, **k):
        if name == "typst":
            raise ImportError("No module named 'typst'")
        return real_import(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", no_typst)
    claude = FakeClaude(default_responder)
    with pytest.raises(cvmod.CvCompileError, match="pip install"):
        prepare_qualified(conn, cfg, profile, LLM(cfg, conn, client=claude), http)
    assert claude.calls == []  # ni una llamada al LLM


def test_run_reports_a_broken_cv_toolchain(cfg, conn, monkeypatch):
    from jobhunt.run import run

    def broken(profile):
        raise cvmod.CvCompileError('falta la dependencia "typst" para generar el CV')

    monkeypatch.setattr(cvmod, "check_toolchain", broken)
    _qualified_job(conn)
    conn.close()
    out = run(cfg, stages={"prepare"}, send_digest=False, llm_client=FakeClaude(default_responder))
    assert any(e["stage"] == "preparación" and "typst" in e["error"] for e in out["errors"])


# ---- CV para un rol técnico: Skills en grupos, puesto anterior reciente y link de la empresa (design D13)

def _technical_profile(profile):
    """Perfil con un puesto actual, uno que terminó hace poco y uno viejo, y Skills en grupos."""
    from datetime import date

    from jobhunt.profile import Experience, Fact

    year = date.today().year
    current = Experience(company="Acme Video", title="Co-founder & AI Engineer", start=f"Feb {year - 1}", end="Present",
                         location="Remote", url="https://www.acmevideo.example",
                         bullets=[Fact(text=f"Built video model routing step {j}.") for j in range(6)])
    recent = profile.experience[0].model_copy(update={"end": f"Nov {year}",
                                                      "bullets": [Fact(text=f"Built agent integration {j}.") for j in range(5)]})
    old = Experience(company="Tango/04", title="Technical Consultant", start="2007", end="May 2012", location="Argentina",
                     bullets=[Fact(text=f"Delivered monitoring implementation {j}.") for j in range(3)])
    groups = {"Backend": ["Python", "Celery", "PostgreSQL"], "Video generation": ["Seedance", "Kling", "Veo"],
              "Cloud": ["AWS", "Docker"]}
    return profile.model_copy(update={"experience": [current, recent, old], "skill_groups": groups})


def test_skills_are_printed_one_line_per_group_in_relevance_order(profile, tmp_path):
    p = _technical_profile(profile)
    data = cvmod.build_cv_data(p, {"why_hire": WHY, "skills": ["Seedance", "Python", "Kling", "AI Agents", "AWS", "Celery"]}, "Mindtech")
    assert data["skills"] == ["Seedance", "Python", "Kling", "AI Agents", "AWS", "Celery"]  # plano para el juez
    assert cvmod.skill_lines(p, data["skills"]) == [
        {"title": "Video generation", "items": ["Seedance", "Kling"]},  # el grupo de la habilidad más relevante va primero
        {"title": "Backend", "items": ["Python", "Celery"]},
        {"title": "Cloud", "items": ["AWS"]},
        {"title": "Other", "items": ["AI Agents"]},  # elegida pero sin grupo
    ]
    pdf, _, _ = cvmod.render_one_page(p, data, tmp_path / "cv.pdf")
    skills = _pdf_text(pdf).split("SKILLS")[1].split("PROJECTS")[0]
    for line in ("Video generation: Seedance, Kling", "Backend: Python, Celery", "Cloud: AWS", "Other: AI Agents"):
        assert line in skills
    assert cvmod.unsupported_cv_facts(p, data) == []


def test_without_groups_skills_stay_on_one_line(profile):
    assert cvmod.skill_lines(profile, ["Python", "AWS"]) == [{"title": "Skills", "items": ["Python", "AWS"]}]
    assert cvmod.skill_lines(profile, []) == []


def test_grouped_skills_allow_more_items(profile):
    many = [f"Tool {i}" for i in range(30)]
    flat = profile.model_copy(update={"stack": many})
    grouped = profile.model_copy(update={"skill_groups": {"Tools": many}})
    assert len(cvmod.build_cv_data(flat, {"skills": many})["skills"]) == 12
    data = cvmod.build_cv_data(grouped, {"skills": many})
    assert len(data["skills"]) == 24
    assert len(cvmod.trim(data, 4)["skills"]) == 18  # el recorte de habilidades quita la cuarta parte
    assert cvmod.skills_cap(grouped) == 24 and cvmod.skills_cap(flat) == 12


def test_a_previous_role_that_ended_recently_keeps_three_bullets(profile):
    p = _technical_profile(profile)
    data = cvmod.build_cv_data(p, {"why_hire": WHY}, "Mindtech")
    assert [len(e["bullets"]) for e in data["experience"]] == [5, 3, 1]  # actual, reciente, viejo
    from datetime import date

    assert cvmod._is_recent("Present") and cvmod._is_recent("Nov 2026", today=date(2026, 12, 28))
    assert cvmod._is_recent("Jan 2026", today=date(2026, 12, 28))  # 11 meses
    assert not cvmod._is_recent("Jan 2025", today=date(2026, 12, 28))  # 23 meses: Fortra no es reciente
    assert not cvmod._is_recent("May 2012") and not cvmod._is_recent("2012")
    last = cvmod.trim(data, len(cvmod.TRIM_STEPS))
    assert [len(e["bullets"]) for e in last["experience"]] == [3, 1, 1]  # último recurso: un logro por empresa anterior


def test_company_link_is_shown_next_to_the_name(profile, tmp_path):
    p = _technical_profile(profile)
    pdf, _, _ = cvmod.render_one_page(p, cvmod.build_cv_data(p, {"why_hire": WHY}, "Mindtech"), tmp_path / "cv.pdf")
    text = _pdf_text(pdf)
    assert "Acme Video | acmevideo.example" in text
    assert "DevRev |" not in text  # sin url, solo el nombre


def test_engineering_roles_put_built_work_and_searchable_skills_first(cfg, conn, profile):
    claude = FakeClaude(default_responder)
    grouped = profile.model_copy(update={"skill_groups": {"Video generation": ["Seedance"]}})
    cvmod.select_content(LLM(cfg, conn, client=claude), grouped, {"company": "Mindtech", "title": "AI Engineer"})
    call = claude.calls[-1]
    assert "designed, built, integrated or deployed comes before pre-sales" in call["system"]
    assert "the ones proving those qualifications come first" in call["system"]
    assert "10-24 skills" in json.dumps(call["messages"])


def test_current_role_focus_trims_everything_else_before_the_current_job(profile):
    p = _long_profile(profile)
    data = cvmod.build_cv_data(p, {"why_hire": WHY, "focus": "current_role", "skills": [f"Skill {i}" for i in range(20)]}, "Vapi")

    def shape(d):
        return ([len(e["bullets"]) for e in d["experience"]], [len(pr["bullets"]) for pr in d["projects"]],
                len(d["skills"]), len(d["certifications"]))

    steps = cvmod.trim_steps(data)
    assert steps is cvmod.CURRENT_ROLE_FOCUS_STEPS
    assert [shape(cvmod.trim(data, n)) for n in range(len(steps) + 1)] == [
        ([5, 3, 1], [2, 2], 12, 3),
        ([5, 3, 1], [1, 1], 12, 3),   # 1. un logro por proyecto
        ([5, 1, 1], [1, 1], 12, 3),   # 2. puestos viejos: un logro
        ([5, 1, 1], [1, 1], 12, 1),   # 3. una sola certificación
        ([5, 1, 1], [1], 12, 1),      # 4. un solo proyecto
        ([5, 1, 1], [1], 12, 0),      # 5. sin certificaciones
        ([5, 1, 1], [], 12, 0),       # 6. sin proyectos
        ([5, 1, 1], [], 9, 0),        # 7. habilidades: 12 a 9
        ([5, 1, 1], [], 9, 0),        # 8. puesto anterior reciente: 3 a 2 (acá no hay)
        ([4, 1, 1], [], 9, 0),        # 9. puesto actual: 5 a 4
        ([4, 1, 1], [], 9, 0),        # 10. puesto anterior reciente: 2 a 1 (acá no hay)
        ([3, 1, 1], [], 9, 0),        # 11. puesto actual: 4 a 3
    ]
    assert cvmod.selection_problems(p, {"focus": "current_role", "project_order": [], "project_bullets": [
        {"project_index": i, "bullet_indices": [0]} for i in range(len(p.projects))]}) == []


def test_a_recent_previous_role_loses_bullets_after_the_projects(profile):
    p = _technical_profile(profile)  # actual, anterior reciente (DevRev) y uno viejo (Tango/04)
    p = p.model_copy(update={"projects": profile.projects})
    data = cvmod.build_cv_data(p, {"why_hire": WHY, "focus": "current_role"}, "Mindtech")
    shapes = [([len(e["bullets"]) for e in d["experience"]], len(d["projects"]))
              for d in (cvmod.trim(data, n) for n in range(len(cvmod.CURRENT_ROLE_FOCUS_STEPS) + 1))]
    assert shapes[0] == ([5, 3, 1], len(data["projects"]))
    assert shapes[6] == ([5, 3, 1], 0) and shapes[7] == ([5, 3, 1], 0)  # sin proyectos, el anterior reciente sigue con 3
    assert shapes[8] == ([5, 2, 1], 0) and shapes[-1] == ([3, 1, 1], 0)


def test_with_experience_focus_a_recent_previous_role_outlasts_projects_and_certifications(profile):
    p = _technical_profile(profile).model_copy(update={"projects": profile.projects})  # actual, DevRev reciente, Tango/04
    data = cvmod.build_cv_data(p, {"why_hire": WHY, "focus": "experience"}, "Mercado Libre")
    shapes = [([len(e["bullets"]) for e in d["experience"]], len(d["projects"]), len(d["certifications"]))
              for d in (cvmod.trim(data, n) for n in range(len(cvmod.TRIM_STEPS) + 1))]
    assert shapes[0][0] == [5, 3, 1]
    gone = next(i for i, (_, projects, certs) in enumerate(shapes) if projects == 0 and certs == 0)
    assert all(bullets[1] == 3 for bullets, _, _ in shapes[:gone + 1])  # DevRev conserva sus 3 logros hasta acá
    assert shapes[-1][0] == [3, 1, 1]


def test_after_trimming_the_cv_gets_back_what_still_fits(profile, tmp_path, monkeypatch):
    p = _technical_profile(profile).model_copy(update={"projects": profile.projects})
    data = cvmod.build_cv_data(p, {"why_hire": WHY, "focus": "experience"}, "Mercado Libre")

    def size(d):  # una "página" de juguete: cada logro, proyecto y certificación ocupa una línea
        return (sum(len(e["bullets"]) for e in d["experience"]) + len(d["certifications"])
                + sum(1 + len(pr["bullets"]) for pr in d["projects"]))

    sizes = [size(cvmod.trim(data, n)) for n in range(len(cvmod.TRIM_STEPS) + 1)]
    # Un paso que libera dos líneas o más cuando a la página le faltaba una sola deja lugar libre.
    n = next(i for i in range(1, len(sizes)) if sizes[i - 1] - sizes[i] >= 2)
    limit = sizes[n] + 1
    monkeypatch.setattr(cvmod, "compile_cv", lambda _p, d: (b"%PDF", 1 if size(d) <= limit else 2))

    pdf, used, pages = cvmod.render_one_page(p, data, tmp_path / "cv.pdf")
    assert pages == 1 and pdf is not None
    assert size(used) == limit  # recuperó la línea que sobraba
    assert cvmod.unsupported_cv_facts(p, used) == []

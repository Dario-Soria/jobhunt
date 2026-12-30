"""Reglas de veracidad en los prompts: fecha de hoy, roles pasados en pasado, atribución por rol."""
from datetime import date

from jobhunt.llm import LLM
from jobhunt.prepare import judge as judgemod
from jobhunt.prepare import writer
from tests.conftest import FakeClaude, default_responder


def test_writer_prompt_has_today_and_truthfulness_rules():
    s = writer.system_prompt()
    assert date.today().isoformat() in s and "{today}" not in s
    assert "past tense" in s and "never imply the candidate still works there" in s
    assert "Attribute each fact only to the role" in s


def test_judge_prompt_flags_present_tense_for_former_roles(cfg, conn, profile):
    claude = FakeClaude(default_responder)
    judgemod.judge(LLM(cfg, conn, client=claude), profile, {"company": "X", "title": "FDE"}, "answers", "At DevRev I lead discovery.")
    system = claude.calls[-1]["system"]
    assert date.today().isoformat() in system and "currently holds a role whose end date has passed" in system


def test_profile_facts_carry_end_dates(profile):
    assert any("Mar 2025 - Nov 2026" in f for f in profile.facts())


def test_cv_prompt_asks_for_a_company_specific_opening_section():
    from jobhunt.prepare import cv as cvmod

    s = cvmod.SYSTEM
    assert "Why <company> should hire me" in s and "2-3 sentences" in s and "at most 60 words" in s
    assert "must come from the job posting" in s and "do not attribute a mission or values" in s
    assert "staffing firm" in s and "must not be reusable for a different company" in s
    assert "Never list a process, methodology, soft skill or job function" in s and "never list the hiring company itself" in s
    props = cvmod.SELECTION_SCHEMA["properties"]
    assert "why_hire" in props and "certification_order" in props and "headline" not in props and "summary" not in props


def test_judge_cv_rubric_covers_wording(cfg, conn, profile):
    from jobhunt.prepare import cv as cvmod

    claude = FakeClaude(default_responder)
    data = cvmod.build_cv_data(profile, {"why_hire": "I built voice agents at DevRev, like this role needs."}, "Vapi")
    judgemod.judge(LLM(cfg, conn, client=claude), profile, {"company": "Vapi", "title": "SE", "description": "Voice AI."},
                   "cv", cvmod.cv_text(data))
    prompt = claude.calls[-1]["messages"][0]["content"]
    for rule in ("could be sent unchanged to a different company", "that the job posting does not say",
                 "spelling or typing error", "written in the first person", "First person IS allowed in the opening section",
                 "the Skills line lists anything that is not a technology", "a company name, a process"):
        assert rule in prompt
    assert "Opening section (heading: Why Vapi should hire me)" in prompt and profile.experience[0].bullets[0].text in prompt


def test_eligibility_prompt_accepts_onsite_only_in_buenos_aires():
    from jobhunt.qualify.scoring import ELIGIBILITY_SYSTEM

    assert "on-site/hybrid anywhere other than the City of Buenos Aires or Buenos Aires Province" in ELIGIBILITY_SYSTEM
    assert "another Argentine province" in ELIGIBILITY_SYSTEM


def test_score_criteria_treat_the_four_role_families_alike():
    from jobhunt.qualify.scoring import SCORE_SYSTEM

    s = SCORE_SYSTEM.lower()
    for family in ("pre-sales", "post-sales", "building of ai/llm agents", "automation and integrations"):
        assert family in s
    assert "never lower the score because the role is internal engineering" in s
    assert "check the candidate facts" in s


def test_cv_writer_rules_cover_what_reviewers_rejected():
    from jobhunt.prepare.cv import SYSTEM

    s = SYSTEM.lower()
    for rule in ("never the third person", "do not merge two bullets into one clause", "keep the profile's own verb",
                 "do not rephrase what happened", "only where the dates shown support them",
                 "never present it as part of a job"):
        assert rule in s, rule


def test_cv_writer_sees_role_and_dates_of_each_project(profile):
    from jobhunt.prepare.cv import _indexed_profile

    profile.projects[0].role, profile.projects[0].start, profile.projects[0].end = "AI Engineer (independent)", "Feb 2026", "Present"
    line = next(l for l in _indexed_profile(profile).splitlines() if l.startswith("PROJECT 0:"))
    assert "AI Engineer (independent)" in line and "Feb 2026 - Present" in line and "not part of any employer" in line
    profile.projects[0].start = ""
    assert "no dates given" in next(l for l in _indexed_profile(profile).splitlines() if l.startswith("PROJECT 0:"))


OPENING = "Opening section (heading: Why Vapi should hire me): "


def test_cv_opening_in_third_person_is_rejected_without_asking_the_judge():
    from jobhunt.prepare.judge import hard_checks

    bad = OPENING + "Led technical discovery at DevRev. There, he built voice AI agents.\nSkills: Python, AI Agents"
    assert any("one voice" in p and "he" in p for p in hard_checks("cv", bad))
    # La primera persona es la voz de la sección inicial.
    first = OPENING + "I led discovery and built my own agents for customers and their support teams.\nSkills: Python, I/O Automation"
    assert hard_checks("cv", first) == []
    # Los logros salen textuales del perfil: no se revisan acá.
    bullets = first + "\n- Advised the customer on his rollout."
    assert hard_checks("cv", bullets) == []
    assert hard_checks("email", "Hi Ana, he said I built support agents at DevRev. Open to a call?") == []


def test_third_person_in_cv_opening_triggers_the_single_rewrite(cfg, conn, profile):
    """El chequeo de voz entra por el mismo camino que el juez: una reescritura con el motivo."""
    from jobhunt.prepare.judge import Verdict, generate_with_judge

    drafts = iter([OPENING + "Led discovery. There, he built agents.\nSkills: Python",
                   OPENING + "I led discovery and built agents.\nSkills: Python"])
    seen = []

    def gen(feedback):
        seen.append(feedback)
        return next(drafts)

    text, v, attempts = generate_with_judge(gen, lambda t: Verdict(True), "cv")
    assert attempts == 2 and v.approved and "he built" not in text
    assert "one voice" in seen[1]


def test_opening_section_never_makes_the_role_act(cfg, conn, profile):
    from jobhunt.prepare import cv as cvmod

    assert "Only people act" in cvmod.SYSTEM and "'This role picks the best model' is wrong" in cvmod.SYSTEM
    claude = FakeClaude(default_responder)
    judgemod.judge(LLM(cfg, conn, client=claude), profile, {"company": "X", "title": "AI Engineer"}, "cv", "Opening section: x")
    assert "the subject of something only a person does" in claude.calls[-1]["messages"][0]["content"]


def test_bullets_of_one_job_never_repeat_the_same_point(cfg, conn, profile):
    from jobhunt.prepare import cv as cvmod

    assert "never put two bullets that make the same point next to each other" in cvmod.SYSTEM
    # El juez no lo rechaza: los puestos de un mismo bloque suelen repetir tareas, y un rechazo deja al aviso sin CV.
    claude = FakeClaude(default_responder)
    judgemod.judge(LLM(cfg, conn, client=claude), profile, {"company": "X", "title": "Tech Lead"}, "cv", "Opening section: x")
    assert "make the same point" not in claude.calls[-1]["messages"][0]["content"]

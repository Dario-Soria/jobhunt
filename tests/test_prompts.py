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

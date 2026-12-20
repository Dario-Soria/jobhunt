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

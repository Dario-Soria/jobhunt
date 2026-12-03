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

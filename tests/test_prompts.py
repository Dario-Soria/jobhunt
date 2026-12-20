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


def test_cv_writer_rules_cover_what_reviewers_rejected():
    from jobhunt.prepare.cv import SYSTEM

    s = SYSTEM.lower()
    for rule in ("no pronouns at all", "do not merge two bullets into one clause", "keep the profile's own verb",
                 "do not rephrase what happened", "only where the dates shown support them",
                 "never present it as part of a job"):
        assert rule in s, rule


def test_cv_writer_sees_role_and_dates_of_each_project(profile):
    from jobhunt.prepare.cv import _indexed_profile

    profile.projects[0].role, profile.projects[0].start, profile.projects[0].end = "AI Engineer (independent)", "Feb 2026", "Present"
    line = next(l for l in _indexed_profile(profile).splitlines() if l.startswith("PROJECT 0:"))
    assert "AI Engineer (independent)" in line and "Feb 2026 – Present" in line and "not part of any employer" in line
    profile.projects[0].start = ""
    assert "no dates given" in next(l for l in _indexed_profile(profile).splitlines() if l.startswith("PROJECT 0:"))


def test_cv_summary_with_pronouns_is_rejected_without_asking_the_judge():
    from jobhunt.prepare.judge import hard_checks

    bad = ("Headline: AI Solutions Engineer\nSummary: Led technical discovery at DevRev. There, he built voice AI agents.\n"
           "Skills: Python, AI Agents")
    assert any("no pronouns" in p and "he" in p for p in hard_checks("cv", bad))
    first = "Headline: AI Solutions Engineer\nSummary: I led discovery and built my own agents.\nSkills: Python"
    assert any("i, my" in p for p in hard_checks("cv", first))
    good = ("Headline: AI Solutions Engineer\nSummary: Led technical discovery for customers and their support teams; "
            "built an agent integrated with its order APIs.\nSkills: Python, I/O Automation")
    assert hard_checks("cv", good) == []
    # En otros materiales la primera persona es lo normal.
    assert hard_checks("email", "Hi Ana, I built support agents at DevRev. Open to a call?") == []


def test_pronoun_in_cv_summary_triggers_the_single_rewrite(cfg, conn, profile):
    """El chequeo de pronombres entra por el mismo camino que el juez: una reescritura con el motivo."""
    from jobhunt.prepare.judge import Verdict, generate_with_judge

    drafts = iter(["Headline: SE\nSummary: Led discovery. There, he built agents.\nSkills: Python",
                   "Headline: SE\nSummary: Led discovery. Built agents.\nSkills: Python"])
    seen = []

    def gen(feedback):
        seen.append(feedback)
        return next(drafts)

    text, v, attempts = generate_with_judge(gen, lambda t: Verdict(True), "cv")
    assert attempts == 2 and v.approved and "he built" not in text
    assert "no pronouns" in seen[1]

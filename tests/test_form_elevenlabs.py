"""Regresiones encontradas en la prueba en sombra del formulario real de ElevenLabs (Ashby)."""
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

from jobhunt.deliver.ats_forms import best_option, plan_fields, scan
from jobhunt.forms import standard_key
from jobhunt.prepare import writer
from tests.conftest import FIXTURES


@pytest.fixture(scope="module")
def fields():
    with sync_playwright() as pw:
        b = pw.chromium.launch(headless=True)
        page = b.new_page()
        page.route("**/*", lambda r: r.abort())
        page.set_content((FIXTURES / "forms" / "ashby_elevenlabs.html").read_text(encoding="utf-8"))
        out = scan(page)
        b.close()
    return out


def test_radio_question_label_and_required(fields):
    radio = next(f for f in fields if f.type == "radio_group")
    assert radio.clean_label.startswith("How did you hear about ElevenLabs")
    assert radio.required and "Job board" in radio.options


def test_ashby_location_combobox_is_required(fields):
    loc = next(f for f in fields if f.type == "combobox")
    assert loc.clean_label == "Location" and loc.required


def test_plan_answers_everything_answerable(fields, profile):
    plan = plan_fields(fields, profile, Path("cv.pdf"), {}, answer_open=lambda label: "Generated answer", role_in_ar_scope=True)
    filled = {f.clean_label: v for f, v in plan.fills}
    assert filled["Link to your Github profile"] == profile.links.github
    assert filled["Link to your LinkedIn profile"] == profile.links.linkedin
    assert filled[next(k for k in filled if k.startswith("How did you hear"))] == "Job board"
    assert filled["Location"] == "Buenos Aires, Argentina | Argentina"  # ciudad, y si no hay opciones, país
    assert plan.reasons == []


def test_required_radio_without_matching_option_goes_manual(fields, profile):
    p = profile.model_copy(update={"standard_answers": {**profile.standard_answers, "how_did_you_hear": "Podcast"}})
    plan = plan_fields(fields, p, Path("cv.pdf"), {}, answer_open=lambda label: "x", role_in_ar_scope=True)
    assert any("How did you hear" in r for r in plan.reasons)


def test_best_option_alternatives():
    opts = ["I'm a user", "Job board", "Referral", "Other (please specify)"]
    assert best_option(opts, "Company careers page | Careers page | Job board") == "Job board"
    assert best_option(["Company website", "Job board"], "Company careers page | Company website | Job board") == "Company website"
    assert best_option(opts, "Podcast | Radio") is None


@pytest.mark.parametrize("label,key", [
    ("Link to your Github profile", "github"),
    ("Link to your LinkedIn profile", "linkedin"),
    ("Please provide a link to your portfolio", "portfolio"),
    ("Your email", "email"),
    ("Please email me about future job openings", None),
])
def test_label_prefixes(label, key):
    assert standard_key(label) == key


def test_writer_never_promises_travel_or_availability():
    s = writer.system_prompt()
    for word in ("availability", "travel", "relocate", "in-office", "salary", "visa"):
        assert word in s


def test_residence_and_title_questions_map_to_profile():
    from jobhunt.forms import standard_key

    assert standard_key("In which country do you reside?") == "country"
    assert standard_key("Where will you be based?") == "location"
    assert standard_key("What was your job title for most of the last 2 years?") == "current_title"
    assert standard_key("Which country are you hiring for?") is None

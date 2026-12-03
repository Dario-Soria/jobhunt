"""Grupo 11: respuestas fijas de autorización de trabajo (spec candidate-profile y outreach-delivery)."""
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

from jobhunt.deliver.ats_forms import FormField, apply_plan, plan_fields, scan
from jobhunt.forms import decide_field, named_country, work_auth_kind
from jobhunt.qualify.rules import role_in_argentina_scope
from tests.conftest import FIXTURES

# Etiquetas reales de los formularios grabados de Greenhouse (Fin), Lever (Netomi) y Ashby (Decagon).
GH_AUTH = ("Are you authorised to work in the country in which this role is located? (Fin sponsors immigration for some "
           "roles so we encourage you to still apply if you require sponsorship.)")
LEVER_AUTH = "Are you currently legally authorized to work in the country selected above?"
LEVER_STATUS = "Please select the option that best describes your current work authorization status in the country selected above."
LEVER_SPONSOR = ("Will you now or in the future require employer sponsorship or other employer-supported work authorization "
                 "to work in the country selected above?")
ASHBY_AUTH = "Are you legally authorized to work in the country where this role is located?"
ASHBY_SPONSOR = "Will you now or in the future require visa sponsorship to work in the country this role is located?"


@pytest.mark.parametrize("label,kind", [
    (GH_AUTH, "authorized_in_role_country"),  # la aclaración menciona "sponsor", pero la pregunta es autorización
    (ASHBY_AUTH, "authorized_in_role_country"),
    (ASHBY_SPONSOR, "requires_sponsorship"),
    (LEVER_SPONSOR, "requires_sponsorship"),
    (LEVER_STATUS, "status"),
])
def test_question_kind(label, kind):
    assert work_auth_kind(label) == kind


@pytest.mark.parametrize("label,named", [
    (GH_AUTH, False), (ASHBY_AUTH, False), (ASHBY_SPONSOR, False),
    (LEVER_AUTH, True), (LEVER_STATUS, True),                    # "country selected above" -> otro campo elige el país
    ("Are you authorized to work in the United States?", True),
    ("Are you legally authorized to work in the US?", True),
    ("Do you have the right to work in the UK?", True),
    ("Are you authorized to work in Latin America?", False),
    ("Can you work with us from your country?", False),         # "us" pronombre, no país
])
def test_named_country(label, named):
    assert (named_country(label) is not None) == named


@pytest.mark.parametrize("location,extra,source,expected", [
    ("Remote - LATAM", {}, "ashby", True),
    ("Argentina / Brazil / Mexico / Chile / Colombia", {}, "ashby", True),
    ("Remote, AMER", {}, "ashby", True),
    ("Remote", {}, "greenhouse", True),
    ("Anywhere in the World", {}, "weworkremotely", True),
    ("Mexico", {}, "ashby", False),
    ("Sao Paulo (Brazil)", {}, "ashby", False),
    ("Remote, North America", {}, "getro", False),
    ("Argentina, Brazil", {"location_restrictions": ["Argentina", "Brazil"]}, "himalayas", True),
    ("Brazil", {"location_restrictions": ["Brazil"]}, "himalayas", False),
])
def test_role_in_argentina_scope(location, extra, source, expected):
    assert role_in_argentina_scope(location, extra, source) == expected


# ---------------------------------------------------------------- los cuatro escenarios de la spec

def test_generic_question_in_latam_role_is_answered(profile):
    in_scope = role_in_argentina_scope("Remote - LATAM", {}, "ashby")
    assert decide_field(profile, ASHBY_AUTH, role_in_ar_scope=in_scope).answer == "Yes"
    assert decide_field(profile, ASHBY_SPONSOR, role_in_ar_scope=in_scope).answer == "No"
    assert decide_field(profile, GH_AUTH, role_in_ar_scope=in_scope).answer == "Yes"


def test_question_naming_other_country_goes_manual(profile):
    d = decide_field(profile, "Are you authorized to work in the United States?", role_in_ar_scope=True)
    assert d.kind == "sensitive" and d.answer is None
    assert decide_field(profile, LEVER_AUTH, role_in_ar_scope=True).kind == "sensitive"


def test_role_in_other_country_goes_manual(profile):
    in_scope = role_in_argentina_scope("Mexico", {}, "ashby")
    d = decide_field(profile, ASHBY_AUTH, role_in_ar_scope=in_scope)
    assert d.kind == "sensitive" and d.answer is None


def test_empty_fixed_answer_goes_manual(profile):
    blank = profile.model_copy(update={"work_authorization": profile.work_authorization.model_copy(update={"status": ""})})
    d = decide_field(blank, "What is your current work authorization status?", role_in_ar_scope=True)
    assert d.kind == "sensitive"


def test_salary_legal_and_demographics_still_never_answered(profile):
    for label in ("What are your salary expectations?", "I certify that the information is accurate", "Gender"):
        assert decide_field(profile, label, role_in_ar_scope=True).kind == "sensitive"


# ---------------------------------------------------------------- formularios grabados

@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as pw:
        b = pw.chromium.launch(headless=True)
        yield b
        b.close()


def _page(browser, name):
    page = browser.new_page()
    page.route("**/*", lambda r: r.abort())
    page.set_content((FIXTURES / "forms" / f"{name}.html").read_text(encoding="utf-8"))
    return page


def test_ashby_yes_no_questions_are_required_and_answered_in_scope(browser, profile, tmp_path):
    page = _page(browser, "ashby")
    fields = scan(page)
    yesno = {f.clean_label: f for f in fields if f.type == "yesno"}
    assert yesno[ASHBY_AUTH].required and yesno[ASHBY_AUTH].options == ["Yes", "No"]

    cv = tmp_path / "cv.pdf"
    cv.write_bytes(b"%PDF-1.4")
    in_scope = plan_fields(fields, profile, cv, {}, role_in_ar_scope=True)
    filled = {f.clean_label: v for f, v in in_scope.fills}
    assert filled[ASHBY_AUTH] == "Yes" and filled[ASHBY_SPONSOR] == "No"
    assert not any("work_authorization" in r for r in in_scope.reasons)
    # Lo que sigue sin poder responderse, sigue yendo a manual (presencialidad).
    assert any("in-office" in r for r in in_scope.reasons)
    apply_plan(page, in_scope)  # hace clic en los botones Yes/No sin errores
    page.close()

    page = _page(browser, "ashby")
    out_of_scope = plan_fields(scan(page), profile, Path("cv.pdf"), {}, role_in_ar_scope=False)
    assert any("work_authorization" in r for r in out_of_scope.reasons)
    page.close()


def test_lever_country_selected_above_stays_manual(browser, profile):
    page = _page(browser, "lever")
    plan = plan_fields(scan(page), profile, Path("cv.pdf"), {}, role_in_ar_scope=True)
    assert any("work_authorization" in r for r in plan.reasons)
    page.close()


def test_greenhouse_generic_auth_answered_in_scope(browser, profile):
    page = _page(browser, "greenhouse")
    plan = plan_fields(scan(page), profile, Path("cv.pdf"), {}, role_in_ar_scope=True)
    filled = {f.clean_label: v for f, v in plan.fills}
    assert filled.get(GH_AUTH) == "Yes"
    page.close()


def test_optional_demographics_left_blank_only_when_configured(profile):
    fields = [FormField(idx=[0], type="file", label="Resume", name="resume"),
              FormField(idx=[1], type="select", label="Gender", required=False, options=["Male", "Female", "Decline"])]
    strict = plan_fields(fields, profile, Path("cv.pdf"), {})
    relaxed = plan_fields(fields, profile, Path("cv.pdf"), {}, leave_optional_sensitive_blank=True)
    assert any("demographics" in r for r in strict.reasons)
    assert relaxed.reasons == [] and relaxed.fills == []  # en blanco, nunca respondido

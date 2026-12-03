"""Respuestas que el candidato cargó a mano: se aprenden y se reusan (nunca salario ni lo que ya da el perfil)."""
import json
from pathlib import Path

from playwright.sync_api import sync_playwright

from jobhunt.deliver import browser as br
from jobhunt.deliver.ats_forms import FormField, apply_plan, plan_fields, scan
from jobhunt.learned import (VALUES_JS, find_learned, harvest, learn_from_page, load_learned, qkey, save_learned,
                             snapshot_install_js)
from tests.test_tabs import chrome_cfg  # noqa: F401  (fixture)


def F(i, type_, label, options=None, required=True):
    return FormField(idx=[i] if type_ != "checkbox_group" else list(range(i, i + len(options))), type=type_,
                     label=label, required=required, options=options or [])


def test_qkey_and_find_ignore_noise():
    entries = [{"question": "Which AI coding tool and which model do you use for which task? (max 2 sentences)*",
                "answer": "Claude Code"}]
    assert qkey("Which AI coding tool and which model do you use for which task? (max 3 sentences)") == \
        qkey(entries[0]["question"])
    assert find_learned(entries, "Which AI coding tool and which model do you use for which task?")["answer"] == "Claude Code"
    assert find_learned(entries, "Why do you want to work at Acme?") is None


def test_harvest_skips_sensitive_profile_and_agent_values(profile):
    fields = [F(0, "text", "First Name*"), F(1, "combobox", "What is your salary indication (gross annual, in USD)?*"),
              F(2, "text", "What's your availability?*"), F(3, "textarea", "Tell us about a project"),
              F(4, "combobox", "Country*"), F(5, "combobox", "What was your job title for most of the last 2 years?*"),
              F(6, "textarea", "Why us?")]
    values = {"0": "Dario", "1": "75 000 - 80 000", "2": "Full time", "3": "Built Postty", "4": "+54",
              "5": "Forward Deployed, Solutions or Implementation Engineer", "6": "texto del agente"}
    got = {h["question"]: h["answer"] for h in harvest(fields, values, profile, prefilled={"Why us?": "texto del agente"})}
    assert got == {"What's your availability?": "Full time", "Tell us about a project": "Built Postty",
                   "What was your job title for most of the last 2 years?":
                       "Forward Deployed, Solutions or Implementation Engineer"}


def test_save_upserts_by_question(tmp_path):
    p = tmp_path / "learned_answers.yaml"
    assert len(save_learned(p, [{"question": "Availability?*", "answer": "Full time"}], {"id": 1, "company": "A"})) == 1
    assert save_learned(p, [{"question": "Availability?", "answer": "Full time"}]) == []
    save_learned(p, [{"question": "Availability", "answer": "Part time"}])
    rows = load_learned(p)
    assert len(rows) == 1 and rows[0]["answer"] == "Part time"


def test_plan_reuses_learned_answers(profile, tmp_path):
    profile.learned_answers = [
        {"question": "What's your availability?", "answer": "Full time"},
        {"question": "Which of these have you integrated with in production? Select all that apply.",
         "answer": "Slack or Teams apps | Payment providers"},
        {"question": "What was your job title for most of the last 2 years?", "answer": "Forward Deployed Engineer"},
    ]
    cv = tmp_path / "cv.pdf"
    fields = [F(0, "text", "What's your availability? *"),
              F(1, "checkbox_group", "Which of these have you integrated with in production? Select all that apply.",
                ["Google Workspace admin", "Slack or Teams apps", "Payment providers"]),
              F(4, "select", "What was your job title for most of the last 2 years?",
                ["Account Executive", "Forward Deployed Engineer"])]
    plan = plan_fields(fields, profile, cv, {})
    fills = {f.clean_label: v for f, v in plan.fills}
    assert fills["What's your availability?"] == "Full time"
    assert fills["Which of these have you integrated with in production? Select all that apply."] == \
        "Slack or Teams apps | Payment providers"
    assert fills["What was your job title for most of the last 2 years?"] == "Forward Deployed Engineer"
    assert any("Candidate's own form answer" in f for f in profile.facts())


FORM = """<!doctype html><html><body><form onsubmit="event.preventDefault()">
<label for="av">What's your availability? *</label><input id="av" required>
<label for="st">Tell us about a project</label><textarea id="st"></textarea>
<fieldset><legend>Which tools?</legend>
<label><input type="checkbox" name="t" value="a"> Slack</label><label><input type="checkbox" name="t" value="b"> HubSpot</label>
</fieldset>
<button type="submit">Submit application</button></form></body></html>"""


def test_values_scan_and_submit_snapshot(chrome_cfg, profile, tmp_path):  # noqa: F811
    assert br.ensure_chrome(chrome_cfg)
    html = tmp_path / "f.html"
    html.write_text(FORM, encoding="utf-8")
    store = tmp_path / "learned_answers.yaml"
    with sync_playwright() as pw:
        b = pw.chromium.connect_over_cdp(br.cdp_url(chrome_cfg))
        page = b.contexts[0].new_page()
        page.goto(html.as_uri())
        page.evaluate(snapshot_install_js())
        fields = scan(page)
        plan_fields(fields, profile, tmp_path / "cv.pdf", {})  # no rompe con casillas sin respuesta aprendida
        page.fill("#av", "Full time")
        page.fill("#st", "Built Postty")
        page.check("input[value=b]")
        values = page.evaluate(VALUES_JS, [{"idx": f.idx, "type": f.type, "options": f.options} for f in fields])
        assert "Full time" in values.values() and "HubSpot" in values.values()
        page.click("button[type=submit]")
        snap = json.loads(page.evaluate("() => sessionStorage.getItem('jh_snapshot')"))
        assert "Built Postty" in snap["values"].values()
        got = learn_from_page(page, profile, store, {"id": 7, "company": "Acme"}, use_snapshot=True)
        assert {g["question"] for g in got} == {"What's your availability?", "Tell us about a project", "Which tools?"}
        assert load_learned(store)[0]["learned_from"] == "Acme #7"
        page.close()

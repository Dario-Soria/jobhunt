"""Grupo 2: perfil del candidato (spec candidate-profile)."""
import pytest
import yaml

from jobhunt.connections import import_connections, parse_connections_csv
from jobhunt.forms import decide_field, sensitive_category, standard_key
from jobhunt.profile import ProfileError, load_profile
from jobhunt.run import run
from tests.conftest import FIXTURES

CSV = """Notes:
"When exporting your connection data, you may notice that some of the email addresses are missing."

First Name,Last Name,URL,Email Address,Company,Position,Connected On
Ana,Pérez,https://www.linkedin.com/in/anaperez,,DevRev,Forward Deployed Engineer,12 Mar 2025
Luis,Gómez,https://www.linkedin.com/in/luisgomez,luis@x.com,Fortra,Consultant,01 Jan 2019
"""


def test_valid_profile_loads(profile):
    assert profile.name == "Jane Doe"
    assert any("customer-support agent" in f for f in profile.facts())


def test_missing_required_fields_fail(tmp_path):
    p = tmp_path / "p.yaml"
    p.write_text(yaml.safe_dump({"name": "X", "experience": []}), encoding="utf-8")
    with pytest.raises(ProfileError) as e:
        load_profile(p)
    assert "email" in str(e.value) and "experience" in str(e.value)


def test_missing_profile_fails(tmp_path):
    with pytest.raises(ProfileError):
        load_profile(tmp_path / "nope.yaml")


def test_run_aborts_before_collecting_when_profile_invalid(cfg, conn):
    (cfg.data_dir / "profile.yaml").write_text("name: X\n", encoding="utf-8")
    out = run(cfg, stages={"collect", "digest"}, send_digest=False)
    assert "aborted" in out
    # La corrida queda registrada como fallida (para el resumen nocturno), pero no recolectó nada.
    runs = conn.execute("SELECT stats FROM runs").fetchall()
    assert len(runs) == 1 and '"failed": true' in runs[0]["stats"] and "perfil" in runs[0]["stats"]
    assert conn.execute("SELECT COUNT(*) FROM source_runs").fetchone()[0] == 0
    digests = list((cfg.data_dir / "digests").glob("*.html"))
    assert digests and "Corrida abortada" in digests[0].read_text(encoding="utf-8")


def test_standard_answers(profile):
    assert decide_field(profile, "What time zone are you in?").answer == "UTC-3"
    assert decide_field(profile, "First Name").answer == "Jane"
    assert decide_field(profile, "Country").answer == "Argentina"
    assert decide_field(profile, "How did you hear about this job?").answer.startswith("Company careers page")


@pytest.mark.parametrize("label,cat", [
    # Preguntas reales de formularios de Greenhouse, Lever y Ashby.
    ("Are you authorised to work in the country in which this role is located?", "work_authorization"),
    ("Will you now or in the future require visa sponsorship to work in the country this role is located?", "work_authorization"),
    ("Please select the option that best describes your current work authorization status", "work_authorization"),
    ("What are your salary expectations?", "salary"),
    ("Desired compensation (USD)", "salary"),
    ("I certify that the information provided is true and complete", "legal"),
    ("Gender", "demographics"),
    ("Are you Hispanic/Latino?", "demographics"),
    ("Veteran Status", "demographics"),
    ("Disability Status", "demographics"),
])
def test_sensitive_questions_are_never_answered(profile, label, cat):
    assert sensitive_category(label) == cat
    d = decide_field(profile, label)
    assert d.kind == "sensitive" and d.answer is None


def test_previously_worked_uses_profile_history(profile):
    assert decide_field(profile, "Have you previously worked for Fin (formerly Intercom) or Salesforce?").answer == "No"
    assert decide_field(profile, "Have you ever worked at HelpSystems?").answer == "Yes"


@pytest.mark.parametrize("label,key", [
    # Formulario de BambooHR (Parser).
    ("Address", "address"), ("City", "city"), ("Province", "province"), ("Postal Code", "postal_code"),
    ("State/Province", "province"), ("ZIP", "postal_code"), ("Email Address", "email"),
])
def test_address_fields_are_standard(label, key):
    assert standard_key(label) == key


def test_consent_like_labels_are_not_standard(profile):
    assert standard_key("Please email me about future job openings") is None
    assert standard_key("We work under a hybrid in-office model. Are you willing to work from our office location?") is None


def test_parse_connections_export():
    rows = parse_connections_csv(CSV)
    assert [r["first_name"] for r in rows] == ["Ana", "Luis"]
    assert rows[0]["company_norm"] == "devrev" and rows[1]["connected_on"] == "01 Jan 2019"


def test_import_connections(conn, tmp_path):
    p = tmp_path / "Connections.csv"
    p.write_text(CSV, encoding="utf-8")
    assert import_connections(conn, p) == 2
    assert import_connections(conn, tmp_path / "missing.csv") == 0  # sin export: funciona igual


def test_github_link_shown_by_default_and_can_be_hidden(profile, tmp_path):
    assert profile.links.show_github is True
    data = yaml.safe_load((FIXTURES / "profile.yaml").read_text(encoding="utf-8"))
    del data["links"]["show_github"]
    p = tmp_path / "p.yaml"
    p.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    assert load_profile(p).links.show_github is True  # valor por defecto
    data["links"]["show_github"] = False
    p.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    loaded = load_profile(p)
    assert loaded.links.show_github is False and loaded.links.github  # se oculta en el CV, el dato sigue en el perfil


@pytest.mark.parametrize("text", [
    "The client asked for a chatbot; I advised a voice agent instead.",
    "I built a WhatsApp agent.",
    "Shipped the agent after I'd tested it.",
])
def test_first_person_bullets_are_rejected_with_the_bullet_quoted(tmp_path, text):
    data = yaml.safe_load((FIXTURES / "profile.yaml").read_text(encoding="utf-8"))
    data["experience"][0]["bullets"][0]["text"] = text
    p = tmp_path / "p.yaml"
    p.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    with pytest.raises(ProfileError) as e:
        load_profile(p)
    assert "primera persona" in str(e.value) and text[:30] in str(e.value)


def test_bullets_without_first_person_load(tmp_path):
    data = yaml.safe_load((FIXTURES / "profile.yaml").read_text(encoding="utf-8"))
    data["experience"][0]["bullets"][0]["text"] = "Tuned disk I/O in Phase II of the AI rollout; IBM i and CI/CD included."
    data["projects"][0]["bullets"][0]["text"] = "Built solo in 10 days."
    p = tmp_path / "p.yaml"
    p.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    assert load_profile(p).experience[0].bullets[0].text.startswith("Tuned disk I/O")


def _fixture_data():
    return yaml.safe_load((FIXTURES / "profile.yaml").read_text(encoding="utf-8"))


def _load(tmp_path, data):
    p = tmp_path / "p.yaml"
    p.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    return load_profile(p)


@pytest.mark.parametrize("field,value", [("skills", "DevRev"), ("stack", "devrev"), ("stack", "Fortra"),
                                         ("skills", "Fortra (formerly HelpSystems)"), ("stack", "CertiProf")])
def test_a_company_cannot_be_listed_as_a_skill(tmp_path, field, value):
    data = _fixture_data()
    data[field].append(value)
    with pytest.raises(ProfileError) as e:
        _load(tmp_path, data)
    assert value in str(e.value) and "no una habilidad" in str(e.value)


def test_a_practice_cannot_also_be_a_skill(tmp_path):
    data = _fixture_data()
    data["skills"].append("Pre-Sales Engineering")
    with pytest.raises(ProfileError) as e:
        _load(tmp_path, data)
    assert "Pre-Sales Engineering" in str(e.value) and "un solo lugar" in str(e.value)


def test_technical_skills_exclude_practices(profile):
    assert profile.technical_skills == ["AI Agents", "Voice AI", "Python", "AWS", "Anthropic Claude"]


def test_certification_issuer_is_a_separate_field(tmp_path, profile):
    assert profile.certifications[0].label == "Scrum Foundation (CertiProf)"
    data = _fixture_data()
    data["certifications"] = ["Scrum Foundation", {"name": "Workflows and Automation", "issuer": "DevRev"}]
    loaded = _load(tmp_path, data)
    assert [c.label for c in loaded.certifications] == ["Scrum Foundation", "Workflows and Automation (DevRev)"]
    assert any(f == "Certification: Workflows and Automation (DevRev)" for f in loaded.facts())
    data["certifications"] = ["DevRev — Workflows and Automation"]
    with pytest.raises(ProfileError) as e:
        _load(tmp_path, data)
    assert "issuer" in str(e.value)


def test_skill_groups_are_allowed_skills_and_facts(tmp_path):
    data = _fixture_data()
    data["skill_groups"] = {"Video generation": ["Seedance", "Kling"], "Backend": ["Python", "Celery"]}
    p = _load(tmp_path, data)
    assert p.technical_skills[:5] == ["AI Agents", "Voice AI", "Python", "AWS", "Anthropic Claude"]
    assert sorted(p.technical_skills[5:]) == ["Celery", "Kling", "Seedance"]  # sin repetir Python
    assert "Skills (Video generation): Seedance, Kling" in p.facts()


@pytest.mark.parametrize("value", ["DevRev", "CertiProf", "Pre-Sales Engineering"])
def test_a_skill_group_follows_the_same_rules_as_skills(tmp_path, value):
    data = _fixture_data()
    data["skill_groups"] = {"Platforms": ["AWS", value]}
    with pytest.raises(ProfileError) as e:
        _load(tmp_path, data)
    assert value in str(e.value)

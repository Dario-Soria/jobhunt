"""Clave de Claude desde el keyring (`jobhunt set-key`)."""
import jobhunt.llm as llmmod
from jobhunt.llm import LLM


def test_keyring_key_counts_as_credentials(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    monkeypatch.setattr(llmmod, "keyring_key", lambda: "sk-ant-api03-test")
    assert llmmod.credentials_present()


def test_client_uses_keyring_key_when_env_missing(cfg, conn, monkeypatch):
    import anthropic

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    monkeypatch.setattr(llmmod, "keyring_key", lambda: "sk-ant-api03-test")
    seen = {}
    monkeypatch.setattr(anthropic, "Anthropic", lambda **kw: seen.update(kw) or object())
    assert LLM(cfg, conn).available()
    assert seen == {"api_key": "sk-ant-api03-test"}


def test_env_key_takes_precedence_over_keyring(cfg, conn, monkeypatch):
    import anthropic

    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-api03-env")
    monkeypatch.setattr(llmmod, "keyring_key", lambda: "sk-ant-api03-keyring")
    seen = {}
    monkeypatch.setattr(anthropic, "Anthropic", lambda **kw: seen.update(kw) or object())
    LLM(cfg, conn).client
    assert seen == {}  # el SDK toma la variable de entorno por su cuenta


def test_set_key_rejects_non_anthropic_values(cfg, monkeypatch):
    from jobhunt import cli

    stored = {}
    monkeypatch.setattr("getpass.getpass", lambda prompt="": "not-a-key")
    monkeypatch.setattr("keyring.set_password", lambda *a: stored.update(k=a))
    assert cli.cmd_set_key(cfg, type("A", (), {"remove": False})()) == 1 and not stored

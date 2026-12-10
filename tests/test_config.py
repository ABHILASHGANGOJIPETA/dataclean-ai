import pytest

from data_cleaning_agent.config import ConfigurationError, ENV_FIELDS, load_settings


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    for name in ENV_FIELDS.values():
        monkeypatch.delenv(name, raising=False)


def test_missing_config_uses_defaults(tmp_path):
    settings = load_settings(tmp_path / ".env")
    assert settings.gemini_key is None
    assert settings.groq_key is None
    assert settings.astra_token is None
    assert settings.astra_keyspace == "default_keyspace"


def test_process_values_override_file_and_are_redacted(tmp_path, monkeypatch):
    path = tmp_path / ".env"
    path.write_text("GEMINI_API_KEY=synthetic-file-value\nASTRA_DB_KEYSPACE=\n", encoding="utf-8-sig")
    assert load_settings(path).gemini_key.get_secret_value() == "synthetic-file-value"
    monkeypatch.setenv("GEMINI_API_KEY", "synthetic-process-value")
    settings = load_settings(path)
    assert settings.gemini_key.get_secret_value() == "synthetic-process-value"
    assert "synthetic-process-value" not in repr(settings)
    assert settings.astra_keyspace == "default_keyspace"


def test_invalid_endpoint_error_does_not_echo_value(tmp_path, monkeypatch):
    monkeypatch.setenv("ASTRA_DB_API_ENDPOINT", "http://synthetic-sensitive-value.invalid")
    with pytest.raises(ConfigurationError, match="ASTRA_DB_API_ENDPOINT") as exc:
        load_settings(tmp_path / ".env")
    assert "synthetic-sensitive-value" not in str(exc.value)

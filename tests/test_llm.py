from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
from google.genai import errors
from groq import RateLimitError
from pydantic import SecretStr

from data_cleaning_agent.connectivity import check_llm
from data_cleaning_agent.planning import gemini, groq_provider, llm


def provider(name, **kwargs):
    return SimpleNamespace(name=name, model="synthetic-model", generate=Mock(**kwargs))


@pytest.mark.parametrize("reason", [llm.FailureReason.RATE_LIMIT, llm.FailureReason.TIMEOUT])
def test_immediate_fallback(reason):
    primary = provider("gemini", side_effect=llm.ProviderError(reason))
    backup = provider("groq", return_value="OK")
    result = llm.generate_with_fallback(primary, backup, "Synthetic")
    assert (result.status, result.provider, result.text) == ("ok", "groq", "OK")
    assert result.failures == (llm.AttemptFailure("gemini", reason),)
    primary.generate.assert_called_once()


def test_primary_success_skips_backup():
    primary = provider("gemini", return_value="OK")
    backup = provider("groq")
    result = llm.generate_with_fallback(primary, backup, "Synthetic")
    assert (result.status, result.provider, result.failures) == ("ok", "gemini", ())
    backup.generate.assert_not_called()


def test_service_retry_then_unavailable(monkeypatch):
    delay = Mock()
    monkeypatch.setattr(llm, "sleep", delay)
    primary = provider("gemini", side_effect=llm.ProviderError(llm.FailureReason.SERVICE))
    backup = provider("groq", side_effect=llm.ProviderError(llm.FailureReason.AUTH))
    result = llm.generate_with_fallback(primary, backup, "Synthetic")
    assert result.status == "unavailable"
    assert result.text is None
    assert [failure.reason for failure in result.failures] == [
        llm.FailureReason.SERVICE, llm.FailureReason.SERVICE, llm.FailureReason.AUTH,
    ]
    assert primary.generate.call_count == 2
    backup.generate.assert_called_once()
    delay.assert_called_once()


def test_no_credentials_returns_unavailable():
    result = llm.generate_with_fallback(None, None, "Synthetic")
    assert result.status == "unavailable"
    assert len(result.failures) == 2


def test_gemini_catalog_and_generation(monkeypatch):
    client = Mock()
    monkeypatch.setattr(gemini.genai, "Client", Mock(return_value=client))
    client.models.list.return_value = [
        SimpleNamespace(name="models/gemini-3.1-flash-lite", supported_actions=["generateContent"]),
        SimpleNamespace(name="models/embedding", supported_actions=["embedContent"]),
    ]
    client.models.generate_content.return_value = SimpleNamespace(text="OK")
    adapter = gemini.GeminiProvider(SecretStr("fake"), 2)
    assert check_llm(adapter) == "ok"
    assert client.models.generate_content.call_args.kwargs["model"] == adapter.model
    client.models.generate_content.side_effect = errors.ServerError(503, {"error": {"message": "sensitive"}})
    with pytest.raises(llm.ProviderError, match="^service_failure$"):
        adapter.generate("Synthetic")


def test_groq_catalog_and_rate_limit(monkeypatch):
    client = Mock()
    monkeypatch.setattr(groq_provider, "Groq", Mock(return_value=client))
    client.models.list.return_value.data = [SimpleNamespace(id="openai/gpt-oss-20b")]
    client.chat.completions.create.return_value.choices = [
        SimpleNamespace(message=SimpleNamespace(content="OK")),
    ]
    adapter = groq_provider.GroqProvider(SecretStr("fake"), 2)
    assert check_llm(adapter) == "ok"
    response = httpx.Response(429, request=httpx.Request("POST", "https://example.invalid"))
    client.chat.completions.create.side_effect = RateLimitError("sensitive", response=response, body=None)
    with pytest.raises(llm.ProviderError, match="^rate_limit$"):
        adapter.generate("Synthetic")


def test_probe_does_not_generate_if_approved_model_is_missing():
    adapter = provider("gemini")
    adapter.discover = Mock(return_value={"unapproved-model"})
    assert check_llm(adapter) == "approved_model_unavailable"
    adapter.generate.assert_not_called()

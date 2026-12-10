"""Adapter for Groq chat completions."""
from collections.abc import Callable
from typing import TypeVar

from groq import APIConnectionError, APIResponseValidationError, APIStatusError, APITimeoutError, Groq
from pydantic import SecretStr

from .llm import FailureReason, ProviderError, StructuredReply, status_error

T = TypeVar("T")


def _request(call: Callable[[], T]) -> T:
    try:
        return call()
    except APITimeoutError:
        raise ProviderError(FailureReason.TIMEOUT) from None
    except APIConnectionError:
        raise ProviderError(FailureReason.SERVICE) from None
    except APIStatusError as exc:
        raise status_error(exc.status_code) from None
    except APIResponseValidationError:
        raise ProviderError(FailureReason.SERVICE) from None


class GroqProvider:
    name = "groq"
    model = "openai/gpt-oss-20b"

    def __init__(self, key: SecretStr, timeout_seconds: float):
        self.client = Groq(api_key=key.get_secret_value(), timeout=timeout_seconds, max_retries=0)

    def discover(self) -> frozenset[str]:
        return _request(lambda: frozenset(
            model.id for model in self.client.models.list().data if getattr(model, "active", True)
        ))

    def generate(self, prompt: str, *, max_tokens: int = 128) -> str:
        response = _request(lambda: self.client.chat.completions.create(
            model=self.model,
            messages=[{"role": "user", "content": prompt}],
            max_completion_tokens=max_tokens,
            reasoning_effort="low",
        ))
        content = response.choices[0].message.content if response.choices else None
        if not content or not content.strip():
            raise ProviderError(FailureReason.EMPTY)
        return content.strip()

    def verify_model(self) -> bool:
        return self.model in self.discover()

    def generate_structured(self, prompt: str, schema: dict, *, max_tokens: int) -> StructuredReply:
        response = _request(lambda: self.client.chat.completions.create(
            model=self.model, messages=[{"role": "user", "content": prompt}],
            max_completion_tokens=max_tokens, reasoning_effort="low",
            response_format={"type": "json_schema", "json_schema": {
                "name": "cleaning_choices", "strict": True, "schema": schema,
            }},
        ))
        message = response.choices[0].message.content if response.choices else None
        usage = response.usage
        details = getattr(usage, "completion_tokens_details", None)
        return StructuredReply(message or "", getattr(usage, "prompt_tokens", None),
                               getattr(usage, "completion_tokens", None),
                               getattr(details, "reasoning_tokens", None), getattr(usage, "total_tokens", None))

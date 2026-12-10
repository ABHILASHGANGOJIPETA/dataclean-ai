"""Shared provider interface and ordered fallback."""
from dataclasses import dataclass
from enum import StrEnum
from time import sleep
from typing import Literal, Protocol


class FailureReason(StrEnum):
    NOT_CONFIGURED = "not_configured"
    RATE_LIMIT = "rate_limit"
    TIMEOUT = "timeout"
    SERVICE = "service_failure"
    AUTH = "authentication_or_permission"
    MODEL = "approved_model_unavailable"
    EMPTY = "empty_response"
    REQUEST = "request_rejected"


class ProviderError(Exception):
    def __init__(self, reason: FailureReason, http_status: int | None = None):
        self.reason = reason
        self.http_status = http_status
        super().__init__(reason.value)


def status_error(status: int | None) -> ProviderError:
    if status in (401, 403):
        return ProviderError(FailureReason.AUTH, status)
    if status == 404:
        return ProviderError(FailureReason.MODEL, status)
    if status == 429:
        return ProviderError(FailureReason.RATE_LIMIT, status)
    if status in (408, 504):
        return ProviderError(FailureReason.TIMEOUT, status)
    if status is not None and status >= 500:
        return ProviderError(FailureReason.SERVICE, status)
    return ProviderError(FailureReason.REQUEST, status)


class LLMProvider(Protocol):
    name: str
    model: str

    def discover(self) -> frozenset[str]: ...
    def generate(self, prompt: str, *, max_tokens: int = 128) -> str: ...


@dataclass(frozen=True)
class StructuredReply:
    text: str
    input_tokens: int | None = None
    output_tokens: int | None = None
    reasoning_tokens: int | None = None
    total_tokens: int | None = None


@dataclass(frozen=True)
class AttemptFailure:
    provider: str
    reason: FailureReason


@dataclass(frozen=True)
class GenerationResult:
    status: Literal["ok", "unavailable"]
    text: str | None = None
    provider: str | None = None
    model: str | None = None
    failures: tuple[AttemptFailure, ...] = ()


def generate_with_fallback(
    primary: LLMProvider | None,
    backup: LLMProvider | None,
    prompt: str,
    *,
    max_tokens: int = 128,
) -> GenerationResult:
    """Retry one service failure per provider; switch immediately on quota or timeout."""
    failures: list[AttemptFailure] = []
    for name, provider in (("gemini", primary), ("groq", backup)):
        if provider is None:
            failures.append(AttemptFailure(name, FailureReason.NOT_CONFIGURED))
            continue
        for attempt in range(2):
            try:
                response = provider.generate(prompt, max_tokens=max_tokens)
            except ProviderError as exc:
                failures.append(AttemptFailure(provider.name, exc.reason))
                if attempt == 0 and exc.reason == FailureReason.SERVICE:
                    sleep(0.25)
                    continue
                break
            return GenerationResult("ok", response, provider.name, provider.model, tuple(failures))
    return GenerationResult("unavailable", failures=tuple(failures))

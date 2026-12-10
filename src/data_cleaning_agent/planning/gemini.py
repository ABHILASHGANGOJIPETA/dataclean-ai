"""Adapter for Gemini Developer API text generation."""
from collections.abc import Callable
from typing import TypeVar

import httpx
import httpx2
from google import genai
from google.genai import errors, types
from pydantic import SecretStr

from .llm import FailureReason, ProviderError, StructuredReply, status_error

T = TypeVar("T")


def _portable_schema(schema: dict) -> dict:
    """Inline local definitions and keep the portable shape constraints."""
    definitions = schema.get("$defs", {})
    supported = {"type", "properties", "required", "enum", "items", "additionalProperties"}

    def project(node):
        if "$ref" in node:
            return project(definitions[node["$ref"].rsplit("/", 1)[-1]])
        return {
            key: ({name: project(field) for name, field in value.items()} if key == "properties"
                  else project(value) if key == "items" else value)
            for key, value in node.items() if key in supported
        }
    return project(schema)


def _request(call: Callable[[], T]) -> T:
    try:
        return call()
    except (httpx.TimeoutException, httpx2.TimeoutException, TimeoutError):
        raise ProviderError(FailureReason.TIMEOUT) from None
    except (httpx.TransportError, httpx2.TransportError):
        raise ProviderError(FailureReason.SERVICE) from None
    except errors.APIError as exc:
        raise status_error(exc.code) from None


class GeminiProvider:
    name = "gemini"
    model = "gemini-3.1-flash-lite"

    def __init__(self, key: SecretStr, timeout_seconds: float):
        self.client = genai.Client(
            api_key=key.get_secret_value(),
            vertexai=False,
            http_options=types.HttpOptions(
                timeout=int(timeout_seconds * 1000),
                retry_options=types.HttpRetryOptions(attempts=1),
            ),
        )

    def discover(self) -> frozenset[str]:
        return _request(lambda: frozenset(
            model.name.removeprefix("models/")
            for model in self.client.models.list()
            if model.name and "generateContent" in (model.supported_actions or ())
        ))

    def generate(self, prompt: str, *, max_tokens: int = 128) -> str:
        response = _request(lambda: self.client.models.generate_content(
            model=self.model,
            contents=prompt,
            config=types.GenerateContentConfig(
                max_output_tokens=max_tokens,
                thinking_config=types.ThinkingConfig(thinking_level="MINIMAL"),
            ),
        ))
        if not response.text or not response.text.strip():
            raise ProviderError(FailureReason.EMPTY)
        return response.text.strip()

    def verify_model(self) -> bool:
        model = _request(lambda: self.client.models.get(model=self.model))
        return "generateContent" in (model.supported_actions or ())

    def generate_structured(self, prompt: str, schema: dict, *, max_tokens: int) -> StructuredReply:
        response = _request(lambda: self.client.models.generate_content(
            model=self.model,
            contents=prompt,
            config=types.GenerateContentConfig(
                max_output_tokens=max_tokens,
                response_mime_type="application/json",
                response_json_schema=_portable_schema(schema),
                thinking_config=types.ThinkingConfig(thinking_level="MINIMAL"),
            ),
        ))
        usage = response.usage_metadata
        return StructuredReply(response.text or "", getattr(usage, "prompt_token_count", None),
                               getattr(usage, "candidates_token_count", None),
                               getattr(usage, "thoughts_token_count", None), getattr(usage, "total_token_count", None))

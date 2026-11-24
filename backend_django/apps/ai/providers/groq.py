import json

import httpx
from django.conf import settings

from apps.ai.providers.base import AIProvider, AIProviderError
from apps.ai.providers.http import make_client, network_error, raise_provider_http_error


class GroqProvider(AIProvider):
    name = "groq"

    def __init__(self, client_factory=None):
        self.base_url = settings.GROQ_BASE_URL
        self.model = settings.GROQ_MODEL
        self.api_key = settings.GROQ_API_KEY
        self.timeout = settings.GROQ_TIMEOUT
        self.client_factory = client_factory

    def chat(self, messages: list[dict]) -> dict:
        if not self.api_key:
            raise AIProviderError(
                "external_provider_not_configured",
                "The external AI provider is not configured.",
                503,
            )
        try:
            with make_client(self.client_factory, self.timeout) as client:
                response = client.post(
                    f"{self.base_url}/chat/completions",
                    headers={"Authorization": f"Bearer {self.api_key}"},
                    json={"model": self.model, "messages": messages, "stream": False},
                )
        except httpx.HTTPError as exc:
            raise network_error(exc) from exc
        raise_provider_http_error(response, self.name)
        try:
            payload = response.json()
            content = payload["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise AIProviderError(
                "invalid_provider_response", "The external AI provider returned an invalid response.", 502
            ) from exc
        return {
            "response": content,
            "provider": self.name,
            "model": payload.get("model", self.model),
            "usage": _usage(payload.get("usage")),
        }

    def stream(self, messages: list[dict]):
        if not self.api_key:
            raise AIProviderError(
                "external_provider_not_configured",
                "The external AI provider is not configured.",
                503,
            )
        try:
            with make_client(self.client_factory, self.timeout) as client:
                with client.stream(
                    "POST",
                    f"{self.base_url}/chat/completions",
                    headers={"Authorization": f"Bearer {self.api_key}"},
                    json={
                        "model": self.model,
                        "messages": messages,
                        "stream": True,
                        "stream_options": {"include_usage": True},
                    },
                ) as response:
                    raise_provider_http_error(response, self.name)
                    for line in response.iter_lines():
                        if not line or not line.startswith("data:"):
                            continue
                        payload_text = line[5:].strip()
                        if payload_text == "[DONE]":
                            break
                        try:
                            payload = json.loads(payload_text)
                        except (json.JSONDecodeError, TypeError) as exc:
                            raise AIProviderError(
                                "invalid_provider_response",
                                "The external AI provider returned invalid stream data.",
                                502,
                            ) from exc
                        choices = payload.get("choices", [])
                        if choices:
                            content = choices[0].get("delta", {}).get("content")
                            if content:
                                yield {"type": "delta", "content": content}
                        if payload.get("usage"):
                            yield {
                                "type": "usage",
                                "provider": self.name,
                                "model": payload.get("model", self.model),
                                "usage": _usage(payload["usage"]),
                            }
        except httpx.HTTPError as exc:
            raise network_error(exc) from exc


def _usage(usage: dict | None) -> dict | None:
    if not usage:
        return None
    return {
        "prompt_tokens": usage.get("prompt_tokens"),
        "completion_tokens": usage.get("completion_tokens"),
        "total_tokens": usage.get("total_tokens"),
    }

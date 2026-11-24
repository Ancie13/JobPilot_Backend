import json

import httpx
from django.conf import settings

from apps.ai.providers.base import AIProvider, AIProviderError
from apps.ai.providers.http import make_client, network_error, raise_provider_http_error


class OllamaProvider(AIProvider):
    name = "ollama"

    def __init__(self, client_factory=None):
        self.base_url = settings.OLLAMA_BASE_URL
        self.model = settings.OLLAMA_MODEL
        self.timeout = settings.OLLAMA_TIMEOUT
        self.client_factory = client_factory

    def chat(self, messages: list[dict]) -> dict:
        try:
            with make_client(self.client_factory, self.timeout) as client:
                response = client.post(
                    f"{self.base_url}/api/chat",
                    json={"model": self.model, "messages": messages, "stream": False},
                )
        except httpx.HTTPError as exc:
            raise network_error(exc) from exc
        raise_provider_http_error(response, self.name)
        try:
            payload = response.json()
            content = payload["message"]["content"]
        except (ValueError, KeyError, TypeError) as exc:
            raise AIProviderError(
                "invalid_provider_response", "Ollama returned an invalid response.", 502
            ) from exc
        return {
            "response": content,
            "provider": self.name,
            "model": payload.get("model", self.model),
            "usage": _usage(payload),
        }

    def stream(self, messages: list[dict]):
        try:
            with make_client(self.client_factory, self.timeout) as client:
                with client.stream(
                    "POST",
                    f"{self.base_url}/api/chat",
                    json={"model": self.model, "messages": messages, "stream": True},
                ) as response:
                    raise_provider_http_error(response, self.name)
                    for line in response.iter_lines():
                        if not line:
                            continue
                        try:
                            item = json.loads(line)
                        except (json.JSONDecodeError, TypeError) as exc:
                            raise AIProviderError(
                                "invalid_provider_response", "Ollama returned invalid stream data.", 502
                            ) from exc
                        content = item.get("message", {}).get("content")
                        if content:
                            yield {"type": "delta", "content": content}
                        if item.get("done"):
                            yield {
                                "type": "usage",
                                "provider": self.name,
                                "model": item.get("model", self.model),
                                "usage": _usage(item),
                            }
        except httpx.HTTPError as exc:
            raise network_error(exc) from exc


def _usage(payload: dict) -> dict | None:
    prompt = payload.get("prompt_eval_count")
    completion = payload.get("eval_count")
    if prompt is None and completion is None:
        return None
    return {
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "total_tokens": (prompt or 0) + (completion or 0),
    }

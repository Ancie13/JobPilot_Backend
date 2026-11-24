import httpx

from apps.ai.providers.base import AIProviderError


def make_client(client_factory, timeout):
    return (client_factory or httpx.Client)(timeout=timeout)


def raise_provider_http_error(response: httpx.Response, provider: str) -> None:
    if response.is_success:
        return
    retry_after = response.headers.get("retry-after")
    code = f"{provider}_error"
    message = f"{provider.capitalize()} request failed."
    status_code = 502
    if response.status_code == 429 or _is_quota_error(response):
        code = "rate_limited" if provider == "groq" else "provider_busy"
        message = "The AI provider is rate limiting requests. Please retry later."
        status_code = 429 if provider == "groq" else 503
    elif provider == "ollama" and _is_model_not_found(response):
        code = "ollama_model_not_found"
        message = "The configured local Ollama model is not installed."
    elif response.status_code >= 500:
        code = "provider_unavailable"
        message = "The AI provider is temporarily unavailable."
        status_code = 503
    raise AIProviderError(code, message, status_code, retry_after)


def network_error(exc: Exception) -> AIProviderError:
    if isinstance(exc, httpx.TimeoutException):
        return AIProviderError("provider_timeout", "The AI provider timed out.", 504)
    return AIProviderError("provider_unavailable", "The AI provider is unavailable.", 503)


def _response_error(response: httpx.Response) -> dict:
    try:
        data = response.json()
        if isinstance(data, dict):
            error = data.get("error", data)
            return error if isinstance(error, dict) else {"message": str(error)}
    except (ValueError, TypeError):
        pass
    return {}


def _is_model_not_found(response: httpx.Response) -> bool:
    body = _response_error(response)
    return response.status_code == 404 or "model" in str(body.get("error", body.get("message", ""))).casefold() and "not found" in str(body).casefold()


def _is_quota_error(response: httpx.Response) -> bool:
    if response.status_code not in {402, 403}:
        return False
    body = _response_error(response)
    return any(
        phrase in str(body).casefold()
        for phrase in ("quota", "insufficient_quota", "rate_limit")
    )

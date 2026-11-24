from collections.abc import Iterator

from django.conf import settings

from apps.ai.providers.groq import GroqProvider
from apps.ai.providers.ollama import OllamaProvider


def is_admin_user(user) -> bool:
    """Admin routing remains based on server-side Django permissions."""
    return bool(user.is_staff or user.is_superuser)


def provider_name_for(user) -> str:
    """Return the server-configured provider; clients never influence this choice."""
    if is_admin_user(user) or user.pk in settings.AI_OLLAMA_USER_IDS:
        return "ollama"
    return settings.AI_DEFAULT_PROVIDER


def requires_external_consent(user) -> bool:
    return provider_name_for(user) != "ollama"


class AIService:
    def __init__(self, ollama_factory=OllamaProvider, groq_factory=GroqProvider):
        self.ollama_factory = ollama_factory
        self.groq_factory = groq_factory

    def provider_for(self, user):
        if provider_name_for(user) == "ollama":
            return self.ollama_factory()
        return self.groq_factory()

    def chat(self, user, messages: list[dict]) -> dict:
        return self.provider_for(user).chat(messages)

    def stream(self, user, messages: list[dict]) -> Iterator[dict]:
        provider = self.provider_for(user)
        yield {"type": "metadata", "provider": provider.name, "model": provider.model}
        yield from provider.stream(messages)

from abc import ABC, abstractmethod


class AIProviderError(Exception):
    def __init__(self, code: str, message: str, status_code: int, retry_after: str | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.retry_after = retry_after


class AIProvider(ABC):
    name: str

    @abstractmethod
    def chat(self, messages: list[dict]) -> dict:
        """Return normalized text, model, provider, and optional usage."""

    @abstractmethod
    def stream(self, messages: list[dict]):
        """Yield normalized streaming events."""

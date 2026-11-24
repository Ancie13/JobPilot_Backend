from typing import Any

import httpx


ARBEITNOW_API_URL = "https://www.arbeitnow.com/api/job-board-api"


class ArbeitnowSource:
    """Async client for Arbeitnow's public job-board API."""

    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        self._client = client or httpx.AsyncClient(timeout=20.0)
        self._owns_client = client is None

    async def fetch_page(self, page: int = 1) -> dict[str, Any]:
        response = await self._client.get(ARBEITNOW_API_URL, params={"page": page})
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict):
            raise ValueError("Arbeitnow API returned a non-object response")
        return payload

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()


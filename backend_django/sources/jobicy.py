from typing import Any

import httpx
from django.conf import settings

JOBICY_API_URL = "https://jobicy.com/api/jobs"


class JobicySource:
    """Client for Jobicy's documented public cursor-paginated jobs API."""

    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        self._client = client or httpx.AsyncClient(timeout=settings.JOB_SEARCH_TIMEOUT)
        self._owns_client = client is None

    async def fetch_jobs(self, max_pages: int = 1) -> list[dict[str, Any]]:
        jobs: list[dict[str, Any]] = []
        cursor = None
        for _ in range(max_pages):
            params: dict[str, Any] = {"count": settings.JOBICY_PAGE_SIZE}
            if cursor:
                params["cursor"] = cursor
            response = await self._client.get(JOBICY_API_URL, params=params)
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
                raise ValueError("Jobicy API returned an invalid jobs response")
            jobs.extend(job for job in payload["jobs"] if isinstance(job, dict))
            cursor = payload.get("nextCursor")
            if not isinstance(cursor, str) or not cursor or payload.get("hasMore") is False:
                break
        return jobs

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

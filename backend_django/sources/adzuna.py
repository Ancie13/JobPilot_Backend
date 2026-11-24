from typing import Any

import httpx
from django.conf import settings

ADZUNA_API_ROOT = "https://api.adzuna.com/v1/api/jobs"


class AdzunaSource:
    """Optional paginated Adzuna client; disabled when credentials are absent."""

    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        self._client = client or httpx.AsyncClient(timeout=settings.JOB_SEARCH_TIMEOUT)
        self._owns_client = client is None

    @property
    def enabled(self) -> bool:
        return bool(settings.ADZUNA_APP_ID and settings.ADZUNA_APP_KEY)

    async def fetch_jobs(self, keywords=(), max_pages: int = 1) -> list[dict[str, Any]]:
        if not settings.ADZUNA_APP_ID or not settings.ADZUNA_APP_KEY:
            return []
        jobs: list[dict[str, Any]] = []
        for country in settings.ADZUNA_COUNTRIES:
            for page in range(1, max_pages + 1):
                params: dict[str, Any] = {
                    "app_id": settings.ADZUNA_APP_ID,
                    "app_key": settings.ADZUNA_APP_KEY,
                    "results_per_page": settings.ADZUNA_PAGE_SIZE,
                }
                query = " ".join(term.strip() for term in keywords if term.strip())
                if query:
                    params["what"] = query
                response = await self._client.get(
                    f"{ADZUNA_API_ROOT}/{country}/search/{page}", params=params
                )
                response.raise_for_status()
                payload = response.json()
                if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
                    raise ValueError("Adzuna API returned an invalid jobs response")
                page_jobs = [job for job in payload["results"] if isinstance(job, dict)]
                jobs.extend({**job, "_country": country} for job in page_jobs)
                if len(page_jobs) < settings.ADZUNA_PAGE_SIZE:
                    break
        return jobs

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

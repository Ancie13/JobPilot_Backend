import asyncio
import time
from concurrent.futures import Future
from threading import Lock
from typing import Any

import httpx


REMOTIVE_API_URL = "https://remotive.com/api/remote-jobs"
REMOTIVE_CACHE_TTL_SECONDS = 6 * 60 * 60
_cache_lock = Lock()
_cached_jobs: list[dict[str, Any]] | None = None
_cached_at = 0.0
_in_flight: Future[list[dict[str, Any]]] | None = None


class RemotiveSource:
    """Async client with a process-wide cache to respect Remotive's pull guidance."""

    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        self._client = client or httpx.AsyncClient(timeout=20.0)
        self._owns_client = client is None

    async def fetch_jobs(self) -> list[dict[str, Any]]:
        global _cached_at, _cached_jobs, _in_flight
        with _cache_lock:
            if _cached_jobs is not None and time.monotonic() - _cached_at < REMOTIVE_CACHE_TTL_SECONDS:
                return list(_cached_jobs)
            if _in_flight is None:
                _in_flight = Future()
                is_fetcher = True
            else:
                is_fetcher = False
            pending = _in_flight

        if not is_fetcher:
            return await asyncio.wrap_future(pending)

        try:
            response = await self._client.get(REMOTIVE_API_URL)
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
                raise ValueError("Remotive API returned an invalid jobs response")
            jobs = [job for job in payload["jobs"] if isinstance(job, dict)]
        except BaseException as exc:
            with _cache_lock:
                if _in_flight is pending:
                    _in_flight = None
            pending.set_exception(exc)
            raise

        with _cache_lock:
            _cached_jobs = jobs
            _cached_at = time.monotonic()
            if _in_flight is pending:
                _in_flight = None
        pending.set_result(jobs)
        return list(jobs)

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()


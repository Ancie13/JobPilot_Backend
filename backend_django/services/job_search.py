import asyncio
import logging
import re
from collections.abc import Sequence
from datetime import datetime, timezone
from difflib import SequenceMatcher
from typing import Any, Callable
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit

from django.conf import settings

from parsers.adzuna import parse_adzuna_job
from parsers.arbeitnow import parse_arbeitnow_job
from parsers.jobicy import parse_jobicy_job
from parsers.remotive import parse_remotive_job
from services.job_model import Job
from sources.adzuna import AdzunaSource
from sources.arbeitnow import ArbeitnowSource
from sources.jobicy import JobicySource
from sources.remotive import RemotiveSource

logger = logging.getLogger(__name__)


class JobSearchService:
    def __init__(self, source=None, remotive_source=None, jobicy_source=None, adzuna_source=None, result_limit=None) -> None:
        self.source = source or ArbeitnowSource()
        self.remotive_source = remotive_source or RemotiveSource()
        self.jobicy_source = jobicy_source or JobicySource()
        self.adzuna_source = adzuna_source or AdzunaSource()
        self.result_limit = result_limit or settings.JOB_SEARCH_RESULT_LIMIT
        self.provider_failures: list[str] = []
        self.successful_providers = 0
        self.available_providers = 0

    async def search(self, keywords: Sequence[str] = (), max_pages: int | None = None) -> list[Job]:
        max_pages = max_pages or settings.JOB_SEARCH_DEFAULT_MAX_PAGES
        if max_pages < 1 or max_pages > settings.JOB_SEARCH_MAX_PAGES:
            raise ValueError(f"max_pages must be between 1 and {settings.JOB_SEARCH_MAX_PAGES}")
        terms = [term.casefold().strip() for term in keywords if term.strip()]
        self.provider_failures = []
        self.successful_providers = 0

        async def safe_fetch(name, fetch):
            try:
                result = await fetch()
                self.successful_providers += 1
                return result
            except Exception:
                self.provider_failures.append(name)
                logger.exception("%s job search failed", name)
                return []

        async def fetch_arbeitnow():
            jobs = []
            for page in range(1, max_pages + 1):
                payload = await self.source.fetch_page(page)
                if not isinstance(payload, dict):
                    raise ValueError("Arbeitnow API returned a non-object response")
                jobs.extend(payload.get("data", []) if isinstance(payload.get("data"), list) else [])
                links = payload.get("links")
                if isinstance(links, dict) and not links.get("next"):
                    break
            return jobs

        fetches = [
            safe_fetch("arbeitnow", fetch_arbeitnow),
            safe_fetch("remotive", self.remotive_source.fetch_jobs),
            safe_fetch("jobicy", lambda: self.jobicy_source.fetch_jobs(max_pages=max_pages)),
        ]
        parsers: tuple[Callable[[Any], Job | None], ...] = (
            parse_arbeitnow_job, parse_remotive_job, parse_jobicy_job
        )
        if getattr(self.adzuna_source, "enabled", True):
            fetches.append(safe_fetch("adzuna", lambda: self.adzuna_source.fetch_jobs(terms, max_pages=max_pages)))
            parsers += (parse_adzuna_job,)
        self.available_providers = len(fetches)
        groups = await asyncio.gather(*fetches)
        seen_ids: set[tuple[str, str]] = set()
        seen_urls: set[str] = set()
        jobs: list[Job] = []
        for raw_jobs, parser in zip(groups, parsers):
            for raw in raw_jobs:
                job = parser(raw)
                if job is None:
                    continue
                searchable = f"{job.title} {job.company or ''} {job.location or ''} {job.description} {' '.join(job.tags)}".casefold()
                if terms and not any(term in searchable for term in terms):
                    continue
                identity = (job.source.casefold(), job.source_id.casefold())
                canonical_url = _canonical_url(str(job.url))
                if identity in seen_ids or canonical_url in seen_urls:
                    continue
                if any(_same_cross_source_listing(job, existing) for existing in jobs):
                    continue
                seen_ids.add(identity)
                seen_urls.add(canonical_url)
                jobs.append(job)
                if len(jobs) >= self.result_limit:
                    logger.info("Job search reached configured result limit (%s)", self.result_limit)
                    return jobs
        return jobs

    async def aclose(self) -> None:
        await asyncio.gather(
            self.source.aclose(), self.remotive_source.aclose(),
            self.jobicy_source.aclose(), self.adzuna_source.aclose(),
            return_exceptions=True,
        )


def _canonical_url(value: str) -> str:
    parsed = urlsplit(value.strip())
    host = (parsed.hostname or "").casefold().removeprefix("www.")
    port = f":{parsed.port}" if parsed.port and parsed.port not in (80, 443) else ""
    path = unquote(parsed.path).rstrip("/")
    tracking = {"ref", "source", "fbclid", "gclid", "mc_cid", "mc_eid"}
    query = [
        (key, value) for key, value in parse_qsl(parsed.query, keep_blank_values=True)
        if key.casefold() not in tracking and not key.casefold().startswith("utm_")
    ]
    return urlunsplit((parsed.scheme.casefold() or "https", host + port, path, urlencode(sorted(query)), "")).casefold()


def _normalize(value: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (value or "").casefold()).strip()


def _same_cross_source_listing(job: Job, existing: Job) -> bool:
    if job.source == existing.source:
        return False
    if not all((_normalize(job.title), _normalize(job.company), _normalize(job.location))):
        return False
    if (_normalize(job.title), _normalize(job.company), _normalize(job.location)) != (
        _normalize(existing.title), _normalize(existing.company), _normalize(existing.location)
    ):
        return False
    if not job.description.strip() or not existing.description.strip():
        return False
    if SequenceMatcher(None, _normalize(job.description), _normalize(existing.description), autojunk=False).ratio() < 0.94:
        return False
    if not job.published_at or not existing.published_at:
        return False
    left = job.published_at
    right = existing.published_at
    if left.tzinfo is None:
        left = left.replace(tzinfo=timezone.utc)
    if right.tzinfo is None:
        right = right.replace(tzinfo=timezone.utc)
    if abs((left - right).total_seconds()) > 36 * 60 * 60:
        return False
    return True

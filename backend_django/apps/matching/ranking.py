from datetime import datetime, timezone

from apps.matching.scoring import score_match
from apps.matching.services import serialize_job_snapshot


def _published_at(job):
    value = job.get("published_at")
    if not isinstance(value, str) or not value.strip():
        return float("-inf")
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.timestamp()
    except (ValueError, OverflowError):
        return float("-inf")


def rank_jobs(candidate, jobs):
    """Score unique snapshots with the same deterministic scorer used by saved matches."""
    ranked = []
    seen = set()
    for raw_job in jobs:
        job = serialize_job_snapshot(raw_job)
        identity = (
            (job.get("source", "").casefold(), job.get("source_id", "").casefold())
            if job.get("source_id")
            else ("url", job.get("url", "").split("?", 1)[0].rstrip("/").casefold())
        )
        if identity in seen:
            continue
        seen.add(identity)
        ranked.append({"job": job, **score_match(candidate, job)})
    ranked.sort(
        key=lambda item: (
            item["overall_score"] if item["overall_score"] is not None else -1,
            _published_at(item["job"]),
        ),
        reverse=True,
    )
    return ranked

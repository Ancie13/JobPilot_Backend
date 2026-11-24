from datetime import datetime, timezone
from typing import Any

from pydantic import ValidationError

from parsers.html import clean_html
from services.job_model import Job


def _text(value: Any) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _string_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [item.strip() for item in value if isinstance(item, str) and item.strip()]


def _published_at(value: Any) -> datetime | None:
    if isinstance(value, bool):
        return None
    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value, tz=timezone.utc)
        if isinstance(value, str) and value.strip():
            try:
                return datetime.fromtimestamp(float(value), tz=timezone.utc)
            except ValueError:
                parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
                return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed
    except (OverflowError, OSError, ValueError):
        return None
    return None


def parse_arbeitnow_job(raw: Any) -> Job | None:
    if not isinstance(raw, dict):
        return None
    source_id = _text(raw.get("slug")) or _text(raw.get("source_id"))
    title = _text(raw.get("title"))
    url = _text(raw.get("url"))
    if not source_id or not title or not url:
        return None
    employment_type = raw.get("employment_type", raw.get("job_types"))
    if isinstance(employment_type, list):
        employment_type = _string_list(employment_type)
    elif not isinstance(employment_type, str):
        employment_type = None
    try:
        return Job(
            source=_text(raw.get("source")) or "arbeitnow",
            source_id=source_id,
            title=title,
            company=_text(raw.get("company_name")) or _text(raw.get("company")),
            location=_text(raw.get("location")),
            url=url,
            description=clean_html(raw["description"]) if isinstance(raw.get("description"), str) else "",
            published_at=_published_at(raw.get("created_at", raw.get("published_at"))),
            remote=raw.get("remote") if isinstance(raw.get("remote"), bool) else None,
            employment_type=employment_type,
            tags=_string_list(raw.get("tags")),
            salary_text=_text(raw.get("salary_text")) or _text(raw.get("salary")),
        )
    except ValidationError:
        return None


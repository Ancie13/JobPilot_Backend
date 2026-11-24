from datetime import datetime
from typing import Any

from pydantic import ValidationError

from parsers.html import clean_html
from services.job_model import Job


def _text(value: Any) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def parse_remotive_job(raw: Any) -> Job | None:
    if not isinstance(raw, dict):
        return None
    raw_id = raw.get("id")
    source_id = str(raw_id).strip() if isinstance(raw_id, (int, str)) and not isinstance(raw_id, bool) else ""
    title = _text(raw.get("title"))
    url = _text(raw.get("url"))
    if not source_id or not title or not url:
        return None
    publication_date = raw.get("publication_date")
    try:
        published_at = (
            datetime.fromisoformat(publication_date.strip().replace("Z", "+00:00"))
            if isinstance(publication_date, str) and publication_date.strip()
            else None
        )
    except ValueError:
        published_at = None
    category = _text(raw.get("category"))
    description = raw.get("description")
    try:
        return Job(
            source="remotive",
            source_id=source_id,
            title=title,
            company=_text(raw.get("company_name")),
            location=_text(raw.get("candidate_required_location")),
            url=url,
            description=clean_html(description) if isinstance(description, str) else "",
            published_at=published_at,
            remote=True,
            employment_type=_text(raw.get("job_type")),
            tags=[category] if category else [],
            salary_text=_text(raw.get("salary")),
        )
    except ValidationError:
        return None


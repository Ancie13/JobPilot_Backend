from datetime import datetime
from typing import Any

from pydantic import ValidationError

from parsers.html import clean_html
from services.job_model import Job


def _text(value: Any) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value.strip()] if value.strip() else []
    if isinstance(value, list):
        return [item.strip() for item in value if isinstance(item, str) and item.strip()]
    return []


def parse_jobicy_job(raw: Any) -> Job | None:
    if not isinstance(raw, dict):
        return None
    source_id = _text(str(raw.get("id", "")))
    title = _text(raw.get("jobTitle"))
    url = _text(raw.get("url"))
    if not source_id or not title or not url:
        return None
    publication = _text(raw.get("pubDate"))
    try:
        published_at = datetime.fromisoformat(publication.replace("Z", "+00:00")) if publication else None
    except ValueError:
        published_at = None
    salary = None
    if raw.get("annualSalaryMin") or raw.get("annualSalaryMax"):
        salary = " - ".join(str(raw[key]) for key in ("annualSalaryMin", "annualSalaryMax") if raw.get(key))
        salary = f"{salary} {raw.get(' salaryCurrency', raw.get('salaryCurrency', ''))}".strip()
    description = raw.get("jobDescription") or raw.get("jobExcerpt") or ""
    try:
        return Job(
            source="jobicy", source_id=source_id, title=title,
            company=_text(raw.get("companyName")), location=_text(raw.get("jobGeo")), url=url,
            description=clean_html(description) if isinstance(description, str) else "",
            published_at=published_at, remote=True,
            employment_type=_strings(raw.get("jobType")) or None,
            tags=_strings(raw.get("jobIndustry")) + _strings(raw.get("jobLevel")),
            salary_text=salary,
        )
    except ValidationError:
        return None

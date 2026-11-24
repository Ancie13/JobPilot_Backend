from datetime import datetime
from typing import Any

from pydantic import ValidationError

from parsers.html import clean_html
from services.job_model import Job


def _text(value: Any) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def parse_adzuna_job(raw: Any) -> Job | None:
    if not isinstance(raw, dict):
        return None
    raw_id = raw.get("id")
    source_id = f"{raw.get('_country', 'gb')}:{raw_id}" if isinstance(raw_id, (int, str)) else ""
    title = _text(raw.get("title"))
    url = _text(raw.get("redirect_url")) or _text(raw.get("url"))
    if not source_id or not title or not url:
        return None
    company = raw.get("company") if isinstance(raw.get("company"), dict) else {}
    location = raw.get("location") if isinstance(raw.get("location"), dict) else {}
    category = raw.get("category") if isinstance(raw.get("category"), dict) else {}
    publication = _text(raw.get("created"))
    try:
        published_at = datetime.fromisoformat(publication.replace("Z", "+00:00")) if publication else None
    except ValueError:
        published_at = None
    minimum, maximum = raw.get("salary_min"), raw.get("salary_max")
    salary = None
    if minimum is not None or maximum is not None:
        salary = f"{minimum if minimum is not None else ''} - {maximum if maximum is not None else ''} {raw.get('currency', '')}".strip()
    try:
        return Job(
            source="adzuna", source_id=source_id, title=title,
            company=_text(company.get("display_name")),
            location=_text(location.get("display_name")), url=url,
            description=clean_html(raw["description"]) if isinstance(raw.get("description"), str) else "",
            published_at=published_at, remote=None,
            employment_type=_text(raw.get("contract_type")),
            tags=[category["label"]] if isinstance(category.get("label"), str) else [],
            salary_text=salary,
        )
    except ValidationError:
        return None

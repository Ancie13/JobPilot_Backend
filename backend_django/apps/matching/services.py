import hashlib
import json
from datetime import datetime

from apps.ai.providers.base import AIProviderError
from apps.ai.services import requires_external_consent
from apps.applications.models import JobApplication
from apps.matching.data import collect_candidate_data
from apps.matching.models import JobMatch
from apps.matching.scoring import score_match
from apps.matching.semantic import explain_with_ai
from apps.matching.weights import ALGORITHM_VERSION


class CandidateSelectionError(ValueError):
    pass


def analyze_job(user, job, *, resume_id=None, include_ai=False, application=None, previous=None, candidate_data=None):
    try:
        candidate = candidate_data if candidate_data is not None else collect_candidate_data(user, resume_id)
    except ValueError as exc:
        raise CandidateSelectionError(str(exc)) from exc
    job = serialize_job_snapshot(job)
    fingerprint = _fingerprint(candidate, job)
    matches = JobMatch.objects.filter(user=user, application=application)
    if job.get("source_id"):
        matches = matches.filter(
            job_snapshot__source=job.get("source", ""),
            job_snapshot__source_id=job["source_id"],
        )
    elif job.get("url"):
        matches = matches.filter(job_snapshot__url=job["url"])
    else:
        matches = matches.none()

    equivalent = matches.filter(input_fingerprint=fingerprint, algorithm_version=ALGORITHM_VERSION)
    if include_ai:
        # A deterministic or failed result is not a completed AI result. Keep it
        # in history and make a new attempt; reuse only successful AI analysis.
        completed = equivalent.filter(ai_status="completed").first()
        if completed:
            return completed, True
    else:
        reusable = equivalent.first()
        if reusable:
            return reusable, True

    # Keep the explicit refresh target as the history parent. For ordinary
    # matching, link to the newest result for this user/job when available.
    if previous is None:
        previous = matches.first()

    result = score_match(candidate, job)
    deterministic = {
        "strengths": [f"Matches {skill}" for skill in result["matching_skills"][:6]],
        "weaknesses": [f"Job lists {skill} not found in your profile/CV" for skill in result["missing_skills"][:6]],
        "recommendations": [f"Consider building evidence for {skill}" for skill in result["missing_skills"][:6]],
    }
    result.update(deterministic)
    ai_status = "not_requested"
    if include_ai:
        try:
            explanation = explain_with_ai(user, candidate, job, result)
            result["ai_explanation"] = explanation["summary"]
            result["strengths"] = explanation["strengths"] or result["strengths"]
            result["weaknesses"] = explanation["weaknesses"]
            result["recommendations"] = explanation["recommendations"]
            # Keep the deterministic list authoritative; semantic output may only corroborate it.
            result["ai_provider"] = explanation["provider"]
            result["ai_model"] = explanation["model"]
            ai_status = "completed"
        except (AIProviderError, ValueError, TypeError, KeyError):
            result["ai_explanation"] = "AI analysis is temporarily unavailable; the deterministic estimate is shown."
            ai_status = "unavailable"
    else:
        result["ai_explanation"] = ""

    match = JobMatch.objects.create(
        user=user,
        application=application,
        recalculated_from=previous,
        job_snapshot=job,
        result=result,
        algorithm_version=ALGORITHM_VERSION,
        input_fingerprint=fingerprint,
        ai_status=ai_status,
    )
    return match, False


def serialize_job_snapshot(job):
    """Copy a job payload and make its JSON date field serializable."""
    snapshot = dict(job)
    published_at = snapshot.get("published_at")
    if isinstance(published_at, datetime):
        snapshot["published_at"] = published_at.isoformat()
    return snapshot


def application_snapshot(application):
    return serialize_job_snapshot({
        "source": application.source,
        "source_id": application.source_id,
        "title": application.title,
        "company": application.company,
        "location": application.location,
        "url": application.url,
        "description": application.description,
        "published_at": application.published_at,
        "remote": application.remote,
        "employment_type": application.employment_type,
        "tags": list(application.tags or []),
        "salary_text": application.salary_text,
    })


def refresh_match(user, match, *, resume_id=None, include_ai=False, consent=False):
    if include_ai and requires_external_consent(user) and not consent:
        raise CandidateSelectionError("Explicit consent is required before profile/CV-derived data is sent to an external AI provider.")
    application = match.application
    current_job = application_snapshot(application) if application else match.job_snapshot
    # Fingerprints also cover candidate data; reuse only if fully unchanged.
    return analyze_job(user, current_job, resume_id=resume_id, include_ai=include_ai, application=application, previous=match)


def _fingerprint(candidate, job):
    payload = json.dumps({"candidate": candidate, "job": job, "algorithm": ALGORITHM_VERSION}, sort_keys=True, default=str, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()

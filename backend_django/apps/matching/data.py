from apps.profiles.models import CandidateProfile
from apps.resumes.models import Resume


def collect_candidate_data(user, resume_id=None):
    try:
        profile = user.candidate_profile
    except CandidateProfile.DoesNotExist:
        profile = None

    resume = None
    if resume_id is not None:
        resume = Resume.objects.filter(pk=resume_id, user=user).first()
        if resume is None:
            raise ValueError("The selected CV does not belong to this user or does not exist.")
    elif user.is_authenticated:
        resume = Resume.objects.filter(user=user, is_primary=True).first()

    profile_data = {
        "skills": list(profile.skills or []) if profile else [],
        "technologies": list(profile.preferred_technologies or []) if profile else [],
        "experience": list(profile.experience or []) if profile else [],
        "education": list(profile.education or []) if profile else [],
        "positions": list(profile.desired_positions or []) if profile else [],
        "location": profile.location if profile else "",
        "work_preferences": list(profile.work_preferences or []) if profile else [],
        "employment_types": list(profile.employment_preferences or []) if profile else [],
        "salary_min": str(profile.salary_min) if profile and profile.salary_min is not None else None,
        "salary_max": str(profile.salary_max) if profile and profile.salary_max is not None else None,
        "salary_currency": profile.salary_currency if profile else "",
        "summary": profile.summary if profile else "",
    }
    cv = resume.extracted_data if resume and resume.parse_status == Resume.ParseStatus.COMPLETED else {}
    # CV values are suggestions, so matching unions them with profile values without editing either record.
    profile_data["skills"] = merge_values(profile_data["skills"], cv.get("skills", []))
    profile_data["technologies"] = merge_values(profile_data["technologies"], cv.get("technologies", []))
    profile_data["experience"] = [*profile_data["experience"], *valid_objects(cv.get("experience"))]
    profile_data["education"] = [*profile_data["education"], *valid_objects(cv.get("education"))]
    profile_data["location"] = profile_data["location"] or _clean_string(cv.get("location"))
    profile_data["summary"] = " ".join(x for x in (profile_data["summary"], _clean_string(cv.get("summary"))) if x)
    profile_data["resume_id"] = resume.pk if resume else None
    return profile_data


def merge_values(*groups):
    values, seen = [], set()
    for group in groups:
        for value in group if isinstance(group, list) else []:
            if isinstance(value, str) and value.strip() and value.casefold().strip() not in seen:
                values.append(value.strip())
                seen.add(value.casefold().strip())
    return values


def valid_objects(values):
    return [value for value in values if isinstance(value, dict)] if isinstance(values, list) else []


def _clean_string(value):
    return value.strip()[:4000] if isinstance(value, str) else ""

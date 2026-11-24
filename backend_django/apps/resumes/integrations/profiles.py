from django.db import transaction

from apps.profiles.models import CandidateProfile


PROFILE_FIELD_MAP = {
    "phone": "phone",
    "location": "location",
    "summary": "summary",
    "skills": "skills",
    "technologies": "preferred_technologies",
    "experience": "experience",
    "education": "education",
    "languages": "languages",
}


@transaction.atomic
def apply_resume_suggestions(*, user, suggestions: dict, fields: list[str]) -> dict:
    """Apply user-confirmed suggestions without replacing populated profile fields."""
    profile, _ = CandidateProfile.objects.get_or_create(user=user)
    applied = []
    skipped = []

    for source_field in fields:
        value = suggestions.get(source_field)
        if source_field == "full_name":
            if not value or user.first_name or user.last_name:
                skipped.append(source_field)
                continue
            parts = value.split()
            user.first_name = parts[0]
            user.last_name = " ".join(parts[1:])
            user.save(update_fields=("first_name", "last_name"))
            applied.append(source_field)
            continue

        target_field = PROFILE_FIELD_MAP[source_field]
        if not value:
            skipped.append(source_field)
            continue
        current = getattr(profile, target_field)
        if target_field in {
            "skills", "preferred_technologies", "experience", "education", "languages"
        }:
            merged, changed = _merge_values(current, value, target_field)
            if changed:
                setattr(profile, target_field, merged)
                applied.append(source_field)
            else:
                skipped.append(source_field)
        elif current:
            skipped.append(source_field)
        else:
            setattr(profile, target_field, value)
            applied.append(source_field)

    if applied:
        profile.save()
    return {"applied": applied, "skipped": skipped}


def _merge_values(current: list, suggestions: list, field: str) -> tuple[list, bool]:
    merged = list(current)
    fingerprints = {_fingerprint(value) for value in current}
    changed = False
    for value in suggestions:
        if field == "languages" and isinstance(value, str):
            value = {"language": value}
        fingerprint = _fingerprint(value)
        if fingerprint not in fingerprints:
            merged.append(value)
            fingerprints.add(fingerprint)
            changed = True
    return merged, changed


def _fingerprint(value) -> str:
    if isinstance(value, dict):
        return "|".join(
            f"{key}:{str(item).casefold().strip()}"
            for key, item in sorted(value.items())
            if item not in (None, "", False)
        )
    return str(value).casefold().strip()

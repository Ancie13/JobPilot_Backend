"""Shared, conservative job experience-level classification."""

import re


INTERNSHIP = "internship"
JUNIOR = "junior"
MID_LEVEL = "mid_level"
SENIOR = "senior_level"
LEAD_MANAGER = "lead_manager"
UNKNOWN = "unknown"

LEVELS = (INTERNSHIP, JUNIOR, MID_LEVEL, SENIOR, LEAD_MANAGER, UNKNOWN)
LEVEL_LABELS = {
    INTERNSHIP: "Internship",
    JUNIOR: "Junior",
    MID_LEVEL: "Mid level",
    SENIOR: "Senior level",
    LEAD_MANAGER: "Lead / Manager",
    UNKNOWN: "Unknown",
}
LEVEL_ORDER = {INTERNSHIP: 0, JUNIOR: 1, MID_LEVEL: 2, SENIOR: 3, LEAD_MANAGER: 4}

_PATTERNS = (
    (LEAD_MANAGER, re.compile(r"\b(?:team\s+lead|tech(?:nical)?\s+lead|lead(?:\s+\w+){0,2}|engineering\s+manager|product\s+manager|manager|head\s+of)\b", re.I)),
    (INTERNSHIP, re.compile(r"\b(?:intern(?:ship)?|trainee)\b", re.I)),
    (JUNIOR, re.compile(r"\b(?:junior|jr\.?|entry[ -]?level|graduate)\b", re.I)),
    (MID_LEVEL, re.compile(r"\b(?:mid[ -]?level|intermediate)\b", re.I)),
    (SENIOR, re.compile(r"\b(?:senior|sr\.?|staff|principal|experienced)\b", re.I)),
)


def _classify_text(value):
    text = str(value or "")
    found = [level for level, pattern in _PATTERNS if pattern.search(text)]
    # Management titles are intentionally a distinct level, including titles
    # such as "Senior Engineering Manager".
    if LEAD_MANAGER in found:
        return LEAD_MANAGER
    return found[0] if len(found) == 1 else UNKNOWN


def classify_experience_level(job):
    """Classify a job using title first; only explicit metadata/role statements fall back."""
    if not isinstance(job, dict):
        job = vars(job) if hasattr(job, "__dict__") else {}
    title_level = _classify_text(job.get("title"))
    if title_level != UNKNOWN:
        return title_level

    for key in ("experience_level", "seniority", "job_level", "level"):
        value = job.get(key)
        if isinstance(value, str):
            level = _classify_text(value)
            if level != UNKNOWN:
                return level

    # Descriptions often mention senior/junior colleagues or customers. Only
    # accept text that explicitly declares the level of this role.
    description = str(job.get("description") or "")
    declared = re.search(
        r"\b(?:this\s+(?:role|position)\s+is|(?:role|position|seniority|experience\s+level)\s*[:\-])\s*"
        r"(?:an?\s+)?(intern(?:ship)?|trainee|junior|jr\.?|entry[ -]?level|graduate|mid[ -]?level|intermediate|senior|sr\.?|experienced|team\s+lead|engineering\s+manager|manager|head\s+of)\b",
        description,
        re.I,
    )
    if declared:
        return _classify_text(declared.group(1))
    return UNKNOWN


def matches_experience_levels(job, selected_levels):
    """Multi-select filtering uses exact canonical level membership."""
    return not selected_levels or classify_experience_level(job) in set(selected_levels)

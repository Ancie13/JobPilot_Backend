import re
from decimal import Decimal, InvalidOperation

from django.conf import settings

from apps.matching.weights import DEFAULT_WEIGHTS
from apps.jobs.experience import LEVEL_ORDER, UNKNOWN, classify_experience_level


ALIASES = {
    "js": "javascript", "ecmascript": "javascript", "ts": "typescript",
    "py": "python", "postgres": "postgresql", "postgresql": "postgresql",
    "k8s": "kubernetes", "amazon web services": "aws", "google cloud platform": "gcp",
    "reactjs": "react", "nodejs": "node.js", "node": "node.js",
    "c sharp": "c#", "dotnet": ".net", "asp.net core": "asp.net",
}
SKILLS = (
    "python", "django", "fastapi", "javascript", "typescript", "react", "angular", "vue",
    "node.js", "java", "spring", "c#", ".net", "asp.net", "go", "golang", "rust", "php",
    "ruby", "rails", "sql", "postgresql", "mysql", "mongodb", "redis", "aws", "azure", "gcp",
    "docker", "kubernetes", "terraform", "linux", "git", "ci/cd", "rest api", "graphql",
    "machine learning", "pytorch", "tensorflow", "pandas", "excel", "project management",
    "communication", "agile", "scrum",
)
TECHNOLOGY_SKILLS = set(SKILLS) - {"communication", "project management", "agile", "scrum"}
OPTIONAL_TERMS = ("nice to have", "nice-to-have", "preferred", "optional", "a plus", "bonus", "desirable")
GENERIC_TITLE_WORDS = {"developer", "engineer", "software", "programmer", "specialist", "architect", "the", "and", "or"}


def normalize_skill(value):
    text = re.sub(r"\s+", " ", str(value)).strip().casefold()
    return ALIASES.get(text, text)


def extract_requirements(job):
    tags = job.get("tags", [])
    haystack = " ".join(str(job.get(k) or "") for k in ("title", "description", "employment_type"))
    haystack = re.sub(r"<[^>]*>", " ", haystack).casefold()
    tag_values = tags if isinstance(tags, list) else []
    found = {normalize_skill(x) for x in tag_values if isinstance(x, str) and x.strip()}
    for skill in SKILLS:
        if re.search(r"(?<![\w+#.])" + re.escape(skill) + r"(?![\w+#.])", haystack):
            found.add(normalize_skill(skill))
    # Remove duplicate aliases by canonical form.
    labels = {}
    for value in tag_values:
        if isinstance(value, str) and normalize_skill(value) in found:
            labels.setdefault(normalize_skill(value), value.strip())
    return sorted(labels.get(skill, skill) for skill in found)


def score_match(candidate, job, weights=None):
    configured = {**DEFAULT_WEIGHTS, **getattr(settings, "MATCHING_WEIGHTS", {})}
    if weights:
        configured.update(weights)
    categories = {
        "skills": _skills_score(candidate, job),
        "technologies": _technologies_score(candidate, job),
        "experience": _experience_score(candidate, job),
        "position": _position_score(candidate, job),
        "location_preferences": _location_score(candidate, job),
        "salary": _salary_score(candidate, job),
    }
    available = {key: value for key, value in categories.items() if value["score"] is not None}
    total_weight = sum(max(0, int(configured.get(key, 0))) for key in available)
    overall = round(sum(value["score"] * max(0, int(configured.get(key, 0))) for key, value in available.items()) / total_weight) if total_weight else None
    return {
        "overall_score": overall,
        "categories": categories,
        "weight_contributions": {
            key: round(value["score"] * max(0, int(configured.get(key, 0))) / total_weight, 2)
            for key, value in available.items()
        } if total_weight else {},
        "matching_skills": sorted(set(categories["skills"]["matching_skills"]) | set(categories["technologies"]["matching_technologies"])),
        "missing_skills": categories["skills"]["missing_skills"],
        "requirements": extract_requirements(job),
        "strengths": [],
        "weaknesses": [],
        "explanation": _explanation(candidate, job, categories),
        "recommendations": [],
        "estimate_notice": "This score is an estimate, not a hiring decision or employment guarantee.",
    }


def _skills_score(candidate, job):
    requirements = {normalize_skill(x) for x in extract_requirements(job)}
    optional = _optional_requirements(job, requirements)
    required = requirements - optional
    candidate_skills = {normalize_skill(x) for x in candidate.get("skills", []) if isinstance(x, str) and x.strip()}
    candidate_all = candidate_skills | {normalize_skill(x) for x in candidate.get("technologies", []) if isinstance(x, str) and x.strip()}
    if not required or not candidate_skills:
        score = None
    else:
        score = round(100 * len(required & candidate_skills) / len(required))
    return {
        "score": score,
        "matching_skills": sorted(required & candidate_skills),
        "missing_skills": sorted(required - candidate_all),
        "required_skills": sorted(required),
        "optional_skills": sorted(optional),
        "requirements_count": len(required),
    }


def _optional_requirements(job, requirements):
    description = re.sub(r"<[^>]*>", " ", str(job.get("description") or "")).casefold()
    clauses = re.split(r"(?<=[.!?;])\s+|[\r\n]+", description)
    optional = set()
    for skill in requirements:
        if any(re.search(re.escape(skill), clause) and any(term in clause for term in OPTIONAL_TERMS) for clause in clauses):
            optional.add(skill)
    return optional


def _technologies_score(candidate, job):
    candidate_values = candidate.get("technologies", [])
    technologies = {normalize_skill(x) for x in candidate_values if isinstance(x, str) and x.strip()}
    job_values = {normalize_skill(x) for x in extract_requirements(job)}
    required = (job_values & TECHNOLOGY_SKILLS) - _optional_requirements(job, job_values)
    if not technologies or not required:
        return {"score": None, "matching_technologies": [], "missing_technologies": []}
    matched = technologies & required
    return {"score": round(100 * len(matched) / len(required)), "matching_technologies": sorted(matched), "missing_technologies": sorted(required - technologies)}


def _experience_score(candidate, job):
    records = candidate.get("experience", [])
    years = _candidate_years(records)
    title = str(job.get("title") or "")
    text = f"{title} {job.get('description', '')}"
    requested = re.search(r"(\d+)\s*\+?\s*(?:years|yrs)", text, re.I)
    exp_score = None
    if years is not None and requested:
        need = int(requested.group(1))
        exp_score = 100 if years >= need else round(100 * years / max(1, need))
    job_experience_level = classify_experience_level(job)
    if exp_score is None and records and job_experience_level != UNKNOWN:
        exp_score = 75 if job_experience_level in {"senior_level", "lead_manager", "mid_level"} else 65

    target_levels = [
        LEVEL_ORDER[level]
        for position in candidate.get("positions", [])
        if (level := classify_experience_level({"title": str(position)})) in LEVEL_ORDER
    ]
    target_level = max(target_levels) if target_levels else None
    job_level = LEVEL_ORDER.get(job_experience_level)
    seniority_score = None
    if target_level is not None and job_level is not None:
        difference = job_level - target_level
        seniority_score = 0 if difference >= 2 else 40 if difference == 1 else 55 if difference < 0 else 100

    required_education = next((level for level in ("doctorate", "phd", "master", "bachelor") if re.search(r"\b" + level + r"\b", text.casefold())), None)
    education = candidate.get("education", [])
    education_score = None
    if required_education and education:
        education_text = " ".join(str(value) for item in education if isinstance(item, dict) for value in item.values()).casefold()
        levels = {"bachelor": 1, "master": 2, "phd": 3, "doctorate": 3}
        found = next((level for level in levels if re.search(r"\b" + level + r"\b", education_text)), None)
        education_score = 100 if found and levels[found] >= levels[required_education] else 0
    available = [score for score in (exp_score, education_score, seniority_score) if score is not None]
    return {
        "score": round(sum(available) / len(available)) if available else None,
        "candidate_years": years,
        "required_years": int(requested.group(1)) if requested else None,
        "education_score": education_score,
        "required_education": required_education,
        "seniority_score": seniority_score,
        "candidate_seniority": target_level,
        "job_seniority": job_level,
        "job_experience_level": job_experience_level,
    }


def _candidate_years(records):
    if not records:
        return None
    explicit = []
    for record in records:
        if not isinstance(record, dict):
            continue
        text = " ".join(str(v) for v in record.values() if isinstance(v, str))
        match = re.search(r"(\d+(?:\.\d+)?)\s*\+?\s*(?:years|yrs)", text, re.I)
        if match:
            explicit.append(float(match.group(1)))
    return max(explicit) if explicit else None


def _position_score(candidate, job):
    positions = candidate.get("positions", [])
    title = str(job.get("title") or "").casefold()
    if not positions or not title:
        return {"score": None}
    normalized_title = _position_tokens(title)
    if not normalized_title - GENERIC_TITLE_WORDS:
        return {"score": None, "matching_position": None}
    best = 0
    matching_position = None
    evaluated = False
    for position in positions:
        tokens = _position_tokens(str(position))
        meaningful = tokens - GENERIC_TITLE_WORDS
        if not meaningful:
            continue
        evaluated = True
        families = _title_families(str(position)) & _title_families(title)
        if families:
            score = 92 if len(tokens & normalized_title) else 82
        else:
            title_meaningful = normalized_title - GENERIC_TITLE_WORDS
            overlap = len(meaningful & title_meaningful)
            score = round(100 * overlap / len(meaningful | title_meaningful)) if overlap else 0
        if score > best:
            best = score
            matching_position = str(position)
    return {"score": best if evaluated else None, "matching_position": matching_position if best else None}


def _position_tokens(value):
    text = re.sub(r"full[ -]?stack", " fullstack ", value.casefold())
    text = re.sub(r"front[ -]?end", " frontend ", text)
    text = re.sub(r"back[ -]?end", " backend ", text)
    return _words(text)


def _title_families(value):
    text = re.sub(r"[^a-z0-9+#.]+", " ", value.casefold())
    families = set()
    patterns = {
        "fullstack": (r"\bfull ?stack\b",),
        "frontend": (r"\bfront ?end\b", r"\breact\b", r"\bangular\b", r"\bvue\b"),
        "backend": (r"\bback ?end\b", r"\.net\b", r"\basp\.net\b", r"\bdjango\b", r"\bfastapi\b", r"\bspring\b", r"\bnode\.js\b"),
        "devops": (r"\bdevops\b", r"\bcloud\b", r"\bplatform\b", r"\bsre\b", r"site reliability"),
        "android": (r"\bandroid\b",),
        "mobile": (r"\bmobile\b", r"\bios\b", r"\bandroid\b"),
        "data": (r"\bdata\b", r"\banalytics?\b", r"\bmachine learning\b"),
        "qa": (r"\bqa\b", r"quality assurance", r"\btest(?:er|ing)?\b"),
    }
    for family, expressions in patterns.items():
        if any(re.search(expression, text) for expression in expressions):
            families.add(family)
    return families


def _location_score(candidate, job):
    preferences = [str(x).casefold() for x in candidate.get("work_preferences", []) if isinstance(x, str)]
    location = str(job.get("location") or "").casefold()
    remote = job.get("remote")
    text = f"{job.get('title', '')} {job.get('description', '')}".casefold()
    job_mode = "remote" if remote is True or "remote" in text else "hybrid" if "hybrid" in text else "onsite" if "on-site" in text or "onsite" in text else None
    if not preferences and not candidate.get("location"):
        return {"score": None, "job_mode": job_mode}
    if job_mode and preferences:
        matched = any(job_mode in pref for pref in preferences)
        mode_score = 100 if matched else 20
        if job_mode == "remote" and any("remote" in pref for pref in preferences):
            mode_score = 100
    else:
        mode_score = None
    candidate_location = str(candidate.get("location") or "").casefold()
    place_score = None
    if candidate_location and location and remote is not True:
        aliases = {"czech republic": "czechia", "uk": "united kingdom", "usa": "united states"}
        candidate_location = aliases.get(candidate_location, candidate_location)
        location = aliases.get(location, location)
        place_score = 100 if candidate_location in location or location in candidate_location else 0
    values = [x for x in (mode_score, place_score) if x is not None]
    return {"score": round(sum(values) / len(values)) if values else None, "job_mode": job_mode}


def _salary_score(candidate, job):
    minimum = _decimal(candidate.get("salary_min"))
    maximum = _decimal(candidate.get("salary_max"))
    salary = str(job.get("salary_text") or "")
    numbers = [_decimal(x.replace(",", "")) for x in re.findall(r"\d[\d,]*(?:\.\d+)?", salary)]
    numbers = [x for x in numbers if x is not None]
    salary_score = None
    salary_range = None
    if (minimum is not None or maximum is not None) and numbers:
        low, high = min(numbers), max(numbers)
        salary_score = 0 if (maximum is not None and low > maximum) or (minimum is not None and high < minimum) else 100
        salary_range = [str(low), str(high)]
    expected_types = {normalize_skill(value) for value in candidate.get("employment_types", []) if isinstance(value, str)}
    raw_type = job.get("employment_type")
    job_types = raw_type if isinstance(raw_type, list) else [raw_type] if isinstance(raw_type, str) else []
    actual_types = {normalize_skill(value) for value in job_types if isinstance(value, str) and value.strip()}
    employment_score = None
    if expected_types and actual_types:
        employment_score = 100 if expected_types & actual_types else 0
    available = [value for value in (salary_score, employment_score) if value is not None]
    return {"score": round(sum(available) / len(available)) if available else None, "salary_score": salary_score, "employment_score": employment_score, "salary_range": salary_range}


def _explanation(candidate, job, categories):
    details = []
    position = categories["position"].get("matching_position")
    if position:
        details.append(f"related to your {position} preference")
    matching = categories["skills"].get("matching_skills", [])
    if matching:
        details.append(f"matches skills including {', '.join(matching[:3])}")
    location = categories["location_preferences"].get("score")
    if location is not None and location >= 80:
        details.append("fits your location or work-mode preferences")
    if not details:
        return "Compatibility estimate based on the profile and job details available. Add skills, desired positions, or preferences for a more useful comparison."
    return "Matches because it " + " and ".join(details) + "."


def _decimal(value):
    try:
        return Decimal(str(value)) if value is not None and str(value).strip() else None
    except (InvalidOperation, ValueError):
        return None


def _words(value):
    return set(re.findall(r"[a-z0-9+#.]+", value.casefold()))

import re


SECTION_ALIASES = {
    "summary": {"summary", "professional summary", "profile", "professional profile", "objective"},
    "skills": {"skills", "technical skills", "core skills", "core competencies", "technologies"},
    "experience": {"experience", "work experience", "employment history", "professional experience"},
    "education": {"education", "academic background"},
    "languages": {"languages", "language skills"},
    "certifications": {"certifications", "certificates", "licenses and certifications"},
}
ALL_HEADINGS = {heading for values in SECTION_ALIASES.values() for heading in values}


def extract_resume_information(text: str) -> dict:
    """Extract conservative, section-based suggestions without inferring missing facts."""
    clean_text = text.replace("\r", "\n")
    lines = [line.strip() for line in clean_text.splitlines()]
    sections = _sections(lines)
    flat_text = "\n".join(lines)

    name = _label_value(lines, ("full name", "name"))
    email_match = re.search(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", flat_text, re.I)
    phone = _label_value(lines, ("phone", "mobile", "telephone")) or _find_phone(lines)
    location = _label_value(lines, ("location", "address", "based in"))
    skills = _split_list(sections.get("skills", ""))
    return {
        "full_name": name,
        "email": email_match.group(0) if email_match else "",
        "phone": phone,
        "location": location,
        "summary": _clean_section(sections.get("summary", "")),
        "skills": skills,
        "technologies": skills.copy(),
        "experience": _extract_records(sections.get("experience", ""), "experience"),
        "education": _extract_records(sections.get("education", ""), "education"),
        "languages": _split_list(sections.get("languages", "")),
        "certifications": _split_list(sections.get("certifications", "")),
    }


def _normalize_heading(line: str) -> str:
    return re.sub(r"\s+", " ", line.strip().rstrip(":").casefold())


def _sections(lines: list[str]) -> dict[str, str]:
    aliases = {
        heading: key for key, headings in SECTION_ALIASES.items() for heading in headings
    }
    found: dict[str, list[str]] = {}
    current = None
    for line in lines:
        heading = _normalize_heading(line)
        if heading in aliases:
            current = aliases[heading]
            found.setdefault(current, [])
        elif current and heading not in ALL_HEADINGS:
            found[current].append(line)
    return {key: "\n".join(value).strip() for key, value in found.items()}


def _label_value(lines: list[str], labels: tuple[str, ...]) -> str:
    labels_pattern = "|".join(re.escape(label) for label in labels)
    pattern = re.compile(rf"^\s*(?:{labels_pattern})\s*:\s*(.+?)\s*$", re.I)
    for line in lines:
        match = pattern.match(line)
        if match:
            return match.group(1).strip()
    return ""


def _find_phone(lines: list[str]) -> str:
    for line in lines:
        if "@" in line:
            continue
        match = re.search(r"(?<!\w)\+?[\d][\d\s().-]{6,}[\d](?!\w)", line)
        if match:
            candidate = match.group(0).strip()
            digit_count = sum(character.isdigit() for character in candidate)
            if 7 <= digit_count <= 15:
                return candidate
    return ""


def _clean_section(value: str) -> str:
    return " ".join(line.strip().lstrip("•*- ") for line in value.splitlines() if line.strip())


def _split_list(value: str) -> list[str]:
    values = []
    for line in value.splitlines():
        line = line.strip().lstrip("•*- ").strip()
        if line:
            values.extend(part.strip() for part in re.split(r"[,;|•]", line) if part.strip())
    return _deduplicate(values)


def _extract_records(value: str, record_type: str) -> list[dict[str, str]]:
    records = []
    if record_type == "experience":
        pattern = re.compile(r"^(.+?)\s+(?:at|@)\s+([^|]+?)(?:\s*\|\s*(.+))?$", re.I)
        for line in value.splitlines():
            match = pattern.match(line.strip().lstrip("•*- "))
            if match:
                start_date, end_date = _split_dates((match.group(3) or "").strip())
                records.append({
                    "title": match.group(1).strip(),
                    "company": match.group(2).strip(),
                    "start_date": start_date,
                    "end_date": end_date,
                    "current": end_date.casefold() in {"present", "current"},
                    "description": "",
                })
    elif record_type == "education":
        pattern = re.compile(r"^(.+?)\s+(?:at|,\s*)\s*([^|]+?)(?:\s*\|\s*(.+))?$", re.I)
        for line in value.splitlines():
            match = pattern.match(line.strip().lstrip("•*- "))
            if match:
                degree, field_of_study = _split_degree(match.group(1).strip())
                start_date, end_date = _split_dates((match.group(3) or "").strip())
                records.append({
                    "degree": degree,
                    "field_of_study": field_of_study,
                    "institution": match.group(2).strip(),
                    "start_date": start_date,
                    "end_date": end_date,
                    "description": "",
                })
    return records


def _split_dates(value: str) -> tuple[str, str]:
    match = re.match(r"^(.+?)\s*(?:-|–|—|to)\s*(.+)$", value, re.I)
    if match:
        return match.group(1).strip(), match.group(2).strip()
    return value, ""


def _split_degree(value: str) -> tuple[str, str]:
    if "," in value:
        degree, field = value.split(",", 1)
        return degree.strip(), field.strip()
    return value, ""


def _deduplicate(values: list[str]) -> list[str]:
    seen = set()
    result = []
    for value in values:
        key = value.casefold()
        if key not in seen:
            seen.add(key)
            result.append(value)
    return result

from django.conf import settings

from apps.resumes.models import Resume
from apps.resumes.parsers import extract_document_text, extract_resume_information
from apps.resumes.parsers.documents import InvalidResumeFile


GENERIC_PARSE_ERROR = "The document could not be parsed. You can retry parsing."


def parse_resume(resume: Resume) -> Resume:
    """Parse a stored original, persisting a status without ever deleting its file."""
    resume.parse_status = Resume.ParseStatus.PROCESSING
    resume.parse_error = ""
    resume.save(update_fields=("parse_status", "parse_error", "updated_at"))

    try:
        with resume.document.open("rb") as document:
            content = document.read(settings.RESUME_MAX_UPLOAD_BYTES + 1)
        if len(content) > settings.RESUME_MAX_UPLOAD_BYTES:
            raise InvalidResumeFile("The stored document exceeds the configured size limit.")
        file_type, extracted_text = extract_document_text(resume.original_filename, content)
        if file_type != resume.file_type:
            raise InvalidResumeFile("The stored document type has changed.")
    except Exception:
        resume.parse_status = Resume.ParseStatus.FAILED
        resume.parse_error = "Text extraction failed. The original file is retained; you can retry parsing."
        resume.save(update_fields=("parse_status", "parse_error", "updated_at"))
        return resume

    resume.extracted_text = extracted_text
    resume.save(update_fields=("extracted_text", "updated_at"))
    try:
        resume.extracted_data = extract_resume_information(extracted_text)
    except Exception:
        resume.parse_status = Resume.ParseStatus.FAILED
        resume.parse_error = (
            "Structured extraction failed. The original file and extracted text are retained; "
            "you can retry parsing."
        )
        resume.save(update_fields=("parse_status", "parse_error", "updated_at"))
        return resume

    resume.parse_status = Resume.ParseStatus.COMPLETED
    resume.parse_error = ""
    resume.save(
        update_fields=(
            "extracted_text", "extracted_data", "parse_status", "parse_error", "updated_at"
        )
    )
    return resume

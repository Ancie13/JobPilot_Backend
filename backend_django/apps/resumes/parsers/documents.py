from io import BytesIO
from pathlib import PurePosixPath
from zipfile import ZipFile

from django.conf import settings
from docx import Document
from pypdf import PdfReader


class InvalidResumeFile(ValueError):
    """The upload does not contain a readable PDF or DOCX document."""


def extract_document_text(filename: str, content: bytes) -> tuple[str, str]:
    """Validate and extract text from supported files; return (extension, text)."""
    extension = validate_document_content(filename, content)
    if extension == "pdf":
        return extension, _extract_pdf(content)
    return extension, _extract_docx(content)


def validate_document_content(filename: str, content: bytes) -> str:
    """Validate extension and document structure without requiring text extraction."""
    extension = PurePosixPath(filename.replace("\\", "/")).suffix.lower().lstrip(".")
    if extension not in {"pdf", "docx"}:
        raise InvalidResumeFile("Upload a PDF or DOCX file.")
    if not content:
        raise InvalidResumeFile("The uploaded file is empty.")

    if extension == "pdf":
        _validate_pdf(content)
    else:
        _validate_docx(content)
    return extension


def _validate_pdf(content: bytes) -> None:
    if b"%PDF-" not in content[:1024]:
        raise InvalidResumeFile("The file extension does not match a PDF document.")
    try:
        reader = PdfReader(BytesIO(content), strict=True)
        if reader.is_encrypted:
            raise InvalidResumeFile("Password-protected PDFs are not supported.")
        if len(reader.pages) == 0:
            raise InvalidResumeFile("The PDF does not contain any pages.")
        if len(reader.pages) > settings.RESUME_MAX_PDF_PAGES:
            raise InvalidResumeFile("The PDF contains too many pages to process safely.")
    except InvalidResumeFile:
        raise
    except Exception as exc:
        raise InvalidResumeFile("The PDF is corrupted or cannot be read.") from exc


def _extract_pdf(content: bytes) -> str:
    try:
        reader = PdfReader(BytesIO(content), strict=True)
        if reader.is_encrypted:
            raise InvalidResumeFile("Password-protected PDFs are not supported.")
        if len(reader.pages) == 0:
            raise InvalidResumeFile("The PDF does not contain any pages.")
        if len(reader.pages) > settings.RESUME_MAX_PDF_PAGES:
            raise InvalidResumeFile("The PDF contains too many pages to process safely.")
        return "\n".join((page.extract_text() or "") for page in reader.pages).strip()
    except InvalidResumeFile:
        raise
    except Exception as exc:
        raise InvalidResumeFile("The PDF is corrupted or cannot be read.") from exc


def _extract_docx(content: bytes) -> str:
    _validate_docx(content)
    document = Document(BytesIO(content))
    blocks = [paragraph.text.strip() for paragraph in document.paragraphs if paragraph.text.strip()]
    for table in document.tables:
        for row in table.rows:
            cells = [cell.text.strip() for cell in row.cells if cell.text.strip()]
            if cells:
                blocks.append(" | ".join(cells))
    return "\n".join(blocks)


def _validate_docx(content: bytes) -> None:
    try:
        with ZipFile(BytesIO(content)) as archive:
            required_parts = {"[Content_Types].xml", "word/document.xml"}
            if not required_parts.issubset(set(archive.namelist())):
                raise InvalidResumeFile("The file extension does not match a DOCX document.")
            expanded_size = sum(item.file_size for item in archive.infolist())
            if expanded_size > settings.RESUME_MAX_EXPANDED_DOCX_BYTES:
                raise InvalidResumeFile("The DOCX contents are too large to process safely.")
            if archive.testzip() is not None:
                raise InvalidResumeFile("The DOCX file is corrupted.")
        Document(BytesIO(content))
    except InvalidResumeFile:
        raise
    except Exception as exc:
        raise InvalidResumeFile("The DOCX is corrupted or cannot be read.") from exc

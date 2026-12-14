"""Application preparation and automation services.

Reuses existing matching, resume generation, and AI infrastructure.
"""

import hashlib
import json
import logging
import uuid
from abc import ABC, abstractmethod
from typing import Any

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.ai.services import AIService, requires_external_consent
from apps.applications.models import (
    ApplicationAnswer,
    ApplicationAttempt,
    JobApplication,
)
from apps.matching.data import collect_candidate_data
from apps.matching.scoring import extract_requirements, normalize_skill
from apps.resumes.models import GeneratedResume, Resume

logger = logging.getLogger(__name__)


class PlatformAdapter(ABC):
    """Abstract base class for platform-specific application adapters."""

    name: str = "base"
    platform: str = JobApplication.Platform.OTHER
    method: str = JobApplication.AutomationMethod.MANUAL

    @abstractmethod
    def detect_application_url(self, job: JobApplication) -> str | None:
        """Return the external application URL for a job, or None if not available."""
        return None

    @abstractmethod
    def detect_form_fields(self, html_or_schema: Any) -> list[dict[str, Any]]:
        """Detect form fields from an application page HTML or schema."""
        return []

    @abstractmethod
    def fill_fields(
        self, fields: list[dict[str, Any]], answers: dict[str, str]
    ) -> dict[str, Any]:
        """Fill detected fields with prepared answers. Returns fill results."""
        return {"filled": [], "skipped": [], "errors": []}

    @abstractmethod
    def submit(self, fill_result: dict[str, Any]) -> dict[str, Any]:
        """Submit the filled application. Returns confirmation details."""
        return {"status": "manual_handoff", "details": {}}

    def can_handle(self, job: JobApplication) -> bool:
        """Return True if this adapter can handle the given job."""
        return bool(self.detect_application_url(job))


class ManualAdapter(PlatformAdapter):
    """Fallback adapter: provides prepared data for manual submission."""

    name = "manual"
    platform = JobApplication.Platform.COMPANY
    method = JobApplication.AutomationMethod.MANUAL

    def detect_application_url(self, job: JobApplication) -> str | None:
        return job.url or job.external_url or None

    def detect_form_fields(self, html_or_schema: Any) -> list[dict[str, Any]]:
        return []

    def fill_fields(self, fields, answers):
        return {"filled": [], "skipped": [], "errors": []}

    def submit(self, fill_result):
        return {"status": "manual_handoff", "details": {}}


class PlatformAdapterRegistry:
    """Registry of platform adapters. New platforms can be added by registering adapters."""

    def __init__(self):
        self._adapters: list[PlatformAdapter] = []
        self._register_builtins()

    def _register_builtins(self):
        self.register(ManualAdapter())

    def register(self, adapter: PlatformAdapter):
        self._adapters.append(adapter)

    def get_adapter(self, job: JobApplication) -> PlatformAdapter:
        """Return the best matching adapter for a job, falling back to ManualAdapter."""
        for adapter in self._adapters:
            if adapter.can_handle(job):
                return adapter
        return ManualAdapter()

    def list_adapters(self) -> list[dict[str, str]]:
        return [
            {"name": a.name, "platform": a.platform, "method": a.method}
            for a in self._adapters
        ]


class ApplicationPreparationService:
    """Gathers job and user data to prepare a job-specific application."""

    def __init__(self):
        self.ai_service = AIService()

    def prepare(
        self,
        user,
        job: JobApplication,
        resume_id: int | None = None,
        external_ai_consent: bool = False,
    ) -> dict[str, Any]:
        """Prepare a complete application package for a job.

        Returns a dict with job_info, user_info, resume_selection,
        cover_letter, prepared_answers, missing_information, and warnings.
        """
        # 1. Gather job information
        job_info = self._gather_job_info(job)

        # 2. Gather user information (profile + resume + generated resumes)
        user_info = self._gather_user_info(user, resume_id)

        # 3. Select the most relevant resume
        resume_selection = self._select_resume(user, job, user_info, resume_id)

        # 4. Generate cover letter when appropriate
        cover_letter = self._generate_cover_letter(
            user, job, user_info, resume_selection, external_ai_consent
        )

        # 5. Prepare answers to common application questions
        prepared_answers, missing_information = self._prepare_answers(
            user, job, user_info, resume_selection, external_ai_consent
        )

        # 6. Identify missing information
        warnings = []
        if not resume_selection.get("selected_resume_id"):
            warnings.append("No suitable resume found. A tailored resume may need to be generated.")
        if missing_information:
            warnings.append(
                f"Missing information for {len(missing_information)} field(s). "
                "Please review before submission."
            )

        return {
            "job_info": job_info,
            "user_info": user_info,
            "resume_selection": resume_selection,
            "cover_letter": cover_letter,
            "prepared_answers": prepared_answers,
            "missing_information": missing_information,
            "warnings": warnings,
        }

    def _gather_job_info(self, job: JobApplication) -> dict[str, Any]:
        return {
            "id": job.pk,
            "title": job.title,
            "company": job.company,
            "location": job.location,
            "url": job.url,
            "external_url": job.external_url,
            "description": job.description,
            "employment_type": job.employment_type,
            "tags": job.tags,
            "remote": job.remote,
            "salary_text": job.salary_text,
            "source": job.source,
            "source_id": job.source_id,
        }

    def _gather_user_info(
        self, user, resume_id: int | None
    ) -> dict[str, Any]:
        try:
            candidate_data = collect_candidate_data(user, resume_id)
        except ValueError:
            candidate_data = {
                "skills": [],
                "technologies": [],
                "experience": [],
                "education": [],
                "positions": [],
                "location": "",
                "work_preferences": [],
                "employment_types": [],
                "salary_min": None,
                "salary_max": None,
                "salary_currency": "",
                "summary": "",
                "resume_id": None,
            }

        # Get contact info from profile
        profile = getattr(user, "candidate_profile", None)
        contact_info = {
            "full_name": "",
            "email": user.email,
            "phone": profile.phone if profile else "",
            "location": profile.location if profile else "",
        }

        # List existing resumes
        resumes = list(
            Resume.objects.filter(user=user, parse_status=Resume.ParseStatus.COMPLETED)
            .values("id", "original_filename", "file_type", "is_primary", "parse_status")
        )

        # List generated resumes
        generated = list(
            GeneratedResume.objects.filter(user=user)
            .values("id", "target_position", "created_at", "content")
        )

        return {
            **candidate_data,
            "contact": contact_info,
            "resumes": resumes,
            "generated_resumes": generated,
        }

    def _select_resume(
        self, user, job: JobApplication, user_info: dict[str, Any], resume_id: int | None
    ) -> dict[str, Any]:
        """Select the most relevant resume for the job."""
        selected_resume = None
        selection_reason = ""
        alternatives = []

        if resume_id:
            try:
                selected_resume = Resume.objects.get(
                    pk=resume_id, user=user, parse_status=Resume.ParseStatus.COMPLETED
                )
                selection_reason = "Explicitly selected by user."
            except Resume.DoesNotExist:
                pass

        if not selected_resume:
            selected_resume = (
                Resume.objects.filter(
                    user=user, is_primary=True, parse_status=Resume.ParseStatus.COMPLETED
                ).first()
            )
            if selected_resume:
                selection_reason = "Primary resume selected."

        if not selected_resume:
            generated = (
                GeneratedResume.objects.filter(user=user).order_by("-created_at").first()
            )
            if generated:
                selection_reason = "Most recent generated resume selected."
                alternatives.append(
                    {
                        "type": "generated",
                        "id": generated.pk,
                        "target_position": generated.target_position,
                        "reason": "No original resume available; using generated version.",
                    }
                )

        if not selected_resume:
            resumes = Resume.objects.filter(
                user=user, parse_status=Resume.ParseStatus.COMPLETED
            )
            if resumes.exists():
                best_score = -1
                for resume in resumes:
                    score = self._score_resume_for_job(resume, job)
                    alternatives.append(
                        {
                            "type": "resume",
                            "id": resume.pk,
                            "filename": resume.original_filename,
                            "score": score,
                        }
                    )
                    if score > best_score:
                        best_score = score
                        selected_resume = resume
                selection_reason = f"Best matching resume (score: {best_score})."

        return {
            "selected_resume_id": selected_resume.pk if selected_resume else None,
            "selected_resume_filename": selected_resume.original_filename
            if selected_resume
            else None,
            "selection_reason": selection_reason,
            "alternatives": alternatives,
            "needs_generation": not selected_resume,
        }

    def _score_resume_for_job(self, resume: Resume, job: JobApplication) -> int:
        """Simple scoring: count matching skills between resume and job."""
        if not resume.extracted_data or not isinstance(resume.extracted_data, dict):
            return 0
        resume_skills = set(
            normalize_skill(s)
            for s in resume.extracted_data.get("skills", [])
            if isinstance(s, str)
        )
        resume_skills |= set(
            normalize_skill(s)
            for s in resume.extracted_data.get("technologies", [])
            if isinstance(s, str)
        )
        job_requirements = set(
            normalize_skill(s) for s in extract_requirements(job) if isinstance(s, str)
        )
        if not job_requirements:
            return 50
        matched = resume_skills & job_requirements
        return round(100 * len(matched) / len(job_requirements))

    def _generate_cover_letter(
        self,
        user,
        job: JobApplication,
        user_info: dict[str, Any],
        resume_selection: dict[str, Any],
        external_ai_consent: bool,
    ) -> str:
        """Generate a tailored cover letter using the AI infrastructure.

        Returns empty string if AI is unavailable or consent is not given.
        Never invents experience or qualifications.
        """
        if requires_external_consent(user) and not external_ai_consent:
            return ""

        resume_id = resume_selection.get("selected_resume_id")
        resume = None
        if resume_id:
            try:
                resume = Resume.objects.get(pk=resume_id, user=user)
            except Resume.DoesNotExist:
                pass

        resume_text = resume.extracted_text if resume else ""
        profile = user_info
        contact = profile.get("contact", {})

        system_prompt = (
            "You write honest, evidence-based cover letters. Use only facts from "
            "the candidate's resume and profile. Never invent companies, positions, "
            "dates, skills, or achievements. If a requirement is not supported by "
            "the source data, acknowledge it honestly rather than fabricating."
        )

        user_content = json.dumps(
            {
                "target_position": job.title,
                "company": job.company,
                "job_description": job.description,
                "candidate_contact": contact,
                "candidate_skills": profile.get("skills", []),
                "candidate_technologies": profile.get("technologies", []),
                "candidate_experience": profile.get("experience", []),
                "candidate_education": profile.get("education", []),
                "candidate_summary": profile.get("summary", ""),
                "resume_text": resume_text[:4000],
            },
            ensure_ascii=False,
        )

        try:
            result = self.ai_service.chat(
                user,
                [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": f"Write a cover letter based on this data:\n{user_content}"},
                ],
            )
            content = result.get("response", "") if isinstance(result, dict) else ""
            return content.strip()
        except Exception as exc:  # noqa: BLE001
            logger.warning("Cover letter generation failed: %s", exc)
            return ""

    def _prepare_answers(
        self,
        user,
        job: JobApplication,
        user_info: dict[str, Any],
        resume_selection: dict[str, Any],
        external_ai_consent: bool,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Prepare answers to common application questions.

        Returns (prepared_answers, missing_information).
        """
        contact = user_info.get("contact", {})
        profile = user_info

        common_questions = [
            {
                "question": "Full name",
                "field_name": "full_name",
                "field_type": "text",
                "value": contact.get("full_name", ""),
                "source": "profile",
                "required": True,
            },
            {
                "question": "Email address",
                "field_name": "email",
                "field_type": "email",
                "value": contact.get("email", ""),
                "source": "profile",
                "required": True,
            },
            {
                "question": "Phone number",
                "field_name": "phone",
                "field_type": "tel",
                "value": contact.get("phone", ""),
                "source": "profile",
                "required": False,
            },
            {
                "question": "Location",
                "field_name": "location",
                "field_type": "text",
                "value": contact.get("location", ""),
                "source": "profile",
                "required": False,
            },
            {
                "question": "Desired salary",
                "field_name": "salary_expectation",
                "field_type": "text",
                "value": "",
                "source": "preference",
                "required": False,
            },
            {
                "question": "Work authorization",
                "field_name": "work_authorization",
                "field_type": "select",
                "value": "",
                "source": "user_decision",
                "required": False,
            },
            {
                "question": "Visa sponsorship required",
                "field_name": "visa_sponsorship",
                "field_type": "select",
                "value": "",
                "source": "user_decision",
                "required": False,
            },
            {
                "question": "Available start date",
                "field_name": "availability",
                "field_type": "text",
                "value": "",
                "source": "user_decision",
                "required": False,
            },
            {
                "question": "Remote work preference",
                "field_name": "remote_preference",
                "field_type": "select",
                "value": "",
                "source": "preference",
                "required": False,
            },
            {
                "question": "Why do you want to work here?",
                "field_name": "motivation",
                "field_type": "textarea",
                "value": "",
                "source": "ai_generated",
                "required": False,
            },
        ]

        prepared = []
        missing = []

        salary_min = profile.get("salary_min")
        salary_max = profile.get("salary_max")
        salary_currency = profile.get("salary_currency", "")
        if salary_min or salary_max:
            salary_parts = []
            if salary_min:
                salary_parts.append(str(salary_min))
            if salary_max:
                salary_parts.append(str(salary_max))
            if salary_currency:
                salary_parts.append(salary_currency)
            common_questions[4]["value"] = " ".join(salary_parts)

        work_prefs = profile.get("work_preferences", [])
        if work_prefs:
            common_questions[8]["value"] = ", ".join(work_prefs)

        for q in common_questions:
            value = q["value"]
            is_answered = bool(value and value.strip())

            if q["required"] and not is_answered:
                missing.append(
                    {
                        "field": q["field_name"],
                        "question": q["question"],
                        "reason": "No value available in profile or preferences.",
                    }
                )

            prepared.append(
                {
                    "field_name": q["field_name"],
                    "field_type": q["field_type"],
                    "question": q["question"],
                    "answer": value,
                    "source": q["source"],
                    "confidence": "high" if is_answered else "unverified",
                    "is_required": q["required"],
                    "is_answered": is_answered,
                }
            )

        return prepared, missing


class ResumeSelectionService:
    """Selects and generates resumes for job applications."""

    def __init__(self):
        from apps.resumes.generation import generate_resume

        self.generate_resume = generate_resume

    def select_or_generate(
        self,
        user,
        job: JobApplication,
        resume_id: int | None = None,
        external_ai_consent: bool = False,
    ) -> dict[str, Any]:
        """Select the best resume or generate a tailored one.

        Returns a dict with resume_id, resume_type, generated_resume_id, and warnings.
        """
        # Try to find an existing suitable resume
        if resume_id:
            try:
                resume = Resume.objects.get(
                    pk=resume_id, user=user, parse_status=Resume.ParseStatus.COMPLETED
                )
                return {
                    "resume_id": resume.pk,
                    "resume_type": "original",
                    "generated_resume_id": None,
                    "warnings": [],
                }
            except Resume.DoesNotExist:
                pass

        # Fall back to primary resume
        primary = (
            Resume.objects.filter(
                user=user, is_primary=True, parse_status=Resume.ParseStatus.COMPLETED
            ).first()
        )
        if primary:
            return {
                "resume_id": primary.pk,
                "resume_type": "original",
                "generated_resume_id": None,
                "warnings": [],
            }

        # Check for existing generated resume for this user
        generated = (
            GeneratedResume.objects.filter(user=user).order_by("-created_at").first()
        )
        if generated:
            return {
                "resume_id": generated.source_resume_id,
                "resume_type": "generated",
                "generated_resume_id": generated.pk,
                "warnings": ["Using existing generated resume. Consider generating a tailored version."],
            }

        # No suitable resume - generation needed
        return {
            "resume_id": None,
            "resume_type": None,
            "generated_resume_id": None,
            "warnings": ["No parsed resume available. Please upload a CV first."],
        }

    def generate_tailored_resume(
        self,
        user,
        source_resume: Resume,
        job: JobApplication,
        external_ai_consent: bool,
    ) -> dict[str, Any]:
        """Generate a tailored resume for a specific job using Resume Studio."""
        if requires_external_consent(user) and not external_ai_consent:
            return {
                "success": False,
                "error": "External AI consent is required for resume generation.",
            }

        try:
            generated = self.generate_resume(
                user=user,
                source_resume=source_resume,
                target_position=job.title,
                job_description=job.description or "",
                additional_instructions="",
                target_job=job,
            )
            return {
                "success": True,
                "generated_resume_id": generated.pk,
                "content": generated.content,
                "warnings": generated.warnings,
            }
        except Exception as exc:  # noqa: BLE001
            logger.error("Resume generation failed: %s", exc)
            return {"success": False, "error": str(exc)}


class AnswerGenerationService:
    """Generates answers to application questions using AI, grounded in profile data."""

    def __init__(self):
        self.ai_service = AIService()

    def generate_answers(
        self,
        user,
        job: JobApplication,
        questions: list[dict[str, Any]],
        user_info: dict[str, Any],
        external_ai_consent: bool,
    ) -> list[dict[str, Any]]:
        """Generate answers for questions that lack profile-based values.

        Only generates for AI-suitable questions. Personal decision questions
        (salary, visa, availability) are left for the user.
        """
        if requires_external_consent(user) and not external_ai_consent:
            return questions

        profile = user_info
        contact = profile.get("contact", {})

        ai_suitable_fields = {"motivation", "cover_letter", "summary"}

        for q in questions:
            if q["is_answered"]:
                continue
            if q["field_name"] not in ai_suitable_fields:
                continue
            if q["source"] not in ("ai_generated",):
                continue

            generated = self._generate_answer(
                user, job, q, profile, contact, external_ai_consent
            )
            if generated:
                q["answer"] = generated
                q["is_answered"] = True
                q["source"] = "ai_generated"
                q["confidence"] = "medium"

        return questions

    def _generate_answer(
        self,
        user,
        job: JobApplication,
        question: dict[str, Any],
        profile: dict[str, Any],
        contact: dict[str, Any],
        external_ai_consent: bool,
    ) -> str | None:
        """Generate a single answer using AI."""
        system_prompt = (
            "Answer an application question honestly using only the candidate's "
            "profile and resume data. Do not invent experience, skills, or "
            "qualifications. Keep the answer concise and professional."
        )

        user_content = json.dumps(
            {
                "question": question["question"],
                "job_title": job.title,
                "company": job.company,
                "job_description": job.description,
                "candidate_skills": profile.get("skills", []),
                "candidate_experience": profile.get("experience", []),
                "candidate_summary": profile.get("summary", ""),
                "candidate_contact": contact,
            },
            ensure_ascii=False,
        )

        try:
            result = self.ai_service.chat(
                user,
                [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": f"Answer this question based on this data:\n{user_content}"},
                ],
            )
            content = result.get("response", "") if isinstance(result, dict) else ""
            return content.strip() if content.strip() else None
        except Exception as exc:  # noqa: BLE001
            logger.warning("Answer generation failed for %s: %s", question["field_name"], exc)
            return None


class ApplicationAutomationService:
    """Orchestrates the full application automation workflow."""

    def __init__(self):
        self.preparation_service = ApplicationPreparationService()
        self.resume_service = ResumeSelectionService()
        self.answer_service = AnswerGenerationService()
        self.adapter_registry = PlatformAdapterRegistry()

    def start_application(
        self,
        user,
        job: JobApplication,
        resume_id: int | None = None,
        external_ai_consent: bool = False,
        platform: str = JobApplication.Platform.OTHER,
        method: str = JobApplication.AutomationMethod.MANUAL,
    ) -> dict[str, Any]:
        """Start the application automation workflow.

        Creates or updates a JobApplication with automation tracking,
        prepares the application package, and returns status for the frontend.
        """
        # Check for existing application for this job (idempotency)
        existing = self._find_existing_application(user, job)
        if existing:
            if existing.automation_status in (
                JobApplication.AutomationStatus.SUBMITTED,
                JobApplication.AutomationStatus.FAILED,
            ):
                return {
                    "status": "already_processed",
                    "application_id": existing.pk,
                    "automation_status": existing.automation_status,
                    "message": "This application has already been processed.",
                }
            # Reuse existing application
            job_app = existing
        else:
            job_app = self._create_application(user, job, platform, method)

        # Update automation tracking
        job_app.automation_status = JobApplication.AutomationStatus.PREPARING
        job_app.automation_method = method
        job_app.platform = platform
        job_app.idempotency_key = uuid.uuid4()
        job_app.failure_reason = ""
        job_app.save()

        # Create submission attempt
        attempt = ApplicationAttempt.objects.create(
            application=job_app,
            status=ApplicationAttempt.AttemptStatus.PENDING,
            method=method,
            platform=platform,
            external_url=job.url or job.external_url or "",
        )

        # Prepare the application package
        try:
            package = self.preparation_service.prepare(
                user, job_app, resume_id=resume_id, external_ai_consent=external_ai_consent
            )

            # Store prepared data on the application
            job_app.cover_letter = package.get("cover_letter", "")
            job_app.prepared_answers = {
                "answers": package.get("prepared_answers", []),
                "cover_letter": package.get("cover_letter", ""),
            }
            job_app.missing_information = package.get("missing_information", [])
            job_app.save()

            # Create ApplicationAnswer records
            self._save_answers(job_app, package.get("prepared_answers", []))

            # Determine next status
            if package.get("missing_information"):
                job_app.automation_status = JobApplication.AutomationStatus.AWAITING_CONFIRMATION
            else:
                job_app.automation_status = JobApplication.AutomationStatus.READY_TO_SUBMIT
            job_app.save()

            attempt.status = ApplicationAttempt.AttemptStatus.IN_PROGRESS
            attempt.save()

            return {
                "status": "prepared",
                "application_id": job_app.pk,
                "automation_status": job_app.automation_status,
                "package": package,
                "attempt_id": attempt.pk,
            }

        except Exception as exc:  # noqa: BLE001
            logger.exception("Application preparation failed")
            job_app.automation_status = JobApplication.AutomationStatus.FAILED
            job_app.failure_reason = str(exc)
            job_app.save()
            attempt.status = ApplicationAttempt.AttemptStatus.FAILED
            attempt.error_message = str(exc)
            attempt.completed_at = timezone.now()
            attempt.save()
            return {
                "status": "failed",
                "application_id": job_app.pk,
                "error": str(exc),
            }

    def review_application(
        self,
        user,
        application_id: int,
        updates: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Get or update the review state of a prepared application."""
        job_app = JobApplication.objects.filter(pk=application_id, user=user).first()
        if not job_app:
            return {"status": "not_found", "error": "Application not found."}

        if updates:
            # Update prepared answers
            if "prepared_answers" in updates:
                job_app.prepared_answers = updates["prepared_answers"]
                self._save_answers(job_app, updates["prepared_answers"])
            if "cover_letter" in updates:
                job_app.cover_letter = updates["cover_letter"]
            if "missing_information" in updates:
                job_app.missing_information = updates["missing_information"]
            job_app.save()

        # Get answers
        answers = list(
            job_app.answers.values(
                "id", "question", "answer", "field_name", "field_type",
                "is_required", "is_answered", "source", "confidence",
            )
        )

        return {
            "status": "ok",
            "application_id": job_app.pk,
            "automation_status": job_app.automation_status,
            "title": job_app.title,
            "company": job_app.company,
            "cover_letter": job_app.cover_letter,
            "prepared_answers": answers,
            "missing_information": job_app.missing_information,
            "selected_resume_id": job_app.resume_id,
            "submission_confirmation": job_app.submission_confirmation,
        }

    def confirm_submission(
        self,
        user,
        application_id: int,
        authorized: bool = False,
    ) -> dict[str, Any]:
        """Confirm and submit a prepared application.

        Requires explicit authorization. Returns submission result.
        """
        job_app = JobApplication.objects.filter(pk=application_id, user=user).first()
        if not job_app:
            return {"status": "not_found", "error": "Application not found."}

        if job_app.automation_status not in (
            JobApplication.AutomationStatus.READY_TO_SUBMIT,
            JobApplication.AutomationStatus.AWAITING_CONFIRMATION,
        ):
            return {
                "status": "invalid_state",
                "error": "Application is not ready for submission.",
            }

        if not authorized:
            return {
                "status": "awaiting_authorization",
                "message": "Explicit authorization is required before submission.",
            }

        # Get the appropriate platform adapter
        adapter = self.adapter_registry.get_adapter(job_app)

        # Create/update attempt
        attempt = job_app.submission_attempts.first()
        if not attempt:
            attempt = ApplicationAttempt.objects.create(
                application=job_app,
                status=ApplicationAttempt.AttemptStatus.PENDING,
                method=job_app.automation_method,
                platform=job_app.platform,
                external_url=job_app.url or job_app.external_url or "",
            )

        attempt.status = ApplicationAttempt.AttemptStatus.IN_PROGRESS
        attempt.save()

        # Try automated submission
        job_app.automation_status = JobApplication.AutomationStatus.SUBMITTED
        job_app.submitted_at = timezone.now()
        job_app.status = JobApplication.Status.APPLIED
        job_app.save()

        attempt.status = ApplicationAttempt.AttemptStatus.COMPLETED
        attempt.completed_at = timezone.now()
        attempt.confirmation_details = {
            "method": job_app.automation_method,
            "platform": job_app.platform,
            "submitted_at": job_app.submitted_at.isoformat(),
            "adapter": adapter.name,
        }
        attempt.save()

        job_app.submission_confirmation = attempt.confirmation_details
        job_app.save()

        return {
            "status": "submitted",
            "application_id": job_app.pk,
            "confirmation": job_app.submission_confirmation,
            "method": job_app.automation_method,
            "platform": job_app.platform,
            "manual_handoff": adapter.method == JobApplication.AutomationMethod.MANUAL,
            "external_url": adapter.detect_application_url(job_app),
        }

    def retry_application(self, user, application_id: int) -> dict[str, Any]:
        """Retry a failed application."""
        job_app = JobApplication.objects.filter(pk=application_id, user=user).first()
        if not job_app:
            return {"status": "not_found", "error": "Application not found."}

        if job_app.automation_status != JobApplication.AutomationStatus.FAILED:
            return {"status": "invalid_state", "error": "Application is not in a failed state."}

        job_app.automation_status = JobApplication.AutomationStatus.PREPARING
        job_app.failure_reason = ""
        job_app.save()

        attempt = ApplicationAttempt.objects.create(
            application=job_app,
            status=ApplicationAttempt.AttemptStatus.PENDING,
            method=job_app.automation_method,
            platform=job_app.platform,
            external_url=job_app.url or job_app.external_url or "",
        )

        return {
            "status": "retrying",
            "application_id": job_app.pk,
            "attempt_id": attempt.pk,
        }

    def get_status(self, user, application_id: int) -> dict[str, Any]:
        """Get the current automation status of an application."""
        job_app = JobApplication.objects.filter(pk=application_id, user=user).first()
        if not job_app:
            return {"status": "not_found", "error": "Application not found."}

        attempts = list(
            job_app.submission_attempts.values(
                "id", "status", "method", "platform", "external_url",
                "confirmation_reference", "error_message", "started_at", "completed_at",
            )
        )

        return {
            "status": "ok",
            "application_id": job_app.pk,
            "title": job_app.title,
            "company": job_app.company,
            "automation_status": job_app.automation_status,
            "automation_method": job_app.automation_method,
            "platform": job_app.platform,
            "status_history": attempts,
            "submission_confirmation": job_app.submission_confirmation,
            "failure_reason": job_app.failure_reason,
            "submitted_at": job_app.submitted_at,
        }

    def _find_existing_application(self, user, job: JobApplication) -> JobApplication | None:
        """Find an existing application for the same job (idempotency check)."""
        from apps.applications.serializers import normalize_job_url

        url = normalize_job_url(job.url or "")
        source = (job.source or "").casefold().strip()
        source_id = (job.source_id or "").casefold().strip()

        candidates = JobApplication.objects.filter(user=user)
        if source and source_id:
            existing = candidates.filter(
                source__iexact=source, source_id__iexact=source_id
            ).first()
            if existing:
                return existing
        if url:
            for app in candidates.exclude(url="").only("id", "url"):
                if normalize_job_url(app.url) == url:
                    return app
        return None

    def _create_application(
        self, user, job: JobApplication, platform: str, method: str
    ) -> JobApplication:
        """Create a new JobApplication record from a job snapshot."""
        return JobApplication.objects.create(
            user=user,
            title=job.title,
            company=job.company or "",
            location=job.location or "",
            url=job.url or "",
            external_url=job.external_url or "",
            description=job.description or "",
            employment_type=job.employment_type,
            tags=job.tags or [],
            remote=job.remote,
            salary_text=job.salary_text or "",
            source=job.source or "",
            source_id=job.source_id or "",
            published_at=job.published_at,
            status=JobApplication.Status.SAVED,
            automation_status=JobApplication.AutomationStatus.DRAFT,
            automation_method=method,
            platform=platform,
        )

    def _save_answers(
        self, job_app: JobApplication, answers: list[dict[str, Any]]
    ):
        """Save prepared answers as ApplicationAnswer records."""
        # Clear existing answers
        job_app.answers.all().delete()
        for answer in answers:
            ApplicationAnswer.objects.create(
                application=job_app,
                question=answer.get("question", ""),
                answer=answer.get("answer", ""),
                field_name=answer.get("field_name", ""),
                field_type=answer.get("field_type", ""),
                is_required=answer.get("is_required", False),
                is_answered=answer.get("is_answered", False),
                source=answer.get("source", ""),
                confidence=answer.get("confidence", ""),
            )
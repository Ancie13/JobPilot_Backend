import asyncio
from unittest.mock import patch

import httpx
from django.test import SimpleTestCase
from rest_framework.test import APIClient

from apps.jobs.experience import (
    INTERNSHIP, JUNIOR, LEAD_MANAGER, MID_LEVEL, SENIOR, UNKNOWN,
    classify_experience_level, matches_experience_levels,
)
from apps.jobs.serializers import JobSerializer

from parsers.arbeitnow import parse_arbeitnow_job
from parsers.remotive import parse_remotive_job
from parsers.jobicy import parse_jobicy_job
from parsers.adzuna import parse_adzuna_job
from services.job_search import JobSearchService
from sources.arbeitnow import ARBEITNOW_API_URL, ArbeitnowSource
from sources import remotive as remotive_module
from sources.remotive import REMOTIVE_API_URL, RemotiveSource
from sources.jobicy import JOBICY_API_URL, JobicySource
from sources.adzuna import ADZUNA_API_ROOT, AdzunaSource


class FakeArbeitnow:
    def __init__(self, pages):
        self.pages = pages
        self.requested = []

    async def fetch_page(self, page=1):
        self.requested.append(page)
        return self.pages[page]

    async def aclose(self):
        pass


class FakeJobicy:
    def __init__(self, jobs=None, error=None):
        self.jobs = jobs or []
        self.error = error
        self.pages = []

    async def fetch_jobs(self, max_pages=1):
        self.pages.append(max_pages)
        if self.error:
            raise self.error
        return self.jobs

    async def aclose(self):
        pass


class FakeAdzuna(FakeJobicy):
    async def fetch_jobs(self, keywords=(), max_pages=1):
        self.pages.append(max_pages)
        if self.error:
            raise self.error
        return self.jobs


class FakeRemotive:
    def __init__(self, jobs=None, error=None):
        self.jobs = jobs or []
        self.error = error

    async def fetch_jobs(self):
        if self.error:
            raise self.error
        return self.jobs

    async def aclose(self):
        pass


class ExperienceLevelClassificationTests(SimpleTestCase):
    def test_common_title_variations_are_mutually_exclusive(self):
        examples = {
            "Intern": INTERNSHIP, "Summer Internship": INTERNSHIP, "QA Trainee": INTERNSHIP,
            "Jr. Backend Developer": JUNIOR, "Junior Engineer": JUNIOR,
            "Entry-level Designer": JUNIOR, "Graduate Software Engineer": JUNIOR,
            "Mid-level Python Developer": MID_LEVEL, "Intermediate Analyst": MID_LEVEL,
            "Sr. Frontend Developer": SENIOR, "Experienced Accountant": SENIOR,
            "Senior Backend Developer": SENIOR, "Team Lead, Data": LEAD_MANAGER,
            "Engineering Manager": LEAD_MANAGER, "Head of Product": LEAD_MANAGER,
            "Senior Engineering Manager": LEAD_MANAGER,
        }
        for title, expected in examples.items():
            with self.subTest(title=title):
                self.assertEqual(classify_experience_level({"title": title}), expected)

    def test_description_is_only_used_for_explicit_role_level(self):
        self.assertEqual(classify_experience_level({"title": "Software Engineer", "description": "Work with senior developers."}), UNKNOWN)
        self.assertEqual(classify_experience_level({"title": "Software Engineer", "description": "This role is a mid-level position."}), MID_LEVEL)

    def test_structured_level_is_used_when_title_is_uninformative(self):
        self.assertEqual(classify_experience_level({"title": "Software Engineer", "experience_level": "Junior"}), JUNIOR)

    def test_multi_select_uses_exact_membership_and_unknown_is_supported(self):
        mid = {"title": "Intermediate Engineer"}
        self.assertTrue(matches_experience_levels(mid, {MID_LEVEL, SENIOR}))
        self.assertFalse(matches_experience_levels({"title": "Senior Engineer"}, {MID_LEVEL}))
        self.assertFalse(matches_experience_levels({"title": "Lead Engineer"}, {MID_LEVEL, SENIOR}))
        self.assertTrue(matches_experience_levels({"title": "Software Engineer"}, {UNKNOWN}))

    def test_search_serializer_exposes_canonical_experience_level(self):
        job = {
            "source": "test", "source_id": "123", "title": "Senior Engineer",
            "company": "Example", "location": None, "url": "https://example.com/job",
            "description": "Work with junior colleagues", "published_at": None,
            "remote": None, "employment_type": None, "tags": [], "salary_text": None,
        }
        self.assertEqual(JobSerializer(job).data["experience_level"], SENIOR)


class JobParsingTests(SimpleTestCase):
    def test_arbeitnow_malformed_and_missing_optional_fields(self):
        self.assertIsNone(parse_arbeitnow_job({"slug": "invalid", "title": "No URL"}))
        job = parse_arbeitnow_job(
            {"slug": "minimal", "title": "Backend Engineer", "url": "https://example.com/job"}
        )
        self.assertIsNotNone(job)
        self.assertEqual(job.description, "")
        self.assertIsNone(job.company)
        self.assertEqual(job.tags, [])

    def test_jobicy_and_adzuna_parsers_keep_provider_fields(self):
        jobicy = parse_jobicy_job({"id": 321, "jobTitle": "Remote Engineer", "companyName": "Acme", "jobGeo": "Europe", "jobIndustry": ["Engineering"], "jobType": ["Full-time"], "pubDate": "2026-11-10T10:00:00Z", "url": "https://jobicy.test/321", "jobDescription": "<p>Build services</p>"})
        adzuna = parse_adzuna_job({"id": "abc", "_country": "gb", "title": "Analyst", "company": {"display_name": "Example"}, "location": {"display_name": "London"}, "redirect_url": "https://adzuna.test/abc", "description": "Analyze data", "created": "2026-11-10T10:00:00Z", "contract_type": "permanent", "category": {"label": "IT"}})
        self.assertEqual((jobicy.source, jobicy.source_id, jobicy.remote), ("jobicy", "321", True))
        self.assertEqual((adzuna.source, adzuna.source_id, adzuna.company), ("adzuna", "gb:abc", "Example"))

    def test_remotive_parses_html_and_source_fields(self):
        job = parse_remotive_job(
            {
                "id": 234,
                "url": "https://remotive.com/remote-jobs/python/234",
                "title": "Python Engineer",
                "company_name": "Example Co",
                "category": "Software Development",
                "job_type": "full_time",
                "publication_date": "2026-11-01T10:00:00",
                "candidate_required_location": "Worldwide",
                "salary": "$100k",
                "description": "<p>Build <strong>Python</strong> APIs &amp; services.</p><ul><li>Own delivery</li></ul>",
            }
        )
        self.assertIsNotNone(job)
        self.assertEqual(job.source_id, "234")
        self.assertEqual(job.description, "Build Python APIs & services.\nOwn delivery")
        self.assertEqual(job.salary_text, "$100k")


class JobSearchServiceTests(SimpleTestCase):
    def test_unfiltered_search_fetches_multiple_pages_from_enabled_sources(self):
        arbeitnow = FakeArbeitnow({
            1: {"data": [{"slug": "a1", "title": "Role 1", "url": "https://a.test/1"}], "links": {"next": "page-2"}},
            2: {"data": [{"slug": "a2", "title": "Role 2", "url": "https://a.test/2"}], "links": {"next": "page-3"}},
            3: {"data": [{"slug": "a3", "title": "Role 3", "url": "https://a.test/3"}], "links": {"next": None}},
        })
        jobicy = FakeJobicy([
            {"id": 4, "jobTitle": "Remote Engineer", "url": "https://jobicy.test/4", "companyName": "Acme", "jobDescription": "Build APIs", "pubDate": "2026-11-10T12:00:00Z"},
        ])
        jobs = asyncio.run(JobSearchService(source=arbeitnow, remotive_source=FakeRemotive(), jobicy_source=jobicy, adzuna_source=FakeAdzuna()).search(max_pages=3))
        self.assertEqual(len(jobs), 4)
        self.assertEqual(arbeitnow.requested, [1, 2, 3])
        self.assertEqual(jobicy.pages, [3])

    def test_cross_source_canonical_url_and_near_identical_postings_deduplicate(self):
        ar = FakeArbeitnow({1: {"data": [{"slug": "x", "title": "Senior Python Engineer", "company_name": "Acme", "location": "Prague", "url": "https://www.example.test/jobs/role?utm_source=board", "description": "Build reliable Python services for our team."}], "links": {"next": None}}})
        rem = FakeRemotive([{"id": 99, "title": "Senior Python Engineer", "company_name": "Acme", "candidate_required_location": "Prague", "url": "https://example.test/jobs/role", "description": "Build reliable Python services for our team."}])
        jobs = asyncio.run(JobSearchService(source=ar, remotive_source=rem, jobicy_source=FakeJobicy(), adzuna_source=FakeAdzuna()).search())
        self.assertEqual(len(jobs), 1)

    def test_same_company_different_vacancies_are_not_merged(self):
        ar = FakeArbeitnow({1: {"data": [
            {"slug": "python", "title": "Python Engineer", "company_name": "Acme", "location": "Prague", "url": "https://example.test/python", "description": "Build Python services."},
            {"slug": "data", "title": "Data Engineer", "company_name": "Acme", "location": "Prague", "url": "https://example.test/data", "description": "Build data pipelines."},
        ], "links": {"next": None}}})
        jobs = asyncio.run(JobSearchService(source=ar, remotive_source=FakeRemotive(), jobicy_source=FakeJobicy(), adzuna_source=FakeAdzuna()).search())
        self.assertEqual(len(jobs), 2)

    def test_result_limit_and_partial_failures(self):
        ar = FakeArbeitnow({1: {"data": [{"slug": "safe", "title": "Role", "url": "https://example.test/role"}], "links": {"next": None}}})
        with self.assertLogs("services.job_search", level="ERROR"):
            service = JobSearchService(source=ar, remotive_source=FakeRemotive(error=RuntimeError("offline")), jobicy_source=FakeJobicy(error=RuntimeError("offline")), adzuna_source=FakeAdzuna(error=RuntimeError("offline")), result_limit=1)
            jobs = asyncio.run(service.search())
        self.assertEqual(len(jobs), 1)
        self.assertCountEqual(service.provider_failures, ["remotive", "jobicy", "adzuna"])

    def test_search_filters_multiple_pages_and_deduplicates(self):
        source = FakeArbeitnow(
            {
                1: {
                    "data": [
                        {"slug": "one", "title": "Python Engineer", "url": "https://example.com/1"},
                        {"slug": "two", "title": "Designer", "url": "https://example.com/2"},
                    ],
                    "links": {"next": "page 2"},
                },
                2: {
                    "data": [
                        {"slug": "one", "title": "Python Engineer", "url": "https://example.com/1"},
                        {"slug": "three", "title": "Data Engineer", "url": "https://example.com/3"},
                    ],
                    "links": {"next": None},
                },
            }
        )
        jobs = asyncio.run(
            JobSearchService(source=source, remotive_source=FakeRemotive(), jobicy_source=FakeJobicy(), adzuna_source=FakeAdzuna()).search(
                keywords=["python", "data"], max_pages=3
            )
        )
        self.assertEqual([job.source_id for job in jobs], ["one", "three"])
        self.assertEqual(source.requested, [1, 2])

    def test_search_combines_sources_and_deduplicates_cross_source(self):
        source = FakeArbeitnow(
            {
                1: {
                    "data": [
                        {
                            "slug": "same-role",
                            "title": "Python Engineer",
                            "company_name": "Example Co",
                            "location": "Worldwide",
                            "url": "https://example.com/arbeitnow",
                            "description": "Build robust Python software for our engineering team.",
                            "created_at": 1794302400,
                        }
                    ],
                    "links": {"next": None},
                }
            }
        )
        remotive = FakeRemotive(
            [
                {
                    "id": 2,
                    "title": "Python Engineer",
                    "company_name": "Example Co",
                    "candidate_required_location": "Worldwide",
                    "url": "https://remotive.com/remote-jobs/2",
                    "description": "Build robust Python software for our engineering team.",
                    "publication_date": "2026-11-10T12:00:00Z",
                },
                {
                    "id": 3,
                    "title": "Data Analyst",
                    "company_name": "Other Co",
                    "candidate_required_location": "Worldwide",
                    "url": "https://remotive.com/remote-jobs/3",
                    "description": "Python and SQL",
                },
            ]
        )
        jobs = asyncio.run(
            JobSearchService(source=source, remotive_source=remotive, jobicy_source=FakeJobicy(), adzuna_source=FakeAdzuna()).search(keywords=["python"])
        )
        self.assertEqual([(job.source, job.source_id) for job in jobs], [("arbeitnow", "same-role"), ("remotive", "3")])

    def test_each_source_failure_isolated(self):
        offline = FakeArbeitnow({1: {}})
        offline.fetch_page = lambda page=1: _raise_offline()

        async def run():
            service = JobSearchService(
                source=offline,
                remotive_source=FakeRemotive(
                    [{"id": 7, "title": "Designer", "url": "https://remotive.com/jobs/7"}]
                ),
                jobicy_source=FakeJobicy(), adzuna_source=FakeAdzuna(),
            )
            return await service.search()

        with self.assertLogs("services.job_search", level="ERROR"):
            jobs = asyncio.run(run())
        self.assertEqual([(job.source, job.source_id) for job in jobs], [("remotive", "7")])

    def test_remotive_failure_keeps_arbeitnow_results(self):
        source = FakeArbeitnow(
            {
                1: {
                    "data": [
                        {"slug": "safe", "title": "Backend Engineer", "url": "https://example.com/safe"}
                    ],
                    "links": {"next": None},
                }
            }
        )
        with self.assertLogs("services.job_search", level="ERROR"):
            jobs = asyncio.run(
                JobSearchService(
                    source=source,
                    remotive_source=FakeRemotive(error=RuntimeError("offline")),
                    jobicy_source=FakeJobicy(), adzuna_source=FakeAdzuna(),
                ).search()
            )
        self.assertEqual([(job.source, job.source_id) for job in jobs], [("arbeitnow", "safe")])

    def test_api_keeps_existing_search_path_and_response_fields(self):
        calls = []

        class StubService:
            async def search(self, **kwargs):
                calls.append(kwargs)
                return [
                    parse_arbeitnow_job(
                        {"slug": "job-1", "title": "Python Developer", "url": "https://example.com/job-1"}
                    )
                ]

            async def aclose(self):
                return None

        client = APIClient()
        with patch("apps.jobs.views.JobSearchService", StubService):
            response = client.get("/jobs/search?keywords=python&keywords=developer&max_pages=2")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(calls, [{"keywords": ["python", "developer"], "max_pages": 2}])
        self.assertEqual(list(response.data[0]), [
            "source", "source_id", "title", "company", "location", "url", "description",
            "published_at", "remote", "employment_type", "tags", "salary_text", "experience_level",
        ])

    def test_api_uses_configured_default_pages_and_exposes_partial_provider_warning(self):
        calls=[]
        class StubService:
            provider_failures=["adzuna"]
            successful_providers=3
            async def search(self, **kwargs):
                calls.append(kwargs)
                return []
            async def aclose(self):
                pass
        from django.test import override_settings
        with override_settings(JOB_SEARCH_DEFAULT_MAX_PAGES=4, JOB_SEARCH_CACHE_TTL=0):
            with patch("apps.jobs.views.JobSearchService", StubService):
                response=APIClient().get("/jobs/search?keywords=default-pages-test-unique")
        self.assertEqual(response.status_code,200)
        self.assertEqual(calls,[{"keywords":["default-pages-test-unique"],"max_pages":4}])
        self.assertEqual(response["X-Job-Search-Warnings"],"adzuna")

    def test_api_returns_clear_error_when_every_enabled_provider_fails(self):
        class StubService:
            provider_failures=["arbeitnow","remotive","jobicy"]
            successful_providers=0
            async def search(self, **kwargs):
                return []
            async def aclose(self):
                pass
        from django.test import override_settings
        with override_settings(JOB_SEARCH_CACHE_TTL=0):
            with patch("apps.jobs.views.JobSearchService", StubService):
                response=APIClient().get("/jobs/search?keywords=all-providers-down-test-unique")
        self.assertEqual(response.status_code,503)
        self.assertIn("temporarily unavailable",response.data["detail"])

    def test_working_health_route(self):
        response = APIClient().get("/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, {"status": "ok"})


class SourceAdapterTests(SimpleTestCase):
    def test_jobicy_follows_opaque_cursor(self):
        requests=[]
        def handler(request):
            requests.append(request)
            if len(requests) == 1:
                return httpx.Response(200, json={"jobs": [{"id": 1}], "nextCursor": "cursor/opaque", "hasMore": True})
            return httpx.Response(200, json={"jobs": [{"id": 2}], "nextCursor": None, "hasMore": False})
        async def run():
            client=httpx.AsyncClient(transport=httpx.MockTransport(handler))
            source=JobicySource(client)
            result=await source.fetch_jobs(max_pages=3)
            await client.aclose()
            return result
        self.assertEqual([job["id"] for job in asyncio.run(run())], [1,2])
        self.assertEqual(requests[0].url.params["count"], "100")
        self.assertEqual(requests[1].url.params["cursor"], "cursor/opaque")

    def test_adzuna_uses_paged_endpoint_and_server_credentials(self):
        from django.test import override_settings
        requests=[]
        def handler(request):
            requests.append(request)
            page=int(request.url.path.rsplit("/",1)[-1])
            return httpx.Response(200,json={"results":[{"id":page}]})
        async def run():
            client=httpx.AsyncClient(transport=httpx.MockTransport(handler))
            source=AdzunaSource(client)
            with override_settings(ADZUNA_APP_ID="app", ADZUNA_APP_KEY="secret", ADZUNA_COUNTRIES=["gb"], ADZUNA_PAGE_SIZE=1):
                result=await source.fetch_jobs(["python"],max_pages=2)
            await client.aclose()
            return result
        self.assertEqual([item["id"] for item in asyncio.run(run())],[1,2])
        self.assertTrue(requests[0].url.path.endswith("/gb/search/1"))
        self.assertEqual(requests[0].url.params["what"],"python")
        self.assertEqual(requests[0].url.params["app_key"],"secret")

    def test_arbeitnow_adapter_uses_public_paginated_endpoint(self):
        requests = []

        def handler(request):
            requests.append(request)
            return httpx.Response(200, json={"data": [], "links": {"next": None}})

        async def run():
            client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
            source = ArbeitnowSource(client)
            result = await source.fetch_page(2)
            await client.aclose()
            return result

        self.assertEqual(asyncio.run(run()), {"data": [], "links": {"next": None}})
        self.assertEqual(str(requests[0].url), f"{ARBEITNOW_API_URL}?page=2")

    def test_remotive_adapter_reads_jobs_envelope(self):
        requests = []

        def handler(request):
            requests.append(request)
            return httpx.Response(200, json={"job-count": 1, "jobs": [{"id": 8}]})

        async def run():
            with remotive_module._cache_lock:
                remotive_module._cached_jobs = None
                remotive_module._cached_at = 0
                remotive_module._in_flight = None
            client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
            source = RemotiveSource(client)
            result = await source.fetch_jobs()
            await client.aclose()
            return result

        self.assertEqual(asyncio.run(run()), [{"id": 8}])
        self.assertEqual(str(requests[0].url), REMOTIVE_API_URL)


async def _raise_offline():
    raise RuntimeError("offline")

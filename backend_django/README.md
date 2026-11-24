# JobPilot Django backend

This is the separate Django + Django REST Framework migration target. The existing FastAPI backend remains in `../backend` while the migration is reviewed.

## Local setup (PowerShell)

```powershell
cd backend_django
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python manage.py migrate
python manage.py runserver
```

Django loads `.env` from the backend project root (the same directory as `manage.py`) during settings initialization. Existing process environment variables take precedence over values in `.env`. For a fresh checkout, create `.env` once with `if (-not (Test-Path .env)) { Copy-Item .env.example .env }`, then edit it before starting Django. The defaults use SQLite and a development-only secret; set `DJANGO_SECRET_KEY` before using this outside local development. To use PostgreSQL, set `DB_ENGINE=postgresql` and the `DB_*` values shown in `.env.example`.

Run the Django tests with `python manage.py test`. To rerun the retained FastAPI tests, change to `../backend` and run `..\.venv\Scripts\python.exe -m pytest -q`.

## API

| Method | Path | Access | Purpose |
| --- | --- | --- | --- |
| GET | `/health` | Public | Health check |
| GET | `/jobs/search` | Public | Search Arbeitnow, Remotive, Jobicy, and optional Adzuna |
| GET | `/api/auth/csrf/` | Public | Set the CSRF cookie before an unsafe browser request |
| POST | `/api/auth/register/` | Public + CSRF | Register using email and password |
| POST | `/api/auth/login/` | Public + CSRF | Validate credentials and return an access token |
| POST | `/api/auth/refresh/` | Public + CSRF | Rotate refresh token and return a new access token |
| POST | `/api/auth/logout/` | Public + CSRF | Revoke refresh token and clear its cookie |
| GET | `/api/auth/me/` | Bearer access token | Return the current user's public identity |
| GET | `/api/auth/google/start/` | Public | Begin Google authorization-code login |
| GET | `/api/auth/google/callback/` | Google redirect | Validate Google response, link/create account, and set the standard refresh cookie |
| GET | `/api/profile/me/` | Bearer access token | Return the authenticated user's candidate profile, creating an empty one when needed |
| PUT, PATCH | `/api/profile/me/` | Bearer access token | Replace or partially update the authenticated user's candidate profile |
| POST | `/api/resumes/` | Bearer access token | Upload and parse a PDF or DOCX CV |
| GET | `/api/resumes/` | Bearer access token | List the authenticated user's CVs |
| GET, PATCH, DELETE | `/api/resumes/{id}/` | Bearer access token | Retrieve metadata and extracted data, correct parsed fields, or delete a CV |
| GET, PATCH | `/api/resumes/{id}/parsed/` | Bearer access token | Retrieve or correct extracted suggestions |
| POST | `/api/resumes/{id}/set-primary/` | Bearer access token | Select a primary CV |
| POST | `/api/resumes/{id}/parse/` | Bearer access token | Retry parsing a stored original |
| GET | `/api/resumes/{id}/download/` | Bearer access token | Download a private CV through the API |
| POST | `/api/resumes/{id}/apply-suggestions/` | Bearer access token | Explicitly apply selected suggestions to the user's profile |

Job search keeps the existing `/jobs/search` path and array response fields. Pass repeated `keywords` parameters to search multiple terms, for example `/jobs/search?keywords=python&keywords=backend&max_pages=2`; a job matches when any term is present. Unfiltered requests aggregate several pages from Arbeitnow and Jobicy, Remotive's cached feed, and Adzuna when its credentials are configured. Pagination is bounded by `JOB_SEARCH_MAX_PAGES`, defaults to `JOB_SEARCH_DEFAULT_MAX_PAGES`, and results are capped at `JOB_SEARCH_RESULT_LIMIT`. Requests are cached for `JOB_SEARCH_CACHE_TTL` seconds. A failed provider is logged and skipped; if all providers fail the endpoint returns HTTP 503. A partial outage is indicated by the `X-Job-Search-Warnings` response header. Invalid query parameters return DRF's standard HTTP 400 validation response. Search remains public because it returns public vacancy listings and no user-specific data exists yet.

Remotive results are cached in process memory for six hours and simultaneous cache misses share one in-flight request. The complete search response also uses Django's configured cache. With the default local-memory cache, entries are per-process; multi-worker deployments should configure a shared Django cache backend to share the search cache. The Discover page paginates the aggregated results locally and shows provider and publication date when available.

## JWT authentication contract

The browser flow keeps the access token in frontend memory and stores only the refresh token in the `jobpilot_refresh` HttpOnly cookie. Do not store either token in `localStorage` or `sessionStorage`.

1. `GET /api/auth/csrf/` with `credentials: "include"`; read the `csrftoken` cookie and send it as `X-CSRFToken` on unsafe requests.
2. `POST /api/auth/register/` with `{"email":"person@example.com","password":"..."}`. It returns the public user object; registration does not log the user in.
3. `POST /api/auth/login/` with the same credentials. The JSON response is `{"access":"<JWT>","user":{"id":1,"email":"person@example.com","date_joined":"..."}}`. The refresh token is set as an HttpOnly cookie and is not included in JSON.
4. Send `Authorization: Bearer <access>` for protected requests such as `GET /api/auth/me/`.
5. When the access token expires, `POST /api/auth/refresh/` with `credentials: "include"` and the CSRF header. The response contains a new `access`; a rotated refresh token is set in the cookie, replacing and blacklisting the old token.
6. `POST /api/auth/logout/` with credentials and the CSRF header. It blacklists the refresh token, clears its cookie, and returns `204`.

Example refresh response: `{"access":"<new-access-JWT>"}`. Example me response: `{"id":1,"email":"person@example.com","date_joined":"..."}`.

For React Native, send `refresh_token_transport: "body"` in the login JSON. That mode returns both tokens in JSON; send the refresh token in the JSON body to `/refresh/` and `/logout/`. The client must keep access tokens in memory and store refresh tokens in secure device storage. The same CSRF bootstrap and header are required on unsafe endpoints.

The refresh cookie is HttpOnly, scoped to `/api/auth/`, and seven days long. Its Secure flag defaults off in Django debug mode and on when `DJANGO_DEBUG=0`; override with `JWT_REFRESH_COOKIE_SECURE` if needed. The CSRF cookie follows the same debug/production Secure default and remains readable to JavaScript. SameSite defaults to Lax; a cross-site frontend needs both `JWT_REFRESH_COOKIE_SAMESITE=None` and `CSRF_COOKIE_SAMESITE=None`, with HTTPS and Secure cookies. Requests must use credentials, and credentialed CORS stays restricted to configured origins.

### Google OAuth login

The backend uses Google OpenID Connect with an authorization-code flow. `GET /api/auth/google/start/` creates a short-lived, single-use server record and HttpOnly state cookie, then redirects to Google with a nonce and S256 PKCE challenge. `GET /api/auth/google/callback/` checks the state cookie and callback host/path, consumes the state once, exchanges the code with the configured backend redirect URI and PKCE verifier, verifies the ID token, and links or creates the account. Google access/refresh tokens are discarded. The backend sets the existing `jobpilot_refresh` HttpOnly cookie and redirects to the fixed `${FRONTEND_URL}/auth/callback` route; no JWT is placed in a URL. On successful return the callback query has `google_auth=success`; safe failures use `google_auth=error&error=<code>` (for example `cancelled`, `invalid_state`, `account_conflict`, or `google_auth_failed`).

Configure `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REDIRECT_URI`, and `FRONTEND_URL` in the environment. In Google Cloud Console:

1. Create/select a project and configure the OAuth consent screen, including authorized domains and publishing/test-user settings appropriate to the deployment.
2. Create an OAuth Client ID of type **Web application**.
3. Add the exact backend callback URL as an authorized redirect URI, for example `http://localhost:8000/api/auth/google/callback/` for local development or the HTTPS API callback in production. The URI must match `GOOGLE_REDIRECT_URI` exactly.
4. Put the client ID and secret only in the backend environment. Set `FRONTEND_URL` to the trusted frontend origin/base URL. Do not add secrets to React environment variables.
5. Install the declared dependency with `python -m pip install -r requirements.txt`. For local development, use the development settings and a Google test user; use HTTPS callback/frontend URLs and Secure cookies in production.

The React login button should navigate the browser to the backend's absolute `/api/auth/google/start/` URL (top-level navigation, not a fetch). Google returns to the backend. The backend redirects to `${FRONTEND_URL}/auth/callback`. On `google_auth=success`, the frontend should call `GET /api/auth/csrf/` with credentials, read the CSRF token according to the configured cookie domain, then `POST /api/auth/refresh/` with credentials and `X-CSRFToken`; that existing endpoint returns the short-lived access token and rotates the HttpOnly refresh cookie. Continue sending `Authorization: Bearer <access>` and use the existing refresh/logout flow. On `google_auth=error`, display a generic message based on the safe `error` code; never expect or parse JWTs from the redirect URL. For cross-origin production deployments, configure credentialed CORS, CSRF trusted origins, cookie Secure/SameSite settings, and a cookie domain that allows the frontend to read the CSRF cookie while keeping the refresh cookie HttpOnly.

Google identity is keyed by the stable `sub` claim, not email. A verified Google email matching an existing account links that identity without changing the existing password; an inactive matching account is rejected. New accounts get an unusable local password. State, nonce, PKCE verifier and callback replay protections are server-side; consumed state records are deleted. ID tokens are signature/audience/issuer/expiry verified with Google's maintained `google-auth` library and additionally checked for nonce and verified email. Manual Google Cloud credentials and consent-screen setup are still required; mocked tests do not prove live Google login.

The user model uses email as its login field and has a unique email address. It is configured before the initial migration. The legacy FastAPI backend has no profile, application, or CV parsing models/endpoints; the Django profile and CV APIs are described below.

## Candidate profile

`GET /api/profile/me/` returns the caller's profile. `PATCH /api/profile/me/` accepts fields such as `location`, `desired_positions`, `skills`, `preferred_technologies`, `experience`, `education`, `languages`, `work_preferences` (`remote`, `hybrid`, `onsite`), `employment_preferences` (`full-time`, `part-time`, `contract`, `internship`, `temporary`, `freelance`), and `salary_min`, `salary_max`, and `salary_currency`. `PUT` replaces the editable profile values. The endpoint always selects the profile by the authenticated JWT user; callers cannot set a user ID. Experience, education, language entries, work preference values, employment type values, and salary ranges are validated. Profile details are stored separately from account credentials. Apply the generated additive schema changes with `python manage.py migrate` when ready; migrations are not applied automatically at startup.

### Application tracking

| Method | Path | Purpose |
| --- | --- | --- |
| GET, POST | `/api/applications/` | List applications or save a job snapshot |
| GET, PATCH, DELETE | `/api/applications/{id}/` | Retrieve, edit, or remove one application |
| POST | `/api/applications/{id}/status/` | Change status and append a history event |
| GET | `/api/applications/{id}/history/` | Read status history |
| POST | `/api/applications/{id}/notes/` | Append a private note |

All routes require a Bearer access token and scope records to its user. A saved application keeps a snapshot of the public job listing if the job board later removes it, including tags and remote status so deterministic scores stay consistent. Existing saved rows receive empty tags and unknown remote status. Example `POST /api/applications/` body: `{"source":"arbeitnow","source_id":"job-123","title":"Backend Engineer","company":"Example GmbH","location":"Berlin","url":"https://example.com/jobs/job-123","description":"Build backend services"}`. A successful create returns HTTP 201 with the record, `saved` status and initial history event. Duplicate source IDs or URLs return HTTP 409. List filters include `status`, `company`, `position`, `source` (application source), `provider` (job board), `date_from`, `date_to`, `page`, and `page_size`. Change status with `POST /api/applications/{id}/status/` and `{"status":"applied","note":"Submitted on company site"}`; a first transition to `applied` sets the application date. Use `PATCH` for other fields. Resume references are restricted to the caller's own resumes.

### AI provider routing

`POST /api/ai/chat/` requires a Bearer token. Accounts routed to Groq must send `external_ai_consent: true` before their message is sent to the external provider. Staff/superusers and user IDs listed in the server-only `AI_OLLAMA_USER_IDS` environment variable use local Ollama. `AI_DEFAULT_PROVIDER` controls the provider for all other regular users and defaults to `groq`; set it to `ollama` only when local processing should be the deployment-wide default. Provider selection is server-side; clients cannot select a provider or elevate themselves using request flags. Local Ollama requests do not need external-provider consent; Groq requests retain explicit consent. There is no cross-provider fallback, so provider failures do not forward prompts to another service. Example body: `{"message":"Help me prepare for a backend interview","conversation_id":12,"external_ai_consent":true,"stream":true}`. For legacy calls without a conversation ID, clients may send up to 30 history messages; saved conversations use server-side history instead. JSON responses include `response`, `provider`, `model`, normalized `usage`, `conversation_id`, and the saved assistant `message`. Streaming responses use SSE `data:` frames for metadata and deltas, then a `type: complete` frame containing the saved message, followed by `data: [DONE]`. Provider failures send an `event: error`; interrupted streams do not save partial assistant output. Credentials and internal provider URLs are not returned.

Conversation history endpoints require authentication and return only the current user's records:

| Method | Path | Purpose |
| --- | --- | --- |
| GET, POST | `/api/ai/conversations/` | List conversations or create an empty conversation |
| GET, PATCH, DELETE | `/api/ai/conversations/{id}/` | Read messages, rename, or delete an owned conversation |

The first user message sets the conversation title. Each request includes at most the latest 30 messages and 28,000 prior-message characters in model context. Chat persists the user message before generation and stores an assistant message only after JSON generation succeeds or an SSE stream completes. A failed request leaves the user message available to retry. Deleting a conversation deletes its messages. Regular users must explicitly consent to external AI processing; raw CV files and profile data are not added to chat context.

Set `OLLAMA_BASE_URL`, `OLLAMA_MODEL`, `OLLAMA_TIMEOUT`, `GROQ_BASE_URL`, `GROQ_MODEL`, `GROQ_TIMEOUT`, and `GROQ_API_KEY` in the environment. `httpx` was already a project dependency; no additional AI package was added. Groq offers a $0 Free tier but has account/model-specific rate limits that can change; HTTP 429 is possible, so it suits development and light evaluation rather than guaranteed production capacity. See [Groq plans](https://console.groq.com/settings/billing/plans) and [rate limits](https://console.groq.com/docs/rate-limits). Groq states inference is not retained by default, while reliability/abuse monitoring may retain data for up to 30 days; review current data controls before sending sensitive CV contents: [Groq data controls](https://console.groq.com/docs/your-data).

Ollama's default loopback URL works when Django and Ollama run on the same machine. An Azure-hosted Django service cannot reach a developer computer's `127.0.0.1`; using desktop Ollama from Azure requires a separately deployed, authenticated and encrypted outbound bridge/relay. Do not expose Ollama's unauthenticated port to the public internet. This bridge is not implemented.

Email integration and notifications are not implemented yet.

## Job matching

All matching endpoints require JWT authentication and use only the authenticated user's profile, resumes, saved applications, and match history. No separate job catalogue is created. Discovered jobs are accepted as normalized job snapshots from the existing search API; saved applications supply their stored snapshot. Match records retain that snapshot, component scores, result, algorithm version, AI state, and a hash fingerprint of the candidate/job inputs. Recalculation creates a new record linked to the earlier result; identical inputs at the current algorithm version reuse the existing record.

| Method | Path | Purpose |
| --- | --- | --- |
| POST | `/api/matching/jobs/` | Score one discovered job snapshot; optional AI explanation |
| POST | `/api/matching/jobs/bulk/` | Score up to 20 snapshots, ordered by score |
| POST | `/api/matching/jobs/rank/` | Score up to 100 discovered job snapshots without creating match-history entries |
| POST | `/api/matching/applications/{id}/` | Score an owned saved application snapshot |
| GET | `/api/matching/` | Paginated history; accepts `min_score`, `max_score`, `date_from`, `date_to`, and saved application `status` filters |
| GET | `/api/matching/{id}/` | Retrieve an owned historical result |
| POST | `/api/matching/{id}/refresh/` | Recalculate from current profile/CV and current saved-job snapshot while preserving history |
| GET | `/api/matching/recommendations/` | Search multiple configured pages of discovered jobs, rank globally, and paginate after ranking |

Example individual request (job payload follows the existing normalized `/jobs/search` fields):

```json
{
  "job": {
    "source": "arbeitnow",
    "source_id": "job-123",
    "title": "Python Developer",
    "company": "Example GmbH",
    "location": "Berlin",
    "url": "https://example.com/jobs/123",
    "description": "Python and Django experience required",
    "remote": false,
    "tags": ["Python", "Django"],
    "salary_text": "EUR 60000-80000"
  }
}
```

The response includes `overall_score` (0–100 or null when no category can be evaluated), category score/detail objects, normalized matching and missing skills, requirements, strengths, weaknesses, recommendations, `algorithm_version`, `ai_status`, `created_at`, and the job snapshot. `POST /api/matching/jobs/bulk/` accepts `{"jobs":[<job>, ...]}` (maximum 20) and uses one loaded candidate dataset. Duplicate provider IDs/URLs in a bulk request are skipped. Bulk and recommendation endpoints never call AI. Recommendations are computed live from job search results and are not persisted unless a job is individually matched or saved-application matching is requested.

### Scoring

Default weights are skills 35%, desired title relevance 25%, experience/seniority/education 15%, location/work mode 15%, preferred technologies 5%, and salary/employment preferences 5%. Set `MATCHING_WEIGHTS` as a JSON object in the environment to configure the weights. `MATCHING_MIN_RELEVANCE_SCORE` (default 35) controls which globally ranked results Recommendations shows, and `MATCHING_RECOMMENDATIONS_CACHE_TTL` (default 300 seconds) controls per-user recommendation caching. Only evaluable categories participate; their configured weights are renormalized to 100%. An unavailable category is `null`, not zero. The overall score is the weighted mean rounded to an integer and clamped by component scores to the 0–100 range. Skill and technology comparison canonicalizes common aliases (for example JS/JavaScript, K8s/Kubernetes, Postgres/PostgreSQL) and distinguishes optional skills where the job description labels them preferred or nice-to-have. Title families cover related roles such as Full Stack/Full-Stack, React/Frontend, .NET/Backend, Cloud/DevOps, and Android/Mobile. Experience uses explicit year counts, seniority, and education when available; major seniority mismatches reduce compatibility. Remote jobs are not penalized for a missing physical location. Salary currency conversion is not performed. The response labels the score as an estimate, never a hiring decision.

`POST /api/matching/jobs/rank/` accepts `{"jobs":[...snapshots...]}` for up to 100 jobs. It uses the same deterministic scorer as individual matching and saved-application matching but creates no history rows and never calls AI. Discover uses this endpoint in batches. Recommendations searches up to `JOB_SEARCH_DEFAULT_MAX_PAGES`, aggregates/deduplicates providers, scores the entire result set before applying the configurable relevance threshold and pagination, and gives a `refresh=true` query option to bypass recommendation-result caching. Provider warnings are returned when partial results are available. Employment preferences are stored on the candidate profile; existing profile rows default to an empty list after the migration is applied.

### AI explanation and privacy

Deterministic scoring always runs first; the LLM cannot set or change the score. To request semantic analysis, include `"include_ai":true`. For regular users, the same request must include `"external_ai_consent":true`, which is the explicit per-request consent before the minimized data is sent through the existing Groq route. Staff/superusers use existing local Ollama routing. Provider selection remains server-side, and no provider fallback is performed. Provider outage, malformed JSON, or schema validation failure retains the deterministic result and sets `ai_status:"unavailable"`.

The AI receives only skills, technologies, desired positions, redacted experience titles/descriptions, work preferences, and the job title/description/tags. Raw CV text, name, email, phone, profile summary, education, and unrelated profile data are excluded. Email addresses and phone-like strings are redacted from included text. The output schema is validated, AI cannot modify the numerical score, and AI missing skills are restricted to the deterministic missing-skill list. Job and CV-derived text is explicitly marked untrusted in the system prompt and is not treated as instructions. Users can avoid external processing by omitting `include_ai`.

To route your personal account to local Ollama, find its Django user ID with `python manage.py shell -c "from django.contrib.auth import get_user_model; print(get_user_model().objects.get(email='you@example.com').pk)"`, then set `AI_OLLAMA_USER_IDS=<that-id>` in the backend environment. Set `OLLAMA_BASE_URL` to the URL reachable from the Django process and `OLLAMA_MODEL` to a model already pulled by Ollama; restart Django after changing the environment. Leave `AI_DEFAULT_PROVIDER=groq` so other regular users continue using Groq. Configure `GROQ_API_KEY` for those users. Do not put any of these settings in React. Automated tests mock providers and require no Ollama/Groq credentials. Existing provider rate limits, timeouts, and deployment constraints still apply. Recommendation search is synchronous and limited to one search page; for large volumes or high traffic, background processing and shared caching may become appropriate, but neither is introduced here.

Migration `apps/matching/migrations/0001_initial.py` is generated but has not been applied to the local database. Apply it later with `python manage.py migrate` when you choose to update that database.

## CV upload and parsing

All `/api/resumes/` routes require a Bearer access token. Upload using `multipart/form-data` with the `document` field. PDF and DOCX are accepted up to 10 MiB by default. PDFs are limited to 200 pages and DOCX archives to 40 MiB expanded size by default. The backend verifies the file signature/container before storage. Empty but valid documents are accepted with empty suggestions; corrupted files are rejected. Parsing is synchronous, with persisted `pending`, `processing`, `completed`, and `failed` states. A parse failure leaves the original uploaded file available and provides a generic retry message. Image-only PDFs may have no extractable text.

`GET /api/resumes/` returns metadata only. `GET /api/resumes/{id}/` and `/parsed/` return the parsing status, original extracted text, error (if any), and structured suggestions. Extracted fields include name, email, phone, location, summary, skills, technologies, experience, education, languages, and certifications. The parser uses explicit labels and common section headings; it leaves uncertain information empty. `PATCH /api/resumes/{id}/` accepts corrections such as `{"extracted_data":{"full_name":"Alex Example","skills":["Python","Django"]}}`; `/parsed/` remains available for compatibility.

Uploads are stored first, then parsed synchronously. If parsing fails, the API still returns the CV record with `parse_status: "failed"` and a retryable error. `POST /api/resumes/{id}/parse/` retries parsing from the retained original document. A successful response includes `parse_status: "completed"`, `extracted_text`, and `extracted_data`.

Uploading never edits the candidate profile. After reviewing the suggestions, the user can explicitly confirm selected fields with `POST /api/resumes/{id}/apply-suggestions/` and `{"fields":["location","skills","experience"]}`. Existing scalar profile values are preserved; list suggestions are merged without case-insensitive duplicates. Extracted email is retained with the CV suggestions but does not replace the account email.

CVs are stored outside the database in private storage. API responses do not include storage paths or URLs. Downloading goes through the authenticated endpoint, which checks ownership and responds with a private, no-store attachment. Deletion removes both the database row and stored file. Local storage defaults to `backend_django/private_media`; set `RESUME_LOCAL_ROOT` to choose another directory. The Azure-compatible Django storage backend is selected with `RESUME_STORAGE_BACKEND=azure`, `AZURE_STORAGE_CONNECTION_STRING`, and `AZURE_RESUME_CONTAINER`; Azure credentials are not needed for local use. The Azure container should be configured as private.

Install the newly required `pypdf`, `python-docx`, and `django-storages[azure]` dependencies from `requirements.txt`. Apply migrations with `python manage.py migrate` before using the resume endpoints. Migration files are generated in source control; creating or applying migrations does not happen automatically at server startup.

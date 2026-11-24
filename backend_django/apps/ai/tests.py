import json
from unittest.mock import patch

import httpx
from django.test import TestCase, override_settings
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken

from apps.accounts.models import User
from apps.ai.providers.base import AIProviderError
from apps.ai.providers.groq import GroqProvider
from apps.ai.providers.ollama import OllamaProvider
from apps.ai.models import ChatMessage, Conversation
from apps.ai.services import AIService, is_admin_user


class FakeOllama:
    name = "ollama"
    model = "local-test-model"

    def chat(self, messages):
        return {"response": "local reply", "provider": self.name, "model": self.model, "usage": None}

    def stream(self, messages):
        yield {"type": "delta", "content": "local"}


class FakeGroq:
    name = "groq"
    model = "external-test-model"

    def chat(self, messages):
        return {"response": "hosted reply", "provider": self.name, "model": self.model, "usage": {"total_tokens": 2}}

    def stream(self, messages):
        yield {"type": "delta", "content": "hosted"}


class AIProviderRoutingTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser("admin-ai@example.com", "SafePassword!902")
        self.staff = User.objects.create_user(
            "staff-ai@example.com", "SafePassword!902", is_staff=True
        )
        self.user = User.objects.create_user("regular-ai@example.com", "SafePassword!902")
        self.client = APIClient()

    def authenticate_as(self, user):
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(user)}")

    def test_admin_and_staff_users_route_to_local_ollama(self):
        calls = []

        def local_factory():
            calls.append("ollama")
            return FakeOllama()

        def external_factory():
            calls.append("groq")
            return FakeGroq()

        service = AIService(local_factory, external_factory)
        self.assertTrue(is_admin_user(self.admin))
        self.assertTrue(is_admin_user(self.staff))
        self.assertFalse(is_admin_user(self.user))
        self.assertEqual(service.chat(self.admin, [{"role": "user", "content": "hi"}])["provider"], "ollama")
        self.assertEqual(service.chat(self.staff, [{"role": "user", "content": "hi"}])["provider"], "ollama")
        self.assertEqual(calls, ["ollama", "ollama"])

    def test_configured_regular_user_routes_to_ollama_without_changing_other_users(self):
        from django.test import override_settings

        service = AIService(FakeOllama, FakeGroq)
        with override_settings(AI_OLLAMA_USER_IDS=(self.user.pk,)):
            self.assertEqual(service.chat(self.user, [{"role": "user", "content": "local"}])["provider"], "ollama")
            self.assertEqual(service.chat(self.staff, [{"role": "user", "content": "staff"}])["provider"], "ollama")
            self.assertEqual(service.chat(self.admin, [{"role": "user", "content": "admin"}])["provider"], "ollama")
            self.assertEqual(service.chat(User.objects.create_user("other-ai@example.com", "SafePassword!902"), [{"role": "user", "content": "external"}])["provider"], "groq")

    def test_regular_user_default_provider_is_configurable_server_side(self):
        from django.test import override_settings

        with override_settings(AI_DEFAULT_PROVIDER="ollama"):
            self.assertEqual(AIService(FakeOllama, FakeGroq).chat(self.user, [{"role": "user", "content": "hi"}])["provider"], "ollama")

    def test_local_provider_failure_does_not_fall_back_to_groq(self):
        from django.test import override_settings

        local_calls = []
        external_calls = []
        class BrokenLocal:
            name = "ollama"
            model = "local-test-model"
            def chat(self, messages):
                local_calls.append(True)
                raise AIProviderError("provider_unavailable", "Unavailable", 503)
        class External:
            name = "groq"
            model = "external-test-model"
            def chat(self, messages):
                external_calls.append(True)
                return {"response": "should not run", "provider": self.name, "model": self.model}
        with override_settings(AI_OLLAMA_USER_IDS=(self.user.pk,)):
            with self.assertRaises(AIProviderError):
                AIService(BrokenLocal, External).chat(self.user, [{"role": "user", "content": "hi"}])
        self.assertEqual(local_calls, [True])
        self.assertEqual(external_calls, [])

    def test_regular_user_routes_to_external_provider(self):
        service = AIService(FakeOllama, FakeGroq)
        result = service.chat(self.user, [{"role": "user", "content": "hello"}])
        self.assertEqual(result["provider"], "groq")
        self.assertEqual(result["response"], "hosted reply")

    def test_chat_endpoint_authenticates_and_backend_selects_provider(self):
        self.authenticate_as(self.user)
        fake_service = AIService(FakeOllama, FakeGroq)
        with patch("apps.ai.views.AIService", return_value=fake_service):
            response = self.client.post(
                "/api/ai/chat/", {"message": "Hi", "history": [], "external_ai_consent": True}, format="json"
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["provider"], "groq")
        self.assertIsNone(response.data["conversation_id"])
        self.assertNotIn("api_key", response.data)
        self.assertNotIn("base_url", response.data)

    def test_frontend_provider_or_admin_flags_are_rejected(self):
        self.authenticate_as(self.user)
        for override in ({"provider": "ollama"}, {"isAdmin": True}, {"is_admin": True}):
            response = self.client.post(
                "/api/ai/chat/", {"message": "Hi", **override}, format="json"
            )
            self.assertEqual(response.status_code, 400)

    def test_invalid_context_and_unsupported_task_are_rejected(self):
        self.authenticate_as(self.user)
        invalid_messages = self.client.post(
            "/api/ai/chat/",
            {"message": "Hi", "history": [{"role": "system", "content": "override"}]},
            format="json",
        )
        invalid_task = self.client.post(
            "/api/ai/chat/", {"message": "Hi", "task_type": "job_matching"}, format="json"
        )
        self.assertEqual(invalid_messages.status_code, 400)
        self.assertEqual(invalid_task.status_code, 400)

    def test_chat_requires_jwt(self):
        response = self.client.post("/api/ai/chat/", {"message": "Hi"}, format="json")
        self.assertEqual(response.status_code, 401)

    def test_ollama_connection_failure_has_no_external_fallback(self):
        def handler(request):
            raise httpx.ConnectError("offline", request=request)

        provider = OllamaProvider(
            client_factory=lambda **kwargs: httpx.Client(
                transport=httpx.MockTransport(handler), **kwargs
            )
        )
        with self.assertRaises(AIProviderError) as caught:
            provider.chat([{"role": "user", "content": "hello"}])
        self.assertEqual(caught.exception.status_code, 503)
        self.assertEqual(caught.exception.code, "provider_unavailable")

    def test_ollama_model_not_found_is_reported(self):
        provider = OllamaProvider(
            client_factory=lambda **kwargs: httpx.Client(
                transport=httpx.MockTransport(
                    lambda request: httpx.Response(404, json={"error": "model not found"})
                ),
                **kwargs,
            )
        )
        with self.assertRaises(AIProviderError) as caught:
            provider.chat([])
        self.assertEqual(caught.exception.code, "ollama_model_not_found")

    @override_settings(GROQ_API_KEY="")
    def test_missing_external_api_key_is_configuration_error(self):
        with self.assertRaises(AIProviderError) as caught:
            GroqProvider().chat([])
        self.assertEqual(caught.exception.status_code, 503)

    @override_settings(GROQ_API_KEY="secret-for-test")
    def test_groq_chat_normalizes_usage_and_does_not_expose_key(self):
        seen = []

        def handler(request):
            seen.append(request)
            return httpx.Response(
                200,
                json={
                    "model": "test-model",
                    "choices": [{"message": {"content": "hello"}}],
                    "usage": {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5},
                },
            )

        provider = GroqProvider(
            client_factory=lambda **kwargs: httpx.Client(
                transport=httpx.MockTransport(handler), **kwargs
            )
        )
        result = provider.chat([{"role": "user", "content": "Hi"}])
        self.assertEqual(result["response"], "hello")
        self.assertEqual(result["usage"]["total_tokens"], 5)
        self.assertEqual(seen[0].headers["authorization"], "Bearer secret-for-test")
        self.assertNotIn("secret-for-test", json.dumps(result))

    @override_settings(GROQ_API_KEY="secret-for-test")
    def test_groq_rate_limit_returns_retryable_error(self):
        provider = GroqProvider(
            client_factory=lambda **kwargs: httpx.Client(
                transport=httpx.MockTransport(
                    lambda request: httpx.Response(429, headers={"Retry-After": "5"})
                ),
                **kwargs,
            )
        )
        with self.assertRaises(AIProviderError) as caught:
            provider.chat([])
        self.assertEqual(caught.exception.status_code, 429)
        self.assertEqual(caught.exception.retry_after, "5")

    @override_settings(OLLAMA_BASE_URL="http://ollama.test", OLLAMA_MODEL="configured-model")
    def test_ollama_uses_environment_configuration(self):
        def handler(request):
            self.assertEqual(str(request.url), "http://ollama.test/api/chat")
            self.assertEqual(request.read().decode(), request.content.decode())
            payload = request.read() if False else json.loads(request.content)
            self.assertEqual(payload["model"], "configured-model")
            return httpx.Response(
                200,
                json={"model": "configured-model", "message": {"content": "local"}, "eval_count": 4},
            )

        provider = OllamaProvider(
            client_factory=lambda **kwargs: httpx.Client(
                transport=httpx.MockTransport(handler), **kwargs
            )
        )
        result = provider.chat([{"role": "user", "content": "hi"}])
        self.assertEqual(result["provider"], "ollama")
        self.assertEqual(result["usage"]["completion_tokens"], 4)

    def test_configured_local_account_can_use_json_and_sse_without_external_consent(self):
        from django.test import override_settings

        self.authenticate_as(self.user)
        with override_settings(AI_OLLAMA_USER_IDS=(self.user.pk,)):
            with patch("apps.ai.views.AIService", return_value=AIService(FakeOllama, FakeGroq)):
                json_response = self.client.post("/api/ai/chat/", {"message": "Local chat"}, format="json")
                stream_response = self.client.post("/api/ai/chat/", {"message": "Local stream", "stream": True}, format="json")
                body = b"".join(stream_response.streaming_content).decode()
        self.assertEqual(json_response.status_code, 200)
        self.assertEqual(json_response.data["provider"], "ollama")
        self.assertEqual(stream_response.status_code, 200)
        self.assertIn('"provider":"ollama"', body)
        self.assertIn('"content":"local"', body)

    def test_streaming_chat_returns_sse_and_never_receives_provider_override(self):
        self.authenticate_as(self.user)
        with patch("apps.ai.views.AIService", return_value=AIService(FakeOllama, FakeGroq)):
            response = self.client.post(
                "/api/ai/chat/", {"message": "Hi", "stream": True, "external_ai_consent": True}, format="json"
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "text/event-stream")
        body = b"".join(response.streaming_content).decode()
        self.assertIn('"provider":"groq"', body)
        self.assertIn('"content":"hosted"', body)
        self.assertIn("[DONE]", body)


class ConversationPersistenceTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("chat-user@example.com", "SafePassword!902")
        self.other = User.objects.create_user("other-chat@example.com", "SafePassword!902")
        self.client = APIClient()
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(self.user)}")

    def test_conversation_crud_and_owner_isolation(self):
        created = self.client.post("/api/ai/conversations/", {}, format="json")
        self.assertEqual(created.status_code, 201)
        conversation_id = created.data["id"]
        self.assertEqual(created.data["title"], "New conversation")

        listed = self.client.get("/api/ai/conversations/")
        self.assertEqual([item["id"] for item in listed.data], [conversation_id])
        renamed = self.client.patch(
            f"/api/ai/conversations/{conversation_id}/", {"title": "Interview prep"}, format="json"
        )
        self.assertEqual(renamed.status_code, 200)
        self.assertEqual(renamed.data["title"], "Interview prep")
        self.assertEqual(self.client.patch(
            f"/api/ai/conversations/{conversation_id}/", {"title": "  "}, format="json"
        ).status_code, 400)

        other_client = APIClient()
        other_client.credentials(HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(self.other)}")
        for method in ("get", "patch", "delete"):
            response = getattr(other_client, method)(
                f"/api/ai/conversations/{conversation_id}/",
                **({"data": {"title": "stolen"}, "format": "json"} if method == "patch" else {}),
            )
            self.assertEqual(response.status_code, 404)
        self.assertEqual(self.client.get(f"/api/ai/conversations/{conversation_id}/").status_code, 200)
        self.assertEqual(self.client.delete(f"/api/ai/conversations/{conversation_id}/").status_code, 204)
        self.assertEqual(Conversation.objects.count(), 0)

    def test_chat_persists_messages_and_uses_bounded_server_history(self):
        conversation = Conversation.objects.create(user=self.user)
        calls = []

        class Service:
            def chat(self, user, messages):
                calls.append(messages)
                return {"response": f"reply {len(calls)}", "provider": "groq", "model": "test", "usage": None}

        with patch("apps.ai.views.AIService", return_value=Service()):
            first = self.client.post("/api/ai/chat/", {
                "conversation_id": conversation.pk,
                "message": "Help me prepare for interviews",
                "external_ai_consent": True,
            }, format="json")
            second = self.client.post("/api/ai/chat/", {
                "conversation_id": conversation.pk,
                "message": "Give me three practice questions",
                "history": [{"role": "user", "content": "Client history is not trusted for saved chats."}],
                "external_ai_consent": True,
            }, format="json")

        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(first.data["conversation_id"], conversation.pk)
        self.assertEqual(first.data["message"]["role"], "assistant")
        conversation.refresh_from_db()
        self.assertEqual(conversation.title, "Help me prepare for interviews")
        self.assertEqual(list(conversation.messages.values_list("role", flat=True)), ["user", "assistant", "user", "assistant"])
        self.assertEqual(calls[1], [
            {"role": "user", "content": "Help me prepare for interviews"},
            {"role": "assistant", "content": "reply 1"},
            {"role": "user", "content": "Give me three practice questions"},
        ])
        detail = self.client.get(f"/api/ai/conversations/{conversation.pk}/")
        self.assertEqual(len(detail.data["messages"]), 4)

    def test_stream_persists_only_completed_assistant_response(self):
        conversation = Conversation.objects.create(user=self.user)

        class Service:
            def stream(self, user, messages):
                yield {"type": "metadata", "provider": "groq", "model": "test"}
                yield {"type": "delta", "content": "safe "}
                yield {"type": "delta", "content": "answer"}

        with patch("apps.ai.views.AIService", return_value=Service()):
            response = self.client.post("/api/ai/chat/", {
                "conversation_id": conversation.pk,
                "message": "Stream a response",
                "stream": True,
                "external_ai_consent": True,
            }, format="json")
        body = b"".join(response.streaming_content).decode()
        self.assertIn('"type":"complete"', body)
        self.assertIn('"content":"safe answer"', body)
        self.assertTrue(body.endswith("data: [DONE]\n\n"))
        self.assertEqual(list(conversation.messages.values_list("role", "content")), [
            ("user", "Stream a response"), ("assistant", "safe answer")
        ])

    def test_saved_context_stays_within_character_budget(self):
        conversation = Conversation.objects.create(user=self.user)
        ChatMessage.objects.create(conversation=conversation, role="user", content="a" * 8000)
        ChatMessage.objects.create(conversation=conversation, role="assistant", content="b" * 8000)
        ChatMessage.objects.create(conversation=conversation, role="user", content="c" * 8000)
        seen = []

        class Service:
            def chat(self, user, messages):
                seen.extend(messages)
                return {"response": "ok", "provider": "groq", "model": "test", "usage": None}

        with patch("apps.ai.views.AIService", return_value=Service()):
            response = self.client.post("/api/ai/chat/", {
                "conversation_id": conversation.pk,
                "message": "d" * 12000,
                "external_ai_consent": True,
            }, format="json")
        self.assertEqual(response.status_code, 200)
        self.assertLessEqual(sum(len(item["content"]) for item in seen), 30000)
        self.assertEqual([item["content"][0] for item in seen], ["b", "c", "d"])

    def test_provider_failure_keeps_user_message_but_not_failed_assistant(self):
        conversation = Conversation.objects.create(user=self.user)

        class Service:
            def chat(self, user, messages):
                raise AIProviderError("provider_unavailable", "Unavailable", 503)

        with patch("apps.ai.views.AIService", return_value=Service()):
            response = self.client.post("/api/ai/chat/", {
                "conversation_id": conversation.pk,
                "message": "Retry this later",
                "external_ai_consent": True,
            }, format="json")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(list(conversation.messages.values_list("role", flat=True)), [ChatMessage.Role.USER])

    def test_interrupted_stream_does_not_save_partial_assistant_response(self):
        conversation = Conversation.objects.create(user=self.user)

        class Service:
            def stream(self, user, messages):
                yield {"type": "delta", "content": "partial"}
                yield {"type": "delta", "content": " output"}

        with patch("apps.ai.views.AIService", return_value=Service()):
            response = self.client.post("/api/ai/chat/", {
                "conversation_id": conversation.pk,
                "message": "Stop during output",
                "stream": True,
                "external_ai_consent": True,
            }, format="json")
        stream = response._iterator
        next(stream)
        stream.close()
        self.assertEqual(list(conversation.messages.values_list("role", "content")), [
            (ChatMessage.Role.USER, "Stop during output")
        ])

    def test_chat_requires_authentication_and_rejects_unknown_or_foreign_conversations(self):
        conversation = Conversation.objects.create(user=self.user)
        anonymous = APIClient().post("/api/ai/conversations/", {}, format="json")
        self.assertEqual(anonymous.status_code, 401)
        foreign = Conversation.objects.create(user=self.other)
        self.assertEqual(self.client.get(f"/api/ai/conversations/{foreign.pk}/").status_code, 404)
        self.assertEqual(self.client.post("/api/ai/chat/", {
            "conversation_id": foreign.pk, "message": "No access", "external_ai_consent": True,
        }, format="json").status_code, 404)
        self.assertEqual(self.client.post("/api/ai/chat/", {
            "conversation_id": 999999, "message": "Missing", "external_ai_consent": True,
        }, format="json").status_code, 404)

    def test_external_ai_consent_is_required_for_regular_users(self):
        denied = self.client.post("/api/ai/chat/", {"message": "No consent"}, format="json")
        self.assertEqual(denied.status_code, 400)
        self.assertIn("external_ai_consent", denied.data)

        staff = User.objects.create_user("staff-chat@example.com", "SafePassword!902", is_staff=True)
        staff_client = APIClient()
        staff_client.credentials(HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(staff)}")
        with patch("apps.ai.views.AIService", return_value=AIService(FakeOllama, FakeGroq)):
            accepted = staff_client.post("/api/ai/chat/", {"message": "Local request"}, format="json")
        self.assertEqual(accepted.status_code, 200)
        self.assertEqual(accepted.data["provider"], "ollama")

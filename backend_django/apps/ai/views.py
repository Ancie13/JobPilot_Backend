import json

from django.db import transaction
from django.shortcuts import get_object_or_404
from django.http import StreamingHttpResponse
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework import status
from rest_framework.views import APIView

from apps.ai.providers.base import AIProviderError
from apps.ai.models import ChatMessage, Conversation
from apps.ai.serializers import (
    AIChatRequestSerializer,
    ConversationDetailSerializer,
    ConversationListSerializer,
)
from apps.ai.services import AIService


class AIChatView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = AIChatRequestSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        service = AIService()
        conversation = None
        if serializer.validated_data.get("conversation_id") is not None:
            conversation = get_object_or_404(
                Conversation, pk=serializer.validated_data["conversation_id"], user=request.user
            )
        messages = _messages_for_request(serializer, conversation)
        user_message = _persist_user_message(conversation, serializer.validated_data["message"])
        if serializer.validated_data["stream"]:
            return _stream_response(service, request.user, messages, conversation, user_message)
        try:
            result = service.chat(request.user, messages)
        except AIProviderError as exc:
            response = Response(
                {"error": {"code": exc.code, "detail": exc.message}},
                status=exc.status_code,
            )
            if exc.retry_after:
                response["Retry-After"] = exc.retry_after
            return response
        assistant_message = _persist_assistant_message(conversation, result["response"])
        return Response({
            **result,
            "conversation_id": conversation.pk if conversation else None,
            "message": _message_payload(assistant_message) if assistant_message else None,
        })


class ConversationListCreateView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        conversations = Conversation.objects.filter(user=request.user)
        return Response(ConversationListSerializer(conversations, many=True).data)

    def post(self, request):
        conversation = Conversation.objects.create(user=request.user)
        return Response(ConversationListSerializer(conversation).data, status=status.HTTP_201_CREATED)


class ConversationDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get_object(self, request, pk):
        return get_object_or_404(Conversation, pk=pk, user=request.user)

    def get(self, request, pk):
        conversation = self.get_object(request, pk)
        return Response(ConversationDetailSerializer(conversation).data)

    def patch(self, request, pk):
        conversation = self.get_object(request, pk)
        serializer = ConversationListSerializer(conversation, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)

    def delete(self, request, pk):
        conversation = self.get_object(request, pk)
        conversation.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


def _messages_for_request(serializer, conversation):
    if conversation is None:
        return serializer.get_messages()
    prior_messages = list(conversation.messages.order_by("-created_at", "-id")[:30])
    prior_messages.reverse()
    selected = []
    total_chars = len(serializer.validated_data["message"])
    for item in reversed(prior_messages):
        if total_chars + len(item.content) > 30000:
            break
        selected.append({"role": item.role, "content": item.content})
        total_chars += len(item.content)
    selected.reverse()
    return [*selected, {"role": "user", "content": serializer.validated_data["message"]}]


@transaction.atomic
def _persist_user_message(conversation, content):
    if conversation is None:
        return None
    message = ChatMessage.objects.create(conversation=conversation, role=ChatMessage.Role.USER, content=content)
    if conversation.title == "New conversation":
        title = " ".join(content.strip().split())
        conversation.title = title[:117].rstrip() + ("…" if len(title) > 120 else "")
    conversation.save(update_fields=("title", "updated_at"))
    return message


@transaction.atomic
def _persist_assistant_message(conversation, content):
    if conversation is None:
        return None
    message = ChatMessage.objects.create(conversation=conversation, role=ChatMessage.Role.ASSISTANT, content=content)
    Conversation.objects.filter(pk=conversation.pk).update(updated_at=message.created_at)
    return message


def _message_payload(message):
    return {
        "id": message.pk,
        "role": message.role,
        "content": message.content,
        "created_at": message.created_at.isoformat(),
    }


def _stream_response(service, user, messages, conversation=None, user_message=None):
    def events():
        response_parts = []
        metadata = {}
        try:
            for event in service.stream(user, messages):
                if event.get("type") == "delta":
                    response_parts.append(event.get("content", ""))
                elif event.get("type") in {"metadata", "usage"}:
                    metadata.update(event)
                yield f"data: {json.dumps(event, separators=(',', ':'))}\n\n"
            assistant_message = _persist_assistant_message(conversation, "".join(response_parts))
            completion = {
                "type": "complete",
                "conversation_id": conversation.pk if conversation else None,
                "message": _message_payload(assistant_message) if assistant_message else None,
                **{key: value for key, value in metadata.items() if key in {"provider", "model", "usage"}},
            }
            yield f"data: {json.dumps(completion, separators=(',', ':'))}\n\n"
            yield "data: [DONE]\n\n"
        except AIProviderError as exc:
            payload = {"code": exc.code, "detail": exc.message}
            yield f"event: error\ndata: {json.dumps(payload, separators=(',', ':'))}\n\n"

    response = StreamingHttpResponse(events(), content_type="text/event-stream")
    response["Cache-Control"] = "no-cache, no-store"
    response["X-Accel-Buffering"] = "no"
    return response

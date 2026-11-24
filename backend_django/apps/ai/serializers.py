from rest_framework import serializers

from apps.ai.models import ChatMessage, Conversation
from apps.ai.services import requires_external_consent


class ConversationMessageSerializer(serializers.Serializer):
    role = serializers.ChoiceField(choices=("user", "assistant"))
    content = serializers.CharField(max_length=8000, trim_whitespace=False)


class AIChatRequestSerializer(serializers.Serializer):
    message = serializers.CharField(max_length=12000, trim_whitespace=False)
    history = ConversationMessageSerializer(many=True, required=False, default=list)
    task_type = serializers.ChoiceField(choices=("chat",), required=False, default="chat")
    stream = serializers.BooleanField(required=False, default=False)
    conversation_id = serializers.IntegerField(required=False, min_value=1)
    external_ai_consent = serializers.BooleanField(required=False, default=False)

    def validate(self, attrs):
        forbidden = {"provider", "isAdmin", "is_admin"}.intersection(self.initial_data)
        if forbidden:
            raise serializers.ValidationError(
                {key: "Provider routing is controlled by the backend." for key in forbidden}
            )
        history = attrs.get("history", [])
        total_chars = len(attrs["message"]) + sum(len(item["content"]) for item in history)
        if len(history) > 30 or total_chars > 30000:
            raise serializers.ValidationError("Conversation context exceeds the allowed size.")
        user = getattr(self.context.get("request"), "user", None)
        if user is not None and requires_external_consent(user) and not attrs["external_ai_consent"]:
            raise serializers.ValidationError({
                "external_ai_consent": "Consent is required before sending chat messages for external AI processing."
            })
        return attrs

    def get_messages(self):
        return [*self.validated_data.get("history", []), {
            "role": "user",
            "content": self.validated_data["message"],
        }]


class ChatMessageSerializer(serializers.ModelSerializer):
    class Meta:
        model = ChatMessage
        fields = ("id", "role", "content", "created_at")
        read_only_fields = fields


class ConversationListSerializer(serializers.ModelSerializer):
    class Meta:
        model = Conversation
        fields = ("id", "title", "created_at", "updated_at")
        read_only_fields = ("id", "created_at", "updated_at")

    def validate_title(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("Title cannot be blank.")
        return value


class ConversationDetailSerializer(ConversationListSerializer):
    messages = ChatMessageSerializer(many=True, read_only=True)

    class Meta(ConversationListSerializer.Meta):
        fields = ConversationListSerializer.Meta.fields + ("messages",)

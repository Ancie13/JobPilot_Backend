from django.urls import path

from apps.ai.views import AIChatView, ConversationDetailView, ConversationListCreateView


urlpatterns = [
    path("chat/", AIChatView.as_view(), name="ai-chat"),
    path("conversations/", ConversationListCreateView.as_view(), name="ai-conversations"),
    path("conversations/<int:pk>/", ConversationDetailView.as_view(), name="ai-conversation-detail"),
]

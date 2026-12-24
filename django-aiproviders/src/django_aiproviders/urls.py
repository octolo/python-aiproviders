"""URL configuration for django_aiproviders."""

from django.urls import path

from . import views
from .views import conversations

urlpatterns = [
    path("widget/", views.widget, name="aiproviders_widget"),
    path("assistant/", views.assistant, name="aiproviders_assistant"),
    path("prompt/", views.prompt, name="aiproviders_prompt"),
    path(
        "conversations/",
        conversations.conversation_list,
        name="aiproviders_conversations",
    ),
    path(
        "conversations/<uuid:conversation_id>/",
        conversations.conversation_detail,
        name="aiproviders_conversation",
    ),
    path(
        "conversations/<uuid:conversation_id>/messages/",
        conversations.conversation_messages,
        name="aiproviders_conversation_messages",
    ),
    path(
        "conversations/<uuid:conversation_id>/export/",
        conversations.conversation_export,
        name="aiproviders_conversation_export",
    ),
    path("runs/<str:run_id>/", conversations.run_detail, name="aiproviders_run"),
    path("profiles/", conversations.profile_list, name="aiproviders_profiles"),
]

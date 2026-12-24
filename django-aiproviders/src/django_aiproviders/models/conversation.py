"""Durable conversation thread."""

from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _


class Conversation(models.Model):
    """A discussion thread owned by one user."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    title = models.CharField(max_length=255, blank=True, default="")
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="ai_conversations",
    )
    scope = models.CharField(max_length=120, blank=True, default="")
    status = models.CharField(max_length=20, default="idle")
    version = models.PositiveIntegerField(default=1)
    policy = models.JSONField(default=dict, blank=True)
    assistant_profile = models.ForeignKey(
        "django_aiproviders.AssistantProfile",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="conversations",
    )
    profile_slug = models.CharField(max_length=63, blank=True, default="")
    profile_version = models.PositiveIntegerField(null=True, blank=True)
    profile_digest = models.CharField(max_length=64, blank=True, default="")
    role_slug = models.CharField(max_length=63, blank=True, default="")
    role_version = models.PositiveIntegerField(null=True, blank=True)
    role_digest = models.CharField(max_length=64, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("Conversation")
        verbose_name_plural = _("Conversations")
        ordering = ["-updated_at"]
        indexes = [
            models.Index(fields=["owner", "updated_at"]),
        ]

    def __str__(self) -> str:
        return self.title or str(self.id)

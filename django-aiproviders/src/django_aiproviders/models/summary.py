"""Versioned conversation summary."""

from __future__ import annotations

import uuid

from django.db import models
from django.utils.translation import gettext_lazy as _


class ConversationSummary(models.Model):
    """A snapshot of a covered prefix. Original messages stay stored."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    conversation = models.ForeignKey(
        "django_aiproviders.Conversation",
        on_delete=models.CASCADE,
        related_name="summaries",
    )
    covered_from_seq = models.PositiveIntegerField()
    covered_through_seq = models.PositiveIntegerField()
    content = models.TextField()
    previous_summary = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="revisions",
    )
    source_version = models.PositiveIntegerField(default=1)
    status = models.CharField(max_length=20, default="complete")
    prompt_version = models.CharField(max_length=40, blank=True, default="")
    provider = models.CharField(max_length=80, blank=True, default="")
    model_name = models.CharField(max_length=255, blank=True, default="")
    usage = models.JSONField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = _("Conversation summary")
        verbose_name_plural = _("Conversation summaries")
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["conversation", "covered_through_seq"]),
        ]

    def __str__(self) -> str:
        return (
            f"{self.conversation_id}:{self.covered_from_seq}-{self.covered_through_seq}"
        )

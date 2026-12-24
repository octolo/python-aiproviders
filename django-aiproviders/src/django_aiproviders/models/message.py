"""Durable conversation message."""

from __future__ import annotations

import uuid

from django.db import models
from django.utils.translation import gettext_lazy as _


class Message(models.Model):
    """One user or assistant turn. History lives here, not on Handle."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    conversation = models.ForeignKey(
        "django_aiproviders.Conversation",
        on_delete=models.CASCADE,
        related_name="messages",
    )
    sequence = models.PositiveIntegerField()
    role = models.CharField(max_length=20)
    content = models.TextField()
    status = models.CharField(max_length=20, default="complete")
    metadata = models.JSONField(default=dict, blank=True)
    producing_handle = models.ForeignKey(
        "django_aiproviders.Handle",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="produced_messages",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = _("Message")
        verbose_name_plural = _("Messages")
        ordering = ["sequence"]
        constraints = [
            models.UniqueConstraint(
                fields=["conversation", "sequence"],
                name="aiproviders_message_conversation_sequence",
            )
        ]
        indexes = [
            models.Index(fields=["conversation", "sequence"]),
        ]

    def __str__(self) -> str:
        return f"{self.role} #{self.sequence}"

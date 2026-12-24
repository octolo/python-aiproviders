"""Ordered technical steps for one Handle run."""

from django.db import models
from django.utils.translation import gettext_lazy as _


class HandleStep(models.Model):
    """One LLM, tool, or summary attempt belonging to a Handle."""

    handle = models.ForeignKey(
        "django_aiproviders.Handle",
        on_delete=models.CASCADE,
        related_name="steps",
    )
    order = models.PositiveIntegerField()
    event_type = models.CharField(max_length=40, blank=True, default="")
    attempt = models.PositiveIntegerField(default=1)
    intent = models.CharField(max_length=80, blank=True, default="")
    provider = models.CharField(max_length=80, blank=True, default="")
    model_name = models.CharField(max_length=255, blank=True, default="")
    tier = models.CharField(max_length=20, blank=True, default="")
    duration_ms = models.PositiveIntegerField(null=True, blank=True)
    usage = models.JSONField(null=True, blank=True)
    cost = models.FloatField(null=True, blank=True)
    status = models.CharField(max_length=20, default="ok")
    error = models.JSONField(default=dict, blank=True)
    input_excerpt = models.TextField(blank=True, default="")
    output_excerpt = models.TextField(blank=True, default="")
    skill_step_id = models.CharField(max_length=63, blank=True, default="")

    class Meta:
        verbose_name = _("Handle step")
        verbose_name_plural = _("Handle steps")
        ordering = ["order"]
        constraints = [
            models.UniqueConstraint(
                fields=["handle", "order"],
                name="aiproviders_handlestep_handle_order",
            )
        ]
        indexes = [
            models.Index(fields=["handle", "order"]),
        ]

    def __str__(self) -> str:
        return f"{self.handle_id}:{self.order}:{self.intent or self.event_type}"

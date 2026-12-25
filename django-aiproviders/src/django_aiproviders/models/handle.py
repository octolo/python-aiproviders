"""Handle model for tracing AI handle calls."""

from django.db import models
from django.utils.translation import gettext_lazy as _
from django_providerkit.fields import ProviderField


class Handle(models.Model):
    """Trace of a handle call: question, provider, model, tokens consumed."""

    instruction = models.TextField(
        verbose_name=_("Instruction"),
        help_text=_("Instruction or prompt sent to the AI provider"),
    )
    conversation = models.TextField(
        blank=True,
        default="",
        verbose_name=_("Conversation"),
        help_text=_("Conversation with the AI provider"),
    )
    context = models.JSONField(
        blank=True,
        default=dict,
        verbose_name=_("Context"),
        help_text=_("Context sent to the AI provider"),
    )
    provider = ProviderField(
        package_name="aiproviders",
        blank=True,
    )
    model_name = models.CharField(
        max_length=255,
        verbose_name=_("Model"),
        help_text=_("Model used (e.g., gpt-4.1, mistral-small-3.2)"),
    )
    input_tokens = models.PositiveIntegerField(
        default=0,
        verbose_name=_("Input tokens"),
        help_text=_("Number of input tokens consumed"),
    )
    output_tokens = models.PositiveIntegerField(
        default=0,
        verbose_name=_("Output tokens"),
        help_text=_("Number of output tokens consumed"),
    )
    response = models.JSONField(
        default=dict,
        blank=True,
        verbose_name=_("Response"),
        help_text=_("Response from the provider"),
    )
    conversation_ref = models.ForeignKey(
        "django_aiproviders.Conversation",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="handles",
        verbose_name=_("Conversation"),
    )
    triggering_message = models.ForeignKey(
        "django_aiproviders.Message",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="triggered_handles",
        verbose_name=_("Triggering message"),
    )
    run_id = models.CharField(max_length=64, blank=True, default="")
    request_id = models.CharField(max_length=80, blank=True, default="")
    request_fingerprint = models.CharField(max_length=64, blank=True, default="")
    status = models.CharField(max_length=32, default="completed")
    error = models.JSONField(default=dict, blank=True)
    definition_refs = models.JSONField(default=dict, blank=True)
    assistant_profile = models.ForeignKey(
        "django_aiproviders.AssistantProfile",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="handles",
    )
    role = models.ForeignKey(
        "django_aiproviders.Role",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="handles",
    )
    skill = models.ForeignKey(
        "django_aiproviders.Skill",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="handles",
    )
    selection_mode = models.CharField(max_length=20, blank=True, default="")
    selection_confidence = models.FloatField(null=True, blank=True)
    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name=_("Created at"),
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("Handle")
        verbose_name_plural = _("Handles")
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["conversation_ref", "request_id"],
                condition=~models.Q(request_id=""),
                name="aiproviders_handle_conversation_request",
            )
        ]

    def __str__(self) -> str:
        text = self.instruction or ""
        suffix = "..." if len(text) > 50 else ""
        return f"{self.provider}/{self.model_name} - {text[:50]}{suffix}"

    @property
    def total_tokens(self) -> int:
        """Total tokens consumed."""
        return self.input_tokens + self.output_tokens

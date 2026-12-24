"""Versioned role, skill, and assistant profile definitions."""

from __future__ import annotations

import uuid

from django.conf import settings
from django.core.validators import RegexValidator
from django.db import models
from django.utils.translation import gettext_lazy as _

SLUG_VALIDATOR = RegexValidator(
    regex=r"^[a-z][a-z0-9_]{0,62}$",
    message="Slug must match ^[a-z][a-z0-9_]{0,62}$.",
)


class DefinitionStatus(models.TextChoices):
    DRAFT = "draft", _("Draft")
    PUBLISHED = "published", _("Published")
    RETIRED = "retired", _("Retired")


class DefinitionSource(models.TextChoices):
    BUILTIN = "builtin", _("Builtin")
    IMPORT = "import", _("Import")
    ADMIN = "admin", _("Admin")


class DefinitionBase(models.Model):
    """Shared identity and publication fields for one definition revision."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    namespace = models.CharField(max_length=120, default="default", db_index=True)
    slug = models.CharField(max_length=63, validators=[SLUG_VALIDATOR])
    version = models.PositiveIntegerField()
    name = models.CharField(max_length=150)
    description = models.CharField(max_length=500)
    schema_version = models.PositiveIntegerField(default=1)
    metadata = models.JSONField(default=dict, blank=True)
    canonical = models.JSONField(default=dict)
    status = models.CharField(
        max_length=20,
        choices=DefinitionStatus.choices,
        default=DefinitionStatus.DRAFT,
        db_index=True,
    )
    is_active = models.BooleanField(default=True)
    digest = models.CharField(max_length=64, blank=True, default="")
    source = models.CharField(
        max_length=20,
        choices=DefinitionSource.choices,
        default=DefinitionSource.ADMIN,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )

    class Meta:
        abstract = True
        ordering = ["namespace", "slug", "version"]

    def __str__(self) -> str:
        return f"{self.namespace}:{self.slug}@{self.version}"


class Skill(DefinitionBase):
    definition = models.JSONField(default=dict)

    class Meta(DefinitionBase.Meta):
        verbose_name = _("Skill")
        verbose_name_plural = _("Skills")
        constraints = [
            models.UniqueConstraint(
                fields=["namespace", "slug", "version"],
                name="aiproviders_skill_namespace_slug_version",
            )
        ]
        indexes = [
            models.Index(fields=["namespace", "status"]),
        ]
        permissions = [
            ("view_definition", "Can view AI definitions"),
            ("change_definition", "Can change AI definitions"),
            ("publish_definition", "Can publish AI definitions"),
            ("use_profile", "Can use assistant profiles"),
        ]


class Role(DefinitionBase):
    instructions = models.JSONField(default=list)

    class Meta(DefinitionBase.Meta):
        verbose_name = _("Role")
        verbose_name_plural = _("Roles")
        constraints = [
            models.UniqueConstraint(
                fields=["namespace", "slug", "version"],
                name="aiproviders_role_namespace_slug_version",
            )
        ]
        indexes = [
            models.Index(fields=["namespace", "status"]),
        ]


class RoleSkill(models.Model):
    role = models.ForeignKey(Role, on_delete=models.CASCADE, related_name="role_skills")
    skill = models.ForeignKey(
        Skill, on_delete=models.PROTECT, related_name="role_skills"
    )
    order = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["role", "skill"],
                name="aiproviders_roleskill_role_skill",
            )
        ]
        ordering = ["order", "id"]


class AssistantProfile(DefinitionBase):
    role = models.ForeignKey(Role, on_delete=models.PROTECT, related_name="profiles")
    selection = models.JSONField(default=dict)
    tools = models.JSONField(default=list, blank=True)
    routing = models.JSONField(default=dict, blank=True)
    memory = models.JSONField(default=dict, blank=True)

    class Meta(DefinitionBase.Meta):
        verbose_name = _("Assistant profile")
        verbose_name_plural = _("Assistant profiles")
        constraints = [
            models.UniqueConstraint(
                fields=["namespace", "slug", "version"],
                name="aiproviders_profile_namespace_slug_version",
            )
        ]
        indexes = [
            models.Index(fields=["namespace", "status"]),
        ]


class ProfileSkill(models.Model):
    profile = models.ForeignKey(
        AssistantProfile, on_delete=models.CASCADE, related_name="profile_skills"
    )
    skill = models.ForeignKey(
        Skill, on_delete=models.PROTECT, related_name="profile_skills"
    )
    order = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["profile", "skill"],
                name="aiproviders_profileskill_profile_skill",
            )
        ]
        ordering = ["order", "id"]

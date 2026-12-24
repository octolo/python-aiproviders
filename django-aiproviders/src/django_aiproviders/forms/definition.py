"""Admin forms for role, skill, and profile drafts."""

from __future__ import annotations

import json
from typing import Any

from aiproviders.definitions.exceptions import DefinitionValidationError
from aiproviders.definitions.validation import parse_profile, parse_role, parse_skill
from django import forms
from django_aiproviders.models import AssistantProfile, Role, Skill


class DefinitionAdminForm(forms.ModelForm):
    canonical_text = forms.CharField(
        widget=forms.Textarea(attrs={"rows": 24, "cols": 100}),
        required=True,
        label="Canonical JSON",
    )
    definition_kind = ""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        payload = self.instance.canonical if self.instance and self.instance.pk else {}
        if payload:
            self.fields["canonical_text"].initial = json.dumps(
                payload, ensure_ascii=False, indent=2, sort_keys=True
            )
        if self.instance and self.instance.status == "published":
            self.fields["canonical_text"].disabled = True

    def clean_canonical_text(self) -> dict[str, Any]:
        raw = self.cleaned_data["canonical_text"]
        if isinstance(raw, dict):
            payload = raw
        else:
            try:
                payload = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise forms.ValidationError("Canonical JSON is invalid") from exc
        if not isinstance(payload, dict):
            raise forms.ValidationError("Canonical JSON must be an object")
        try:
            return _parse_kind(self.definition_kind, payload)
        except DefinitionValidationError as exc:
            raise forms.ValidationError(str(exc)) from exc


class RoleAdminForm(DefinitionAdminForm):
    definition_kind = "role"

    class Meta:
        model = Role
        fields = ["namespace", "canonical_text"]


class SkillAdminForm(DefinitionAdminForm):
    definition_kind = "skill"

    class Meta:
        model = Skill
        fields = ["namespace", "canonical_text"]


class AssistantProfileAdminForm(DefinitionAdminForm):
    definition_kind = "profile"

    class Meta:
        model = AssistantProfile
        fields = ["namespace", "canonical_text"]


def _parse_kind(kind: str, payload: dict[str, Any]) -> dict[str, Any]:
    if kind == "role":
        parse_role(payload)
    elif kind == "skill":
        parse_skill(payload)
    elif kind == "profile":
        parse_profile(payload)
    else:
        raise DefinitionValidationError(f"Unknown definition kind {kind!r}")
    return payload

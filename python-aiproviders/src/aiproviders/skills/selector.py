"""Select zero or one authorized skill from a short catalog."""

from __future__ import annotations

import math
from typing import Any

from aiproviders.definitions.contracts import SkillSpec
from aiproviders.definitions.exceptions import SkillSelectionError


class SkillSelector:
    def catalog(
        self, skills: tuple[SkillSpec, ...] | list[SkillSpec]
    ) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for skill in skills:
            required = []
            schema = skill.input_schema
            if schema is not None:
                required = [str(item) for item in schema.get("required") or []]
            items.append(
                {
                    "slug": skill.slug,
                    "version": skill.version,
                    "name": skill.name,
                    "description": skill.description,
                    "required_inputs": required,
                }
            )
        return items

    def select(
        self,
        provider: Any,
        *,
        instruction: str,
        candidates: tuple[SkillSpec, ...] | list[SkillSpec],
        conversation: list[dict[str, Any]] | None = None,
        context: dict[str, Any] | None = None,
        min_confidence: float = 0.0,
        allow_no_skill: bool = True,
        tier: str | None = "light",
        model: str | None = None,
    ) -> tuple[SkillSpec | None, float]:
        catalog = self.catalog(candidates)
        payload: dict[str, Any] = {
            "type": "skill_selector",
            "instruction": instruction,
            "conversation": conversation,
            "context": context,
            "skill_catalog": catalog,
            "output_type": "json",
            "tier": tier or "light",
        }
        if model:
            payload["model"] = model
        raw = provider._call_llm(payload)
        skill, confidence = self.validate(raw, candidates)
        if skill is None:
            if allow_no_skill:
                return None, confidence
            raise SkillSelectionError("No skill was selected")
        if confidence < min_confidence:
            if allow_no_skill:
                return None, confidence
            raise SkillSelectionError("Skill selection confidence is too low")
        return skill, confidence

    def validate(
        self,
        raw: Any,
        candidates: tuple[SkillSpec, ...] | list[SkillSpec],
    ) -> tuple[SkillSpec | None, float]:
        if not isinstance(raw, dict):
            raise SkillSelectionError("Skill selector response must be a JSON object")
        confidence = raw.get("confidence")
        if isinstance(confidence, bool) or not isinstance(confidence, (int, float)):
            raise SkillSelectionError("Skill selection confidence is invalid")
        score = float(confidence)
        if not math.isfinite(score) or score < 0 or score > 1:
            raise SkillSelectionError("Skill selection confidence is invalid")
        slug = raw.get("skill_slug")
        version = raw.get("skill_version")
        if slug in (None, "") and version in (None, ""):
            return None, score
        if not isinstance(slug, str) or not slug.strip():
            raise SkillSelectionError("Skill selector returned an unknown skill")
        if isinstance(version, bool) or not isinstance(version, int):
            raise SkillSelectionError("Skill selector returned an unknown skill")
        parsed_version = version
        for skill in candidates:
            if skill.slug == slug and skill.version == parsed_version:
                return skill, score
        raise SkillSelectionError("Skill selector returned an unauthorized skill")

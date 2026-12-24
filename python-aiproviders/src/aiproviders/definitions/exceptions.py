"""Typed errors for definition loading, lookup, and policy resolution."""

from __future__ import annotations


class DefinitionError(ValueError):
    """A role, skill, or profile definition cannot be used."""


class DefinitionValidationError(DefinitionError):
    """The document failed structural or semantic validation."""


class DefinitionNotFoundError(DefinitionError):
    """No visible definition matches the requested reference."""


class DefinitionUnavailableError(DefinitionError):
    """The definition exists but is unpublished, retired, or inactive."""


class DefinitionConflictError(DefinitionError):
    """The same identity was loaded with two different contents."""


class DefinitionAccessError(DefinitionError):
    """The current scope cannot read the requested definition."""


class PolicyResolutionError(DefinitionError):
    """The effective assistant policy cannot be constructed."""


class SkillSelectionError(DefinitionError):
    """The skill selector returned an unusable or unauthorized choice."""


class InvalidSkillInputError(DefinitionError):
    """Structured skill_input failed validation."""

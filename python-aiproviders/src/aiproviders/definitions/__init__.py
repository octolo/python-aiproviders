"""Role, skill, and assistant profile definitions."""

from aiproviders.definitions.contracts import (
    AssistantProfileSpec,
    DefinitionRef,
    DefinitionScope,
    ResolvedAssistant,
    ResolvedSkill,
    RoleSpec,
    SkillSpec,
    SkillStepSpec,
)
from aiproviders.definitions.exceptions import (
    DefinitionAccessError,
    DefinitionConflictError,
    DefinitionError,
    DefinitionNotFoundError,
    DefinitionUnavailableError,
    DefinitionValidationError,
    InvalidSkillInputError,
    PolicyResolutionError,
    SkillSelectionError,
)
from aiproviders.definitions.filesystem import FilesystemRegistry
from aiproviders.definitions.registry import InMemoryRegistry
from aiproviders.definitions.resolver import ProfileResolver

__all__ = [
    "AssistantProfileSpec",
    "DefinitionAccessError",
    "DefinitionConflictError",
    "DefinitionError",
    "DefinitionNotFoundError",
    "DefinitionRef",
    "DefinitionScope",
    "DefinitionUnavailableError",
    "DefinitionValidationError",
    "FilesystemRegistry",
    "InMemoryRegistry",
    "InvalidSkillInputError",
    "PolicyResolutionError",
    "ProfileResolver",
    "ResolvedAssistant",
    "ResolvedSkill",
    "RoleSpec",
    "SkillSelectionError",
    "SkillSpec",
    "SkillStepSpec",
]

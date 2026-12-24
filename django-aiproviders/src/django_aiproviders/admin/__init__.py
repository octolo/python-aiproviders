"""Admin for django_aiproviders."""

from .conversation import ConversationAdmin, ConversationSummaryAdmin, MessageAdmin
from .definition import AssistantProfileAdmin, RoleAdmin, SkillAdmin
from .handle import HandleAdmin
from .provider import ProviderAdmin

__all__ = [
    "AssistantProfileAdmin",
    "ConversationAdmin",
    "ConversationSummaryAdmin",
    "HandleAdmin",
    "MessageAdmin",
    "ProviderAdmin",
    "RoleAdmin",
    "SkillAdmin",
]

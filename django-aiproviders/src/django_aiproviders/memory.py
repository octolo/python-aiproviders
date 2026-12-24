"""Django ORM implementation of MemoryStore."""

from __future__ import annotations

from typing import Any

from aiproviders.memory import ConversationAccessError
from django.db import transaction
from django.db.models import Max

from .models import Conversation, ConversationSummary, Message
from .scope import ConversationScope, scope_matches


class DjangoMemoryStore:
    """Persist conversations and messages. Scope is checked on every call."""

    def create_conversation(
        self,
        *,
        scope: ConversationScope,
        title: str = "",
    ) -> Conversation:
        if scope.owner_id is None:
            raise ConversationAccessError("Conversation owner is required")
        return Conversation.objects.create(
            title=title,
            owner_id=scope.owner_id,
            scope=scope.scope,
        )

    def get_conversation(
        self, conversation_id: str, scope: ConversationScope
    ) -> Conversation:
        conversation = Conversation.objects.filter(pk=conversation_id).first()
        if conversation is None or not scope_matches(conversation, scope):
            raise ConversationAccessError("Conversation is not available in this scope")
        return conversation

    def list_conversations(self, scope: ConversationScope) -> list[Conversation]:
        if scope.owner_id is None:
            raise ConversationAccessError("Conversation owner is required")
        return list(
            Conversation.objects.filter(
                owner_id=scope.owner_id, scope=scope.scope
            ).exclude(status="archived")
        )

    def append_message(
        self, conversation_id: str, message: dict[str, Any], *, scope: ConversationScope
    ) -> Message:
        role = str(message.get("role") or "").strip()
        if role not in {"user", "assistant", "system"}:
            raise ValueError(f"Unsupported message role: {role}")
        with transaction.atomic():
            conversation = (
                Conversation.objects.select_for_update()
                .filter(pk=conversation_id)
                .first()
            )
            if conversation is None or not scope_matches(conversation, scope):
                raise ConversationAccessError(
                    "Conversation is not available in this scope"
                )
            last = (
                Message.objects.filter(conversation=conversation).aggregate(
                    Max("sequence")
                )["sequence__max"]
                or 0
            )
            item = Message.objects.create(
                conversation=conversation,
                sequence=last + 1,
                role=role,
                content=str(message.get("content") or ""),
                status=str(message.get("status") or "complete"),
                metadata=dict(message.get("metadata") or {}),
                producing_handle=message.get("producing_handle"),
            )
            conversation.version += 1
            conversation.save(update_fields=["version", "updated_at"])
            return item

    def load_messages(
        self,
        conversation_id: str,
        *,
        after_seq: int | None = None,
        through_seq: int | None = None,
        scope: ConversationScope,
    ) -> list[dict[str, Any]]:
        conversation = self.get_conversation(conversation_id, scope)
        queryset = Message.objects.filter(conversation=conversation)
        if after_seq is not None:
            queryset = queryset.filter(sequence__gt=after_seq)
        if through_seq is not None:
            queryset = queryset.filter(sequence__lte=through_seq)
        return [_message_payload(item) for item in queryset]

    def latest_summary(
        self, conversation_id: str, *, scope: ConversationScope
    ) -> dict[str, Any] | None:
        conversation = self.get_conversation(conversation_id, scope)
        summary = (
            ConversationSummary.objects.filter(
                conversation=conversation, status="complete"
            )
            .order_by("-covered_through_seq", "-created_at")
            .first()
        )
        if summary is None:
            return None
        return {
            "id": str(summary.id),
            "conversation_id": str(conversation.id),
            "covered_from_seq": summary.covered_from_seq,
            "covered_through_seq": summary.covered_through_seq,
            "content": summary.content,
            "source_version": summary.source_version,
            "status": summary.status,
        }

    def save_summary(
        self,
        summary: dict[str, Any],
        *,
        expected_version: int,
        scope: ConversationScope,
    ) -> ConversationSummary:
        with transaction.atomic():
            conversation = (
                Conversation.objects.select_for_update()
                .filter(pk=summary["conversation_id"])
                .first()
            )
            if conversation is None or not scope_matches(conversation, scope):
                raise ConversationAccessError(
                    "Conversation is not available in this scope"
                )
            if conversation.version != expected_version:
                raise ValueError("Conversation version is stale")
            previous = (
                ConversationSummary.objects.select_for_update()
                .filter(conversation=conversation, status="complete")
                .order_by("-covered_through_seq", "-created_at")
                .first()
            )
            covered_through = int(summary["covered_through_seq"])
            if previous is not None and previous.covered_through_seq >= covered_through:
                return previous
            expected_through = summary.get("expected_covered_through")
            if (
                expected_through is not None
                and previous is not None
                and previous.covered_through_seq != int(expected_through)
            ):
                raise ValueError("Summary coverage is stale")
            return ConversationSummary.objects.create(
                conversation=conversation,
                covered_from_seq=int(summary.get("covered_from_seq") or 1),
                covered_through_seq=int(summary["covered_through_seq"]),
                content=str(summary.get("content") or ""),
                previous_summary=previous,
                source_version=conversation.version,
                status=str(summary.get("status") or "complete"),
                prompt_version=str(summary.get("prompt_version") or ""),
                provider=str(summary.get("provider") or ""),
                model_name=str(summary.get("model_name") or ""),
                usage=summary.get("usage"),
            )

    def hide_message(
        self, conversation_id: str, sequence: int, *, scope: ConversationScope
    ) -> None:
        with transaction.atomic():
            conversation = (
                Conversation.objects.select_for_update()
                .filter(pk=conversation_id)
                .first()
            )
            if conversation is None or not scope_matches(conversation, scope):
                raise ConversationAccessError(
                    "Conversation is not available in this scope"
                )
            Message.objects.filter(conversation=conversation, sequence=sequence).update(
                status="hidden"
            )
            ConversationSummary.objects.filter(
                conversation=conversation,
                covered_from_seq__lte=sequence,
                covered_through_seq__gte=sequence,
                status="complete",
            ).update(status="invalid")
            conversation.version += 1
            conversation.save(update_fields=["version", "updated_at"])


def _message_payload(item: Message) -> dict[str, Any]:
    return {
        "id": str(item.id),
        "conversation_id": str(item.conversation_id),
        "sequence": item.sequence,
        "role": item.role,
        "content": item.content,
        "status": item.status,
        "metadata": item.metadata,
    }

"""In-memory conversation store for tests, CLI, and ephemeral agents."""

from __future__ import annotations

from copy import deepcopy
from typing import Any
from uuid import uuid4


class ConversationAccessError(PermissionError):
    """The caller cannot read or write this conversation."""


class InMemoryStore:
    """Process-local MemoryStore. Scope must match the conversation owner."""

    def __init__(self) -> None:
        self._conversations: dict[str, dict[str, Any]] = {}
        self._messages: dict[str, list[dict[str, Any]]] = {}
        self._summaries: dict[str, list[dict[str, Any]]] = {}

    def create_conversation(
        self,
        *,
        scope: Any,
        title: str = "",
        conversation_id: str | None = None,
    ) -> dict[str, Any]:
        owner_id, scope_name = _scope_parts(scope)
        if owner_id is None:
            raise ConversationAccessError("Conversation owner is required")
        conversation_id = conversation_id or uuid4().hex
        record = {
            "id": conversation_id,
            "title": title,
            "owner_id": owner_id,
            "scope": scope_name,
            "status": "idle",
            "version": 1,
        }
        self._conversations[conversation_id] = record
        self._messages[conversation_id] = []
        self._summaries[conversation_id] = []
        return deepcopy(record)

    def get_conversation(self, conversation_id: str, scope: Any) -> dict[str, Any]:
        record = self._conversations.get(str(conversation_id))
        if record is None:
            raise KeyError(conversation_id)
        _assert_scope(record, scope)
        return deepcopy(record)

    def append_message(
        self, conversation_id: str, message: dict[str, Any], *, scope: Any
    ) -> dict[str, Any]:
        conversation = self.get_conversation(conversation_id, scope)
        role = str(message.get("role") or "").strip()
        if role not in {"user", "assistant", "system"}:
            raise ValueError(f"Unsupported message role: {role}")
        stored = self._messages[conversation["id"]]
        sequence = (stored[-1]["sequence"] + 1) if stored else 1
        item = {
            "id": str(message.get("id") or uuid4().hex),
            "conversation_id": conversation["id"],
            "sequence": sequence,
            "role": role,
            "content": str(message.get("content") or ""),
            "status": str(message.get("status") or "complete"),
            "metadata": dict(message.get("metadata") or {}),
        }
        stored.append(item)
        self._conversations[conversation["id"]]["version"] = conversation["version"] + 1
        return deepcopy(item)

    def load_messages(
        self,
        conversation_id: str,
        *,
        after_seq: int | None = None,
        through_seq: int | None = None,
        scope: Any,
    ) -> list[dict[str, Any]]:
        self.get_conversation(conversation_id, scope)
        messages = []
        for item in self._messages[str(conversation_id)]:
            if after_seq is not None and item["sequence"] <= after_seq:
                continue
            if through_seq is not None and item["sequence"] > through_seq:
                continue
            messages.append(deepcopy(item))
        return messages

    def latest_summary(
        self, conversation_id: str, *, scope: Any
    ) -> dict[str, Any] | None:
        self.get_conversation(conversation_id, scope)
        summaries = self._summaries[str(conversation_id)]
        if not summaries:
            return None
        return deepcopy(summaries[-1])

    def save_summary(
        self, summary: dict[str, Any], *, expected_version: int, scope: Any
    ) -> dict[str, Any]:
        conversation_id = str(summary.get("conversation_id") or "")
        conversation = self.get_conversation(conversation_id, scope)
        if conversation["version"] != expected_version:
            raise ValueError("Conversation version is stale")
        stored = {
            "id": str(summary.get("id") or uuid4().hex),
            "conversation_id": conversation_id,
            "covered_from_seq": int(summary.get("covered_from_seq") or 1),
            "covered_through_seq": int(summary["covered_through_seq"]),
            "content": str(summary.get("content") or ""),
            "source_version": conversation["version"],
            "status": str(summary.get("status") or "complete"),
        }
        self._summaries[conversation_id].append(stored)
        return deepcopy(stored)


def _scope_parts(scope: Any) -> tuple[Any, str]:
    if isinstance(scope, dict):
        return scope.get("owner_id"), str(scope.get("scope") or "")
    return getattr(scope, "owner_id", None), str(getattr(scope, "scope", "") or "")


def _assert_scope(record: dict[str, Any], scope: Any) -> None:
    owner_id, scope_name = _scope_parts(scope)
    if record.get("owner_id") is None or owner_id is None:
        raise ConversationAccessError("Conversation owner is required")
    if (
        record.get("owner_id") != owner_id
        or str(record.get("scope") or "") != scope_name
    ):
        raise ConversationAccessError("Conversation is not available in this scope")

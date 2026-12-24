"""Create conversations and run one idempotent turn at a time."""

from __future__ import annotations

import builtins
import uuid
from typing import Any

from aiproviders.helpers import prompt as prompt_ai
from aiproviders.memory import ConversationAccessError
from django.conf import settings
from django.db import transaction

from django_aiproviders.memory import DjangoMemoryStore
from django_aiproviders.models import Conversation, Handle, Message
from django_aiproviders.scope import ConversationScope
from django_aiproviders.services.summarization import SummarizationService
from django_aiproviders.traces import record_handle


class ConversationConflict(RuntimeError):
    """The conversation already has an active run."""


class ConversationService:
    def __init__(
        self,
        store: DjangoMemoryStore | None = None,
        summarizer: SummarizationService | None = None,
    ) -> None:
        self.store = store or DjangoMemoryStore()
        self.summarizer = summarizer or SummarizationService(self.store)

    def create(self, scope: ConversationScope, *, title: str = "") -> Conversation:
        limit = getattr(settings, "AIPROVIDERS_MAX_CONVERSATIONS_PER_USER", None)
        if limit is not None and scope.owner_id is not None:
            current = (
                Conversation.objects.filter(owner_id=scope.owner_id)
                .exclude(status="archived")
                .count()
            )
            if current >= int(limit):
                raise ConversationAccessError("Conversation quota exceeded")
        return self.store.create_conversation(scope=scope, title=title)

    def list(self, scope: ConversationScope) -> builtins.list[Conversation]:
        return self.store.list_conversations(scope)

    def get(self, conversation_id: str, scope: ConversationScope) -> Conversation:
        return self.store.get_conversation(conversation_id, scope)

    def messages(
        self,
        conversation_id: str,
        scope: ConversationScope,
        *,
        after_seq: int | None = None,
        through_seq: int | None = None,
        limit: int | None = None,
    ) -> builtins.list[dict[str, Any]]:
        messages = self.store.load_messages(
            conversation_id,
            after_seq=after_seq,
            through_seq=through_seq,
            scope=scope,
        )
        if limit is None:
            return messages
        return messages[: max(1, int(limit))]

    def rename(
        self, conversation_id: str, scope: ConversationScope, *, title: str
    ) -> Conversation:
        conversation = self.store.get_conversation(conversation_id, scope)
        conversation.title = title
        conversation.save(update_fields=["title", "updated_at"])
        return conversation

    def archive(self, conversation_id: str, scope: ConversationScope) -> Conversation:
        conversation = self.store.get_conversation(conversation_id, scope)
        conversation.status = "archived"
        conversation.save(update_fields=["status", "updated_at"])
        return conversation

    def delete(self, conversation_id: str, scope: ConversationScope) -> None:
        conversation = self.store.get_conversation(conversation_id, scope)
        conversation.delete()

    def hide_message(
        self, conversation_id: str, sequence: int, scope: ConversationScope
    ) -> None:
        self.store.hide_message(conversation_id, sequence, scope=scope)

    def send_message(
        self,
        conversation_id: str,
        scope: ConversationScope,
        *,
        content: str,
        request_id: str = "",
        backend: str | None = None,
        first: bool = True,
        context: dict[str, Any] | None = None,
        compare: bool = False,
    ) -> dict[str, Any]:
        conversation = self.store.get_conversation(conversation_id, scope)
        replay = _existing_turn(conversation, request_id)
        if replay is not None:
            return replay
        _enforce_message_quota(conversation)
        prompt_history, pack_meta = self.summarizer.pack_for_turn(
            conversation,
            scope,
            instruction=content,
            backend=backend,
        )
        locked, user_message = self._begin_turn(
            conversation, scope, content=content
        )
        run_id = uuid.uuid4().hex
        try:
            results = prompt_ai(
                content,
                **_prompt_kwargs(
                    prompt_history,
                    first=first,
                    compare=compare,
                    backend=backend,
                    context=context,
                ),
            )
        except Exception as exc:
            self._fail_run(locked, user_message, request_id, run_id, str(exc))
            raise
        return self._finish_turn(
            locked,
            user_message,
            scope,
            content=content,
            request_id=request_id,
            run_id=run_id,
            backend=backend,
            context=context,
            prompt_history=prompt_history,
            pack_meta=pack_meta,
            results=results,
            compare=compare,
        )

    def _begin_turn(
        self,
        conversation: Conversation,
        scope: ConversationScope,
        *,
        content: str,
    ) -> tuple[Conversation, Any]:
        with transaction.atomic():
            locked = (
                Conversation.objects.select_for_update()
                .filter(pk=conversation.pk)
                .first()
            )
            if locked is None:
                raise ConversationAccessError(
                    "Conversation is not available in this scope"
                )
            if locked.status == "running":
                raise ConversationConflict(
                    "A run is already active on this conversation"
                )
            if locked.status == "archived":
                raise ConversationAccessError("Conversation is archived")
            user_message = self.store.append_message(
                str(locked.id),
                {"role": "user", "content": content},
                scope=scope,
            )
            locked.status = "running"
            locked.save(update_fields=["status", "updated_at"])
            if not locked.title:
                locked.title = content[:80]
                locked.save(update_fields=["title", "updated_at"])
        return locked, user_message

    def _finish_turn(
        self,
        locked: Conversation,
        user_message: Any,
        scope: ConversationScope,
        *,
        content: str,
        request_id: str,
        run_id: str,
        backend: str | None,
        context: dict[str, Any] | None,
        prompt_history: builtins.list[dict[str, str]],
        pack_meta: dict[str, Any],
        results: builtins.list[dict[str, Any]],
        compare: bool,
    ) -> dict[str, Any]:
        parsed = _parse_turn_result(results, backend)
        handle = record_handle(
            instruction=content,
            conversation=prompt_history,
            context=context,
            provider_name=parsed["provider_name"],
            model_name=parsed["model_name"],
            usage=parsed["usage"],
            response={
                "content": parsed["answer"],
                "error": parsed["error"],
                "raw": parsed["payload"],
                "traces": parsed["traces"],
            },
            conversation_ref=locked,
            triggering_message=user_message,
            run_id=run_id,
            request_id=request_id,
            status="failed" if parsed["error"] or not parsed["answer"] else "completed",
            error={"message": parsed["error"]} if parsed["error"] else {},
        )
        if parsed["error"] or not parsed["answer"]:
            self._unlock(locked, status="idle")
            return {
                "conversation_id": str(locked.id),
                "run_id": run_id,
                "request_id": request_id,
                "handle_id": handle.pk if handle else None,
                "content": parsed["answer"],
                "usage": parsed["usage"],
                "error": parsed["error"] or "empty response",
                "status": "failed",
            }
        assistant = self.store.append_message(
            str(locked.id),
            {
                "role": "assistant",
                "content": parsed["answer"],
                "producing_handle": handle,
            },
            scope=scope,
        )
        self._unlock(locked, status="idle")
        locked.refresh_from_db()
        summary_usage = None
        try:
            summary_usage = self.summarizer.compact(locked, scope, backend=backend)
        except Exception:  # noqa: BLE001
            summary_usage = None
        return {
            "conversation_id": str(locked.id),
            "run_id": run_id,
            "request_id": request_id,
            "handle_id": handle.pk if handle else None,
            "message_id": str(assistant.id),
            "content": parsed["answer"],
            "usage": parsed["usage"],
            "summary_usage": summary_usage or pack_meta.get("summary_usage"),
            "budget_alert": pack_meta.get("budget_alert"),
            "error": None,
            "status": "completed",
            "alternatives": _alternatives(results) if compare else [],
        }

    def _fail_run(
        self,
        conversation: Conversation,
        user_message: Any,
        request_id: str,
        run_id: str,
        error: str,
    ) -> None:
        record_handle(
            instruction=user_message.content,
            conversation_ref=conversation,
            triggering_message=user_message,
            run_id=run_id,
            request_id=request_id,
            status="failed",
            error={"message": error},
            response={"error": error},
        )
        self._unlock(conversation, status="idle")

    def _unlock(self, conversation: Conversation, *, status: str) -> None:
        Conversation.objects.filter(pk=conversation.pk).update(status=status)


def _enforce_message_quota(conversation: Conversation) -> None:
    max_messages = getattr(settings, "AIPROVIDERS_MAX_MESSAGES_PER_CONVERSATION", None)
    if max_messages is None:
        return
    count = Message.objects.filter(conversation=conversation).count()
    if count >= int(max_messages):
        raise ConversationAccessError("Message quota exceeded")


def _existing_turn(
    conversation: Conversation, request_id: str
) -> dict[str, Any] | None:
    if not request_id:
        return None
    existing = Handle.objects.filter(
        conversation_ref=conversation, request_id=request_id
    ).first()
    if existing is None:
        return None
    return _replay(existing)


def _prompt_kwargs(
    prompt_history: list[dict[str, str]],
    *,
    first: bool,
    compare: bool,
    backend: str | None,
    context: dict[str, Any] | None,
) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "first": first and not compare,
        "conversation": prompt_history or None,
    }
    allowed = getattr(settings, "AIPROVIDERS_ALLOWED_PROVIDERS", None)
    if allowed:
        kwargs["allowed_providers"] = allowed
    if backend:
        kwargs["attribute_search"] = {"name": backend}
    if context:
        kwargs["context"] = context
    return kwargs


def _parse_turn_result(
    results: list[dict[str, Any]], backend: str | None
) -> dict[str, Any]:
    first_result = results[0] if results else {}
    payload = first_result.get("result")
    if payload is None and first_result.get("provider") is not None:
        try:
            payload = first_result["provider"].response("prompt", output_format="json")
        except Exception:  # noqa: BLE001
            payload = None
    from django_aiproviders.views.prompt import _extract_content_and_usage

    answer, usage = _extract_content_and_usage(payload) if payload else ("", None)
    provider = first_result.get("provider")
    model_name = ""
    if provider is not None:
        model_name = str(
            getattr(provider, "default_model", "")
            or getattr(provider, "active_model", "")
            or ""
        )
    traces = list(payload.get("traces") or []) if isinstance(payload, dict) else []
    return {
        "answer": answer,
        "usage": usage,
        "error": first_result.get("error"),
        "provider_name": str(first_result.get("name") or backend or ""),
        "model_name": model_name,
        "payload": payload,
        "traces": traces,
    }


def _alternatives(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    items = []
    for item in results:
        payload = item.get("result")
        items.append(
            {
                "name": item.get("name") or "",
                "error": item.get("error"),
                "response_time": item.get("response_time"),
                "has_result": payload is not None,
            }
        )
    return items


def _replay(handle: Handle) -> dict[str, Any]:
    response = handle.response if isinstance(handle.response, dict) else {}
    return {
        "conversation_id": str(handle.conversation_ref_id or ""),
        "run_id": handle.run_id,
        "request_id": handle.request_id,
        "handle_id": handle.pk,
        "content": response.get("content") or "",
        "usage": {
            "input_tokens": handle.input_tokens,
            "output_tokens": handle.output_tokens,
            "total_tokens": handle.total_tokens,
        },
        "error": (handle.error or {}).get("message") or response.get("error"),
        "status": handle.status,
        "replayed": True,
    }

"""Create conversations and run one idempotent turn at a time."""

from __future__ import annotations

import builtins
import uuid
from typing import Any

from aiproviders.definitions.canonical import content_digest
from aiproviders.definitions.exceptions import DefinitionError, PolicyResolutionError
from aiproviders.exceptions import NoTokenError, PolicyDeniedError
from aiproviders.helpers import prompt as prompt_ai
from aiproviders.memory import ConversationAccessError
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from django_aiproviders.memory import DjangoMemoryStore
from django_aiproviders.models import Conversation, Handle, Message
from django_aiproviders.scope import ConversationScope, definition_scope_namespace
from django_aiproviders.services.assistants import (
    conversation_namespace,
    definition_refs_payload,
    ensure_pinned_profile,
    lookup_definition_rows,
    parse_skill_input,
    parse_skill_request,
    pin_profile,
    pin_skill_ref,
    public_definition_error,
    registry_for,
)
from django_aiproviders.services.summarization import (
    SummarizationService,
    add_usage,
    conversation_turn_budget,
    remaining_after_usage,
)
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

    def create(
        self,
        scope: ConversationScope,
        *,
        title: str = "",
        assistant_profile: Any = None,
    ) -> Conversation:
        limit = getattr(settings, "AIPROVIDERS_MAX_CONVERSATIONS_PER_USER", None)
        if limit is not None and scope.owner_id is not None:
            current = (
                Conversation.objects.filter(owner_id=scope.owner_id)
                .exclude(status="archived")
                .count()
            )
            if current >= int(limit):
                raise ConversationAccessError("Conversation quota exceeded")
        conversation = self.store.create_conversation(scope=scope, title=title)
        if assistant_profile in (None, ""):
            return conversation
        try:
            return pin_profile(
                conversation,
                assistant_profile,
                namespace=definition_scope_namespace(scope.scope),
            )
        except DefinitionError:
            conversation.delete()
            raise

    def attach_profile(
        self,
        conversation_id: str,
        scope: ConversationScope,
        assistant_profile: Any,
    ) -> Conversation:
        conversation = self.store.get_conversation(conversation_id, scope)
        if conversation.profile_slug:
            raise ConversationAccessError(
                "Conversation already has a pinned assistant profile"
            )
        return pin_profile(
            conversation,
            assistant_profile,
            namespace=definition_scope_namespace(scope.scope),
        )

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
        _ensure_conversation_idle(conversation)
        conversation.title = title
        conversation.save(update_fields=["title", "updated_at"])
        return conversation

    def archive(self, conversation_id: str, scope: ConversationScope) -> Conversation:
        conversation = self.store.get_conversation(conversation_id, scope)
        _ensure_conversation_idle(conversation)
        conversation.status = "archived"
        conversation.save(update_fields=["status", "updated_at"])
        return conversation

    def delete(self, conversation_id: str, scope: ConversationScope) -> None:
        conversation = self.store.get_conversation(conversation_id, scope)
        _ensure_conversation_idle(conversation)
        conversation.delete()

    def hide_message(
        self, conversation_id: str, sequence: int, scope: ConversationScope
    ) -> None:
        conversation = self.store.get_conversation(conversation_id, scope)
        _ensure_conversation_idle(conversation)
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
        skill: Any = None,
        skill_input: Any = None,
    ) -> dict[str, Any]:
        conversation = self.store.get_conversation(conversation_id, scope)
        request_skill = parse_skill_request(skill)
        parsed_input = parse_skill_input(skill_input)
        if not conversation.profile_slug and (request_skill or parsed_input):
            raise ConversationAccessError(
                "This conversation has no pinned assistant profile"
            )
        fingerprint = _request_fingerprint(
            content=content,
            backend=backend,
            first=first,
            compare=compare,
            context=context,
            skill=request_skill,
            skill_input=parsed_input,
        )
        begun = self._begin_turn(
            conversation,
            scope,
            content=content,
            request_id=request_id,
            request_skill=request_skill,
            skill_input=parsed_input,
            fingerprint=fingerprint,
            backend=backend,
            first=first,
            compare=compare,
            context=context,
        )
        if begun.get("replay") is not None:
            return begun["replay"]
        locked = begun["conversation"]
        user_message = begun["message"]
        run_id = begun["run_id"]
        prompt_skill = request_skill
        try:
            if locked.profile_slug:
                ensure_pinned_profile(locked, namespace=conversation_namespace(locked))
                prompt_skill = pin_skill_ref(
                    locked,
                    request_skill,
                    namespace=conversation_namespace(locked),
                )
            prompt_history, pack_meta = self.summarizer.pack_for_turn(
                locked,
                scope,
                instruction=content,
                backend=backend,
                messages=begun["messages"],
                through_seq=begun["through_seq"],
            )
            remaining = remaining_after_usage(
                conversation_turn_budget(locked),
                pack_meta.get("summary_usage"),
            )
            results = prompt_ai(
                content,
                **_prompt_kwargs(
                    prompt_history,
                    first=first,
                    compare=compare,
                    backend=backend,
                    context=context,
                    conversation=locked,
                    skill=prompt_skill,
                    skill_input=parsed_input,
                    budget=remaining,
                ),
            )
        except DefinitionError as exc:
            message = public_definition_error(exc)
            self._fail_run(locked, user_message, request_id, run_id, message)
            raise ConversationAccessError(message) from exc
        except (NoTokenError, PolicyResolutionError, PolicyDeniedError) as exc:
            message = str(exc)
            self._fail_run(locked, user_message, request_id, run_id, message)
            raise ConversationAccessError(message) from exc
        except Exception as exc:
            self._fail_run(locked, user_message, request_id, run_id, str(exc))
            raise
        try:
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
                request_skill=request_skill,
                skill_input=parsed_input,
            )
        except Exception as exc:
            self._fail_run(locked, user_message, request_id, run_id, str(exc))
            raise

    def _begin_turn(
        self,
        conversation: Conversation,
        scope: ConversationScope,
        *,
        content: str,
        request_id: str,
        request_skill: str | None = None,
        skill_input: dict[str, Any] | None = None,
        fingerprint: str = "",
        backend: str | None = None,
        first: bool = True,
        compare: bool = False,
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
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
            replay = _existing_turn(
                locked,
                request_id,
                content=content,
                request_skill=request_skill,
                skill_input=skill_input,
                fingerprint=fingerprint,
            )
            if replay is not None:
                return {"replay": replay}
            _enforce_message_quota(locked)
            if locked.status == "archived":
                raise ConversationAccessError("Conversation is archived")
            if locked.status == "running" and not _run_is_stale(locked):
                raise ConversationConflict(
                    "A run is already active on this conversation"
                )
            if locked.status == "running":
                Handle.objects.filter(conversation_ref=locked, status="running").update(
                    status="failed"
                )
            snapshot = self.store.load_messages(str(locked.id), scope=scope)
            through_seq = int(snapshot[-1]["sequence"]) if snapshot else 0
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
            run_id = uuid.uuid4().hex
            Handle.objects.create(
                instruction=content,
                conversation_ref=locked,
                triggering_message=user_message,
                run_id=run_id,
                request_id=request_id or "",
                request_fingerprint=fingerprint,
                status="running",
                model_name="pending",
                assistant_profile=locked.assistant_profile,
                definition_refs={
                    "request_skill": request_skill,
                    "skill_input": skill_input or {},
                    "backend": backend,
                    "first": first,
                    "compare": compare,
                    "context": context or {},
                },
            )
        return {
            "conversation": locked,
            "message": user_message,
            "messages": snapshot,
            "through_seq": through_seq,
            "run_id": run_id,
            "replay": None,
        }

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
        request_skill: str | None = None,
        skill_input: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        parsed = _parse_turn_result(results, backend)
        run_status = parsed["status"]
        if run_status in {"requires_input", "requires_skill_selection"}:
            parsed["answer"] = parsed["answer"] or _functional_message(
                run_status, parsed
            )
        elif parsed["error"] or not parsed["answer"]:
            run_status = "failed"
        committed = self._commit_turn(
            locked,
            user_message,
            scope,
            content=content,
            request_id=request_id,
            run_id=run_id,
            context=context,
            prompt_history=prompt_history,
            parsed=parsed,
            run_status=run_status,
            request_skill=request_skill,
            skill_input=skill_input,
        )
        if committed.get("stale"):
            return committed["response"]
        handle = committed["handle"]
        assistant = committed["assistant"]
        response = _turn_response(
            locked,
            run_id=run_id,
            request_id=request_id,
            handle=handle,
            assistant=assistant,
            parsed=parsed,
            run_status=run_status,
            compare=compare,
            results=results,
            pack_meta=pack_meta,
        )
        if run_status == "failed" or run_status in {
            "requires_input",
            "requires_skill_selection",
        }:
            return response
        return self._compact_after_turn(
            locked,
            scope,
            backend=backend,
            pack_meta=pack_meta,
            parsed=parsed,
            response=response,
        )

    def _compact_after_turn(
        self,
        locked: Conversation,
        scope: ConversationScope,
        *,
        backend: str | None,
        pack_meta: dict[str, Any],
        parsed: dict[str, Any],
        response: dict[str, Any],
    ) -> dict[str, Any]:
        locked.refresh_from_db()
        remaining = remaining_after_usage(
            remaining_after_usage(
                conversation_turn_budget(locked),
                pack_meta.get("summary_usage"),
            ),
            parsed.get("usage") if isinstance(parsed.get("usage"), dict) else None,
        )
        independent = bool(
            (locked.policy or {}).get("summary_budget_independent")
            if isinstance(locked.policy, dict)
            else False
        )
        remaining_ok = (
            remaining.get("max_tokens") != 0 and remaining.get("max_cost") != 0
        )
        summary_usage = None
        try:
            if independent or remaining_ok:
                summary_usage = self.summarizer.compact(
                    locked,
                    scope,
                    backend=backend,
                    remaining=None if independent else remaining,
                )
        except Exception:  # noqa: BLE001
            summary_usage = None
        pre_usage = pack_meta.get("summary_usage")
        business_usage = (
            parsed.get("usage") if isinstance(parsed.get("usage"), dict) else None
        )
        response["summary_usage"] = add_usage(pre_usage, summary_usage) or pre_usage
        response["turn_usage"] = add_usage(
            add_usage(pre_usage, business_usage),
            None if independent else summary_usage,
        )
        if independent and summary_usage:
            response["summary_budget"] = "independent"
        response["budget_alert"] = pack_meta.get("budget_alert")
        return response

    def _commit_turn(
        self,
        locked: Conversation,
        user_message: Any,
        scope: ConversationScope,
        *,
        content: str,
        request_id: str,
        run_id: str,
        context: dict[str, Any] | None,
        prompt_history: builtins.list[dict[str, str]],
        parsed: dict[str, Any],
        run_status: str,
        request_skill: str | None = None,
        skill_input: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with transaction.atomic():
            current = (
                Conversation.objects.select_for_update().filter(pk=locked.pk).first()
            )
            if current is None or not _owns_run(current, run_id):
                return {
                    "stale": True,
                    "handle": None,
                    "assistant": None,
                    "response": {
                        "conversation_id": str(locked.id),
                        "run_id": run_id,
                        "request_id": request_id,
                        "handle_id": None,
                        "content": parsed["answer"],
                        "usage": parsed["usage"],
                        "error": "stale run",
                        "status": "failed",
                    },
                }
            handle = _finalize_handle(
                locked,
                run_id,
                instruction=content,
                conversation_history=prompt_history,
                context=context,
                parsed=parsed,
                request_id=request_id,
                user_message=user_message,
                status=run_status,
            )
            _store_definition_refs(
                handle,
                current,
                parsed,
                request_skill=request_skill,
                skill_input=skill_input,
            )
            assistant = None
            if run_status != "failed":
                assistant = self.store.append_message(
                    str(locked.id),
                    {
                        "role": "assistant",
                        "content": parsed["answer"],
                        "producing_handle": handle,
                    },
                    scope=scope,
                )
            current.status = "idle"
            current.save(update_fields=["status", "updated_at"])
        return {"stale": False, "handle": handle, "assistant": assistant}

    def _fail_run(
        self,
        conversation: Conversation,
        user_message: Any,
        request_id: str,
        run_id: str,
        error: str,
    ) -> None:
        handle = Handle.objects.filter(
            conversation_ref=conversation, run_id=run_id
        ).first()
        if handle is not None:
            handle.status = "failed"
            handle.error = {"message": error}
            handle.response = {"error": error}
            handle.save(update_fields=["status", "error", "response", "updated_at"])
        else:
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
        self._unlock(conversation, status="idle", run_id=run_id)

    def _unlock(
        self, conversation: Conversation, *, status: str, run_id: str = ""
    ) -> None:
        with transaction.atomic():
            locked = (
                Conversation.objects.select_for_update()
                .filter(pk=conversation.pk)
                .first()
            )
            if locked is None:
                return
            if run_id and not _owns_run(locked, run_id):
                return
            locked.status = status
            locked.save(update_fields=["status", "updated_at"])


def _enforce_message_quota(conversation: Conversation) -> None:
    max_messages = getattr(settings, "AIPROVIDERS_MAX_MESSAGES_PER_CONVERSATION", None)
    if max_messages is None:
        return
    count = Message.objects.filter(conversation=conversation).count()
    if count >= int(max_messages):
        raise ConversationAccessError("Message quota exceeded")


def _existing_turn(
    conversation: Conversation,
    request_id: str,
    *,
    content: str = "",
    request_skill: str | None = None,
    skill_input: dict[str, Any] | None = None,
    fingerprint: str = "",
) -> dict[str, Any] | None:
    if not request_id:
        return None
    existing = Handle.objects.filter(
        conversation_ref=conversation, request_id=request_id
    ).first()
    if existing is None:
        return None
    if existing.status == "running":
        raise ConversationConflict("A run is already active on this conversation")
    stored = str(existing.request_fingerprint or "")
    if stored:
        if stored != fingerprint:
            raise ConversationConflict(
                "request_id was already used with a different payload"
            )
        return _replay(existing)
    refs = (
        existing.definition_refs if isinstance(existing.definition_refs, dict) else {}
    )
    if existing.instruction != content or refs.get("request_skill") != request_skill:
        raise ConversationConflict(
            "request_id was already used with a different payload"
        )
    if (refs.get("skill_input") or {}) != (skill_input or {}):
        raise ConversationConflict(
            "request_id was already used with a different payload"
        )
    return _replay(existing)


def _request_fingerprint(
    *,
    content: str,
    backend: str | None,
    first: bool,
    compare: bool,
    context: dict[str, Any] | None,
    skill: str | None,
    skill_input: dict[str, Any] | None,
) -> str:
    return content_digest(
        {
            "content": content,
            "backend": backend,
            "first": first,
            "compare": compare,
            "context": context or {},
            "skill": skill,
            "skill_input": skill_input or {},
        }
    )


def _ensure_conversation_idle(conversation: Conversation) -> None:
    if conversation.status == "running":
        raise ConversationConflict("A run is already active on this conversation")


def _prompt_kwargs(
    prompt_history: list[dict[str, str]],
    *,
    first: bool,
    compare: bool,
    backend: str | None,
    context: dict[str, Any] | None,
    conversation: Conversation | None = None,
    skill: str | None = None,
    skill_input: dict[str, Any] | None = None,
    budget: dict[str, Any] | None = None,
) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "first": first and not compare,
        "conversation": prompt_history or None,
    }
    allowed = getattr(settings, "AIPROVIDERS_ALLOWED_PROVIDERS", None)
    if allowed is not None:
        kwargs["allowed_providers"] = allowed
    if conversation is not None:
        policy = conversation.policy if isinstance(conversation.policy, dict) else {}
        if policy.get("allowed_providers") is not None:
            kwargs["allowed_providers"] = _intersect_allowed(
                kwargs.get("allowed_providers"), policy.get("allowed_providers")
            )
    if backend:
        kwargs["attribute_search"] = {"name": backend}
    if context:
        kwargs["context"] = context
    if conversation is not None and conversation.profile_slug:
        namespace = conversation_namespace(conversation)
        kwargs["assistant_profile"] = (
            f"{conversation.profile_slug}@{conversation.profile_version}"
        )
        kwargs["role"] = f"{conversation.role_slug}@{conversation.role_version}"
        kwargs["registry"] = registry_for(namespace)
        kwargs["scope"] = namespace
        if skill:
            kwargs["skill"] = skill
        if skill_input:
            kwargs["skill_input"] = skill_input
    turn_budget = dict(budget or conversation_turn_budget(conversation))
    if turn_budget:
        kwargs["budget"] = turn_budget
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
    traces = list(payload.get("traces") or []) if isinstance(payload, dict) else []
    data = payload if isinstance(payload, dict) else {}
    return {
        "answer": answer,
        "usage": usage,
        "error": first_result.get("error"),
        "provider_name": str(first_result.get("name") or backend or ""),
        "model_name": _trace_model_name(first_result.get("provider"), traces),
        "payload": payload,
        "traces": traces,
        "status": _payload_status(payload),
        "assistant_profile": data.get("assistant_profile"),
        "role": data.get("role"),
        "skill": data.get("skill"),
        "skill_selection": data.get("skill_selection"),
        "result": data.get("result"),
    }


def _trace_model_name(provider: Any, traces: list[Any]) -> str:
    model_name = ""
    if provider is not None:
        model_name = str(
            getattr(provider, "default_model", "")
            or getattr(provider, "active_model", "")
            or ""
        )
    for item in reversed(traces):
        if isinstance(item, dict) and item.get("model"):
            return str(item.get("model") or model_name)
    return model_name


def _payload_status(payload: Any) -> str:
    if isinstance(payload, dict) and payload.get("status"):
        return str(payload.get("status"))
    return "completed"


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
        **_refs_from_handle(handle),
    }


def _refs_from_handle(handle: Handle) -> dict[str, Any]:
    refs = handle.definition_refs if isinstance(handle.definition_refs, dict) else {}
    payload: dict[str, Any] = {}
    for key in ("assistant_profile", "role", "skill", "skill_selection"):
        if refs.get(key) is not None:
            payload[key] = refs.get(key)
    return payload


def _functional_message(status: str, parsed: dict[str, Any]) -> str:
    result = parsed.get("result")
    if status == "requires_input":
        missing = []
        if isinstance(result, dict):
            missing = list(result.get("missing") or result.get("required") or [])
        if missing:
            return "Missing skill input: " + ", ".join(str(item) for item in missing)
        return "Skill input is required"
    return "Skill selection is required"


def _turn_response(
    conversation: Conversation,
    *,
    run_id: str,
    request_id: str,
    handle: Handle | None,
    assistant: Any,
    parsed: dict[str, Any],
    run_status: str,
    compare: bool,
    results: list[dict[str, Any]],
    pack_meta: dict[str, Any],
) -> dict[str, Any]:
    refs = _refs_from_handle(handle) if handle is not None else {}
    if not refs:
        refs = {
            key: parsed.get(key)
            for key in ("assistant_profile", "role", "skill", "skill_selection")
            if parsed.get(key) is not None
        }
    failed = run_status == "failed"
    return {
        "conversation_id": str(conversation.id),
        "run_id": run_id,
        "request_id": request_id,
        "handle_id": handle.pk if handle else None,
        "message_id": str(assistant.id) if assistant else None,
        "content": parsed["answer"],
        "usage": parsed["usage"],
        "summary_usage": pack_meta.get("summary_usage"),
        "budget_alert": pack_meta.get("budget_alert"),
        "error": (parsed["error"] or "empty response") if failed else None,
        "status": run_status,
        "alternatives": _alternatives(results) if compare else [],
        **refs,
    }


def _store_definition_refs(
    handle: Handle | None,
    conversation: Conversation,
    parsed: dict[str, Any],
    *,
    request_skill: str | None,
    skill_input: dict[str, Any] | None,
) -> None:
    if handle is None:
        return
    refs = definition_refs_payload(
        conversation,
        parsed.get("payload") if isinstance(parsed.get("payload"), dict) else parsed,
        request_skill=request_skill,
        skill_input=skill_input,
    )
    rows = lookup_definition_rows(refs, namespace=conversation_namespace(conversation))
    handle.definition_refs = refs
    handle.assistant_profile = rows.get("assistant_profile")
    handle.role = rows.get("role")
    handle.skill = rows.get("skill")
    raw_selection = refs.get("skill_selection")
    selection = raw_selection if isinstance(raw_selection, dict) else {}
    handle.selection_mode = str(selection.get("mode") or "")
    confidence = selection.get("confidence")
    handle.selection_confidence = (
        float(confidence) if confidence not in (None, "") else None
    )
    handle.save(
        update_fields=[
            "definition_refs",
            "assistant_profile",
            "role",
            "skill",
            "selection_mode",
            "selection_confidence",
            "updated_at",
        ]
    )


def _intersect_allowed(left: Any, right: Any) -> list[str]:
    def _names(value: Any) -> set[str] | None:
        if value is None:
            return None
        if isinstance(value, str):
            return {part.strip() for part in value.split(",") if part.strip()}
        return {str(item).strip() for item in value if str(item).strip()}

    left_names = _names(left)
    right_names = _names(right)
    if left_names is None:
        return sorted(right_names or [])
    if right_names is None:
        return sorted(left_names)
    return sorted(left_names & right_names)


def _run_is_stale(conversation: Conversation) -> bool:
    stale_after = int(getattr(settings, "AIPROVIDERS_RUN_STALE_SECONDS", 300) or 300)
    age = timezone.now() - conversation.updated_at
    return age.total_seconds() >= stale_after


def _owns_run(conversation: Conversation, run_id: str) -> bool:
    latest = (
        Handle.objects.filter(conversation_ref=conversation)
        .exclude(instruction="conversation_summary")
        .order_by("-created_at")
        .first()
    )
    return latest is not None and latest.run_id == run_id


def _finalize_handle(
    conversation: Conversation,
    run_id: str,
    *,
    instruction: str,
    conversation_history: Any = None,
    context: dict[str, Any] | None,
    parsed: dict[str, Any],
    request_id: str,
    user_message: Any,
    status: str,
) -> Handle | None:
    from django_aiproviders.traces import (
        _conversation_text,
        _record_steps,
        _sanitize_response,
        sanitize_context,
        sanitize_conversation,
    )

    handle = Handle.objects.filter(conversation_ref=conversation, run_id=run_id).first()
    usage = parsed.get("usage") or {}
    response = {
        "content": parsed["answer"],
        "error": parsed["error"],
        "raw": parsed["payload"],
        "traces": parsed["traces"],
    }
    if handle is None:
        return record_handle(
            instruction=instruction,
            conversation=conversation_history,
            context=context,
            provider_name=parsed["provider_name"],
            model_name=parsed["model_name"],
            usage=usage,
            response=response,
            conversation_ref=conversation,
            triggering_message=user_message,
            run_id=run_id,
            request_id=request_id,
            status=status,
            error={"message": parsed["error"]} if parsed["error"] else {},
        )
    handle.instruction = instruction
    handle.conversation = _conversation_text(
        sanitize_conversation(conversation_history) or conversation_history
    )
    handle.context = sanitize_context(context)
    handle.provider = parsed["provider_name"]
    handle.model_name = parsed["model_name"] or parsed["provider_name"] or "unknown"
    handle.input_tokens = int(
        usage.get("input_tokens") or usage.get("prompt_tokens") or 0
    )
    handle.output_tokens = int(
        usage.get("output_tokens") or usage.get("completion_tokens") or 0
    )
    handle.response = _sanitize_response(response)
    handle.status = status
    handle.error = {"message": parsed["error"]} if parsed["error"] else {}
    handle.save()
    handle.steps.all().delete()
    _record_steps(handle, response)
    return handle

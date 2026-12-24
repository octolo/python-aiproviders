"""Compact stored conversations without deleting original messages."""

from __future__ import annotations

from django.core.management.base import BaseCommand

from django_aiproviders.models import Conversation
from django_aiproviders.scope import ConversationScope
from django_aiproviders.services.summarization import SummarizationService


class Command(BaseCommand):
    help = "Summarize conversation prefixes that exceed the context budget."

    def add_arguments(self, parser) -> None:
        parser.add_argument("--conversation", dest="conversation_id", default="")
        parser.add_argument("--backend", dest="backend", default="")

    def handle(self, *_args, **options):
        service = SummarizationService()
        queryset = Conversation.objects.exclude(status="archived")
        conversation_id = str(options.get("conversation_id") or "")
        if conversation_id:
            queryset = queryset.filter(pk=conversation_id)
        backend = str(options.get("backend") or "") or None
        compacted = 0
        for conversation in queryset:
            if conversation.owner_id is None:
                continue
            scope = ConversationScope(
                owner_id=conversation.owner_id, scope=conversation.scope
            )
            usage = service.compact(conversation, scope, backend=backend, force=True)
            if usage is not None:
                compacted += 1
                self.stdout.write(
                    f"{conversation.id}: summarized "
                    f"tokens={usage.get('total_tokens')} "
                    f"cost={usage.get('total_cost')}"
                )
        self.stdout.write(f"compacted {compacted} conversation(s)")

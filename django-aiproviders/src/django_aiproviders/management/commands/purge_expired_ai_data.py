"""Delete conversations and traces past the configured retention window."""

from __future__ import annotations

from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from django_aiproviders.models import Conversation, Handle


class Command(BaseCommand):
    help = "Purge conversations and traces older than the retention settings."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *_args, **options):
        now = timezone.now()
        dry_run = bool(options.get("dry_run"))
        conversation_days = getattr(
            settings, "AIPROVIDERS_CONVERSATION_RETENTION_DAYS", None
        )
        trace_days = getattr(settings, "AIPROVIDERS_TRACE_RETENTION_DAYS", None)
        deleted_conversations = 0
        deleted_traces = 0
        if conversation_days:
            cutoff = now - timedelta(days=int(conversation_days))
            queryset = Conversation.objects.filter(updated_at__lt=cutoff)
            deleted_conversations = queryset.count()
            if not dry_run:
                queryset.delete()
        if trace_days:
            cutoff = now - timedelta(days=int(trace_days))
            queryset = Handle.objects.filter(created_at__lt=cutoff)
            deleted_traces = queryset.count()
            if not dry_run:
                queryset.delete()
        self.stdout.write(
            f"conversations={deleted_conversations} traces={deleted_traces} dry_run={dry_run}"
        )

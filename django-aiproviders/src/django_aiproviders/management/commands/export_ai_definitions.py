"""Export published role, skill, and profile definitions."""

from __future__ import annotations

import json
from pathlib import Path

from aiproviders.definitions.exceptions import DefinitionError
from aiproviders.definitions.limits import DEFAULT_NAMESPACE
from django.core.management.base import BaseCommand, CommandError

from django_aiproviders.services.definitions import DefinitionService


class Command(BaseCommand):
    help = "Export published AI definitions as a canonical JSON bundle."

    def add_arguments(self, parser):
        parser.add_argument("--output", default="-")
        parser.add_argument("--namespace", default=DEFAULT_NAMESPACE)
        parser.add_argument("--include-builtin", action="store_true")

    def handle(self, *_args, **options):
        try:
            bundle = DefinitionService().export_bundle(
                namespace=str(options["namespace"]),
                include_builtin=bool(options.get("include_builtin")),
            )
        except DefinitionError as exc:
            raise CommandError(str(exc)) from exc
        payload = json.dumps(bundle, ensure_ascii=False, indent=2, sort_keys=True)
        output = str(options.get("output") or "-")
        if output == "-":
            self.stdout.write(payload)
            return
        Path(output).write_text(payload + "\n", encoding="utf-8")
        self.stdout.write(f"wrote {output}")

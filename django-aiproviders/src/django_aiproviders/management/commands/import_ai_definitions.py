"""Import role, skill, and profile definitions from files or builtins."""

from __future__ import annotations

from aiproviders.definitions.exceptions import DefinitionError
from aiproviders.definitions.limits import BUILTIN_NAMESPACE, DEFAULT_NAMESPACE
from django.core.management.base import BaseCommand, CommandError

from django_aiproviders.models import DefinitionSource
from django_aiproviders.services.definitions import (
    DefinitionService,
    load_builtin_bundle,
    load_bundle_from_directory,
    load_bundle_from_file,
)


class Command(BaseCommand):
    help = "Import AI definitions from a JSON bundle, a directory, or builtins."

    def add_arguments(self, parser):
        source = parser.add_mutually_exclusive_group(required=True)
        source.add_argument("--file", dest="file_path")
        source.add_argument("--directory", dest="directory")
        source.add_argument("--builtin", action="store_true")
        parser.add_argument("--namespace", default="")
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *_args, **options):
        builtin = bool(options.get("builtin"))
        namespace = str(options.get("namespace") or "")
        if builtin:
            namespace = namespace or BUILTIN_NAMESPACE
            source = DefinitionSource.BUILTIN
            bundle = load_builtin_bundle()
        else:
            namespace = namespace or DEFAULT_NAMESPACE
            source = DefinitionSource.IMPORT
            try:
                if options.get("file_path"):
                    bundle = load_bundle_from_file(options["file_path"])
                else:
                    bundle = load_bundle_from_directory(
                        options["directory"], namespace=namespace
                    )
            except DefinitionError as exc:
                raise CommandError(str(exc)) from exc
        dry_run = bool(options.get("dry_run"))
        try:
            plan = DefinitionService().import_bundle(
                bundle,
                namespace=namespace,
                source=source,
                dry_run=dry_run,
            )
        except DefinitionError as exc:
            raise CommandError(str(exc)) from exc
        for item in plan.items:
            self.stdout.write(
                f"{item.action} {item.kind} {item.slug}@{item.version} {item.digest}"
            )
        self.stdout.write(
            f"namespace={plan.namespace} writes={plan.writes} dry_run={dry_run}"
        )

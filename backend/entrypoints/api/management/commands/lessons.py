"""Operator-only import, review, export and native vector provisioning."""
import json
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from adapters.persistence import lesson_encoder
from adapters.persistence.lesson_schema import ensure_vectors
from adapters.persistence.lessons import draft_from_review, expire_due, import_candidate, transition
from adapters.persistence.models import HandoffIncident, LessonEmbeddingJob, LessonLookup, LessonVersion


class Command(BaseCommand):
    help = "Manage lesson candidates and their audited lifecycle."

    def add_arguments(self, parser):
        subs = parser.add_subparsers(dest="command", required=True)
        load = subs.add_parser("import")
        load.add_argument("file", type=Path)
        load.add_argument("--actor", required=True)
        for name in ("approve", "revoke"):
            cmd = subs.add_parser(name)
            cmd.add_argument("key")
            cmd.add_argument("version", type=int)
            cmd.add_argument("--actor", required=True)
            cmd.add_argument("--reason", required=True)
        draft = subs.add_parser("draft-from-review")
        draft.add_argument("incident_id")
        draft.add_argument("key")
        draft.add_argument("version", type=int)
        draft.add_argument("--family", required=True)
        draft.add_argument("--actor", required=True)
        subs.add_parser("export")
        subs.add_parser("export-ranks")
        subs.add_parser("expire")
        subs.add_parser("enable-vectors")
        subs.add_parser("reindex")

    def handle(self, *args, command, **options):
        try:
            if command == "expire":
                while expire_due():
                    pass
                return
            if command == "enable-vectors":
                with transaction.atomic(), connection.cursor() as cur:
                    ensure_vectors(cur)
                return
            if command == "reindex":
                for version in LessonVersion.objects.filter(state="approved").iterator():
                    job, _ = LessonEmbeddingJob.objects.get_or_create(version=version, profile=lesson_encoder.PROFILE,
                                                                      defaults={"digest": version.digest})
                    LessonEmbeddingJob.objects.filter(pk=job.pk, status="failed").update(status="queued", attempts=0)
                return
            if command == "export":
                for version in LessonVersion.objects.order_by("lesson_id", "version").iterator():
                    self.stdout.write(json.dumps(version.document, sort_keys=True))
                return
            if command == "export-ranks":
                for item in LessonLookup.objects.filter(details__bank_digest__isnull=False).iterator():
                    self.stdout.write(json.dumps({"lookup_id": str(item.pk), "query_digest": item.details["query_digest"],
                        "snapshot_digest": item.snapshot_digest,
                        "bank_digest": item.details["bank_digest"], "mode": item.details["mode"],
                        "ranker": item.details["ranker"], "profile": item.details["profile"],
                        "source_families": item.details["source_families"], "ranks": item.details["ranks"]}, sort_keys=True))
                return
            actor = get_user_model().objects.get(username=options["actor"], is_active=True)
            if command == "draft-from-review":
                version = draft_from_review(options["incident_id"], key=options["key"], number=options["version"],
                                            family=options["family"], actor=actor)
                self.stdout.write(f"{version.lesson_id} v{version.version} {version.state}")
                return
            if command == "import":
                with transaction.atomic(), options["file"].open(encoding="utf-8") as stream:
                    for line in stream:
                        if line.strip():
                            import_candidate(json.loads(line), actor)
                return
            version = transition(options["key"], options["version"], "approved" if command == "approve" else "revoked",
                                 actor, options["reason"])
            self.stdout.write(f"{version.lesson_id} v{version.version} {version.state}")
        except (ValueError, PermissionError, OSError, get_user_model().DoesNotExist, HandoffIncident.DoesNotExist, LessonVersion.DoesNotExist,
                lesson_encoder.EncoderUnavailable) as error:
            raise CommandError(str(error)) from error

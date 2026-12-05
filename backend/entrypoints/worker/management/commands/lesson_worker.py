from time import sleep

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import close_old_connections

from adapters.persistence.lesson_embedding import run_one
from adapters.persistence.lessons import expire_due


class Command(BaseCommand):
    help = "Embed approved lesson versions using durable leased work."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true")

    def handle(self, *args, **options):
        if not settings.LESSON_VECTOR_ENABLED:
            raise CommandError("Set LESSON_VECTOR_ENABLED=1 after enabling pgvector.")
        while True:
            try:
                expire_due()
                processed = run_one()
            finally:
                close_old_connections()
            if options["once"]:
                return
            if not processed:
                sleep(2)

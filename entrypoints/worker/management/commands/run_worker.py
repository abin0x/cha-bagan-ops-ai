"""The worker process. It runs apart from the API so that analysis and remediation
never execute inside a request handler, and so the API stays up when the worker stops.

For now it only reports that it is alive; queued work is added to this loop later.
"""
import logging
import signal
import time
from datetime import datetime, timezone

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import close_old_connections

from adapters.persistence.models import WorkerHeartbeat

log = logging.getLogger("worker")


class Command(BaseCommand):
    help = "Run the background worker"

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="do one loop and exit")

    def handle(self, *args, **options):
        self.stopping = False
        signal.signal(signal.SIGTERM, self._stop)
        signal.signal(signal.SIGINT, self._stop)
        worker_id = settings.INSTANCE_ID
        log.info("worker %s started", worker_id)
        while not self.stopping:
            try:
                self.beat(worker_id)
            except Exception:  # the store may be briefly unreachable; keep the loop alive
                log.exception("worker loop failed; retrying")
            if options["once"]:
                break
            close_old_connections()  # drop a broken connection so the next loop reconnects
            time.sleep(settings.WORKER_HEARTBEAT_SECONDS)
        log.info("worker %s stopped", worker_id)

    def beat(self, worker_id):
        WorkerHeartbeat.objects.update_or_create(
            worker_id=worker_id, defaults={"last_seen": datetime.now(timezone.utc)}
        )

    def _stop(self, *args):
        self.stopping = True

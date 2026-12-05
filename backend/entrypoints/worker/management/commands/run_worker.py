"""Run the incident job queue while maintaining an independent readiness heartbeat."""
import logging
import signal
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from threading import Event

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import close_old_connections, connections

from adapters.persistence.guarded import expire_approvals
from adapters.persistence.handoff import process_one
from adapters.persistence.models import WorkerHeartbeat
from adapters.persistence.recovery import process_one as process_recovery
from adapters.reasoning.openai import OpenAIReasoning
from config.env import worker_openai_settings

log = logging.getLogger("worker")


class Command(BaseCommand):
    help = "Run the background worker"

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="report a heartbeat, process one eligible job, and exit")

    def handle(self, *args, **options):
        worker_id = settings.INSTANCE_ID
        api_key, model, service_tier = worker_openai_settings(settings.ENV_FILE)
        provider = OpenAIReasoning(api_key=api_key, model=model, service_tier=service_tier)
        if options["once"]:
            self.beat(worker_id, provider.configured)
            expire_approvals()
            if not process_recovery():
                process_one(provider=provider)
            return
        self.stop_signal = Event()
        signal.signal(signal.SIGTERM, self._stop)
        signal.signal(signal.SIGINT, self._stop)
        log.info("worker %s started", worker_id)
        controlled = bool(settings.CONTROLLED_RECOVERY_ROOT)
        with ThreadPoolExecutor(max_workers=2 + int(controlled), thread_name_prefix="ops-jobs") as pool:
            consumers = [pool.submit(self.consume_jobs, lambda: process_one(provider=provider)) for _ in range(2)]
            if controlled:
                consumers.append(pool.submit(self.consume_jobs, process_recovery))
            try:
                while not self.stop_signal.is_set():
                    try:
                        self.beat(worker_id, provider.configured)
                    except Exception:
                        log.exception("heartbeat failed; retrying")
                    try:
                        # An approval request older than the policy's limit escalates; nothing is approved.
                        expire_approvals()
                    except Exception:
                        log.exception("approval timeout sweep failed; retrying at the next beat")
                    close_old_connections()
                    self.stop_signal.wait(settings.WORKER_HEARTBEAT_SECONDS)
            finally:
                self.stop_signal.set()
            for consumer in consumers:
                consumer.result()
        log.info("worker %s stopped", worker_id)

    def consume_jobs(self, process):
        try:
            while not self.stop_signal.is_set():
                try:
                    if process():
                        continue
                except Exception:
                    log.exception("job processing failed; retrying after a pause")
                finally:
                    close_old_connections()
                self.stop_signal.wait(settings.WORKER_HEARTBEAT_SECONDS)
        finally:
            connections.close_all()

    def beat(self, worker_id, openai_configured):
        WorkerHeartbeat.objects.update_or_create(
            worker_id=worker_id,
            defaults={
                "last_seen": datetime.now(timezone.utc),
                "openai_configured": openai_configured,
            },
        )

    def _stop(self, *args):
        self.stop_signal.set()

"""Run the separately observed application and payment workload on the controlled target."""
import logging
import signal
from threading import Event

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import close_old_connections
from django.utils import timezone

from adapters.persistence.models import ControlledRecovery
from adapters.remediation.local_git import LocalGitRecovery
from core.ports.remediation import RecoveryTargetError


log = logging.getLogger(__name__)
ACTIVE = ("AWAITING_H2", "AWAITING_CI", "AWAITING_APPLY", "VERIFYING", "AWAITING_H3")


class Command(BaseCommand):
    help = "Apply Git revisions and sample synthetic payments on the isolated recovery target."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="Poll the controlled target once and exit.")

    def handle(self, *args, **options):
        if not settings.CONTROLLED_RECOVERY_ROOT:
            raise CommandError("Set CONTROLLED_RECOVERY_ROOT before starting the controlled controller.")
        adapter = LocalGitRecovery(settings.CONTROLLED_RECOVERY_ROOT)
        if options["once"]:
            self.poll(adapter)
            return

        stopping = Event()

        def stop(*_):
            stopping.set()

        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        while not stopping.is_set():
            try:
                self.poll(adapter)
            except Exception:
                log.exception("controlled controller poll failed")
            finally:
                close_old_connections()
            stopping.wait(settings.WORKER_HEARTBEAT_SECONDS)

    def poll(self, adapter):
        incidents = ControlledRecovery.objects.filter(incident__state__in=ACTIVE).values_list("incident_id", "details")
        for incident_id, details in incidents:
            try:
                adapter.controller_tick(str(incident_id), timezone.now(),
                                        merchants=details.get("verification_target", {}).get("merchants", ()),
                                        retry_storm=details.get("probe_retry_storm", False))
            except RecoveryTargetError as error:
                log.warning("controlled controller held incident %s: %s", incident_id, error.code)

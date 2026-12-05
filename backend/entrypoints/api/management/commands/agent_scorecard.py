"""Report actual agent usage for a selected cohort of distinct incidents."""
import json
from pathlib import Path
from uuid import UUID

from django.core.management.base import BaseCommand, CommandError

from adapters.persistence.models import EventRecord, HandoffIncident
from core.usecases.agent_scorecard import incident_scorecard, summarize


class Command(BaseCommand):
    help = "Aggregate worker receipts and verified recoveries for the supplied incident IDs."

    def add_arguments(self, parser):
        parser.add_argument("incidents", nargs="+", type=UUID)
        parser.add_argument("--prices", type=Path, help="Versioned JSON USD rate card per million tokens.")

    def handle(self, *args, **options):
        ids = {str(item) for item in options["incidents"]}
        modes = {str(pk): packet.get("mode", "hosted") for pk, packet in
                 HandoffIncident.objects.filter(pk__in=ids).values_list("pk", "packet")}
        if set(modes) != ids:
            raise CommandError("One or more requested incidents do not exist.")
        if len(set(modes.values())) != 1:
            raise CommandError("Compare hosted, rules and fault replay cohorts separately.")
        histories = {identity: [] for identity in ids}
        events = EventRecord.objects.filter(stream_id__in=ids).order_by("stream_id", "version")
        for event in events.values("stream_id", "type", "actor", "payload"):
            histories[event["stream_id"]].append(event)
        try:
            prices = json.loads(options["prices"].read_text(encoding="utf-8")) if options["prices"] else None
            report = summarize([incident_scorecard(history) for history in histories.values()], prices)
        except (KeyError, ValueError, TypeError, AttributeError, ArithmeticError, OSError) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(json.dumps({"mode": next(iter(modes.values())), **report}, indent=2))

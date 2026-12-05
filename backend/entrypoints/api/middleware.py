import json

from django.conf import settings
from django.http import JsonResponse

from adapters.config.ports_file import ConfigError
from adapters.config.store import ConfigUnavailable
from adapters.fixtures.files import UnreadableDataset
from config.container import configuration
from core.attribution.engine import MechanismError
from core.decision.severity_rules import SeverityConfigError
from core.slo.policy import PolicyError

HEALTH_PATHS = ("/healthz", "/readyz", "/status")


class InstanceHeaderMiddleware:
    """Names the API instance that answered, so a failover is visible from outside."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        response["X-Instance"] = settings.INSTANCE_ID
        return response


class DatasetGuardMiddleware:
    """A dataset file that cannot be read is never a 500, and is never answered from an
    earlier version of the file. The usual reason is a file that is still being written,
    so the answer is 503: the same request works once the file is complete."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_exception(self, request, exception):
        if isinstance(exception, UnreadableDataset):
            return JsonResponse(
                {
                    "error": "dataset-unreadable",
                    "dataset": exception.dataset_id,
                    "file": exception.file,
                    "message": f"{exception.file} cannot be read: {exception.reason}. Nothing is served for it "
                               f"until the file is complete.",
                },
                status=503,
            )
        return None


class ConfigurationGuardMiddleware:
    """A configuration file that is wrong is never a 500.

    With no valid version of a file ever loaded, a request that needs it gets 503 with
    the file and the reason. While a rejected file is being covered by its last valid
    version, every JSON answer says so: which file, why, and that the last valid version
    was used.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if request.path in HEALTH_PATHS:
            return response
        rejected = [
            {"file": item["file"], "reason": item["reason"], "serving": item["serving"]}
            for item in configuration.rejected()
        ]
        if not rejected:
            return response
        response["X-Configuration-Rejected"] = "; ".join(f"{item['file']}: {item['reason']}" for item in rejected)[:900]
        if response.get("Content-Type", "").startswith("application/json") and not getattr(response, "streaming", False):
            try:
                body = json.loads(response.content)
            except ValueError:
                return response
            if isinstance(body, dict) and "configuration" not in body:
                body["configuration"] = {"state": "degraded", "rejected": rejected}
                response.content = json.dumps(body).encode("utf-8")
                if response.has_header("Content-Length"):
                    response["Content-Length"] = str(len(response.content))
        return response

    def process_exception(self, request, exception):
        if isinstance(exception, ConfigUnavailable):
            return JsonResponse(
                {
                    "error": "configuration-unavailable",
                    "file": exception.file,
                    "message": f"{exception.file} has never been valid, so there is nothing to serve with: {exception.reason}",
                    "configuration": {"state": "unavailable", "rejected": [
                        {"file": exception.file, "reason": exception.reason, "serving": "nothing"}]},
                },
                status=503,
            )
        if isinstance(exception, (PolicyError, MechanismError, ConfigError, SeverityConfigError)):
            return JsonResponse(
                {"error": "configuration-invalid", "message": str(exception)}, status=503,
            )
        return None

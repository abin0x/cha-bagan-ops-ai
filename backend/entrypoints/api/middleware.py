from django.conf import settings


class InstanceHeaderMiddleware:
    """Names the API instance that answered, so a failover is visible from outside."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        response["X-Instance"] = settings.INSTANCE_ID
        return response

"""Read-only views of the ACMS link."""

from django.http import JsonResponse
from django.views.decorators.http import require_GET

from .handlers import acms


@require_GET
def link_status(request):
    """{"state": connecting|connected|disconnected|kicked, "reason", "url", "since"}."""
    return JsonResponse(acms.status)

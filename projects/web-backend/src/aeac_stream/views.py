from django.http import JsonResponse
from django.views.decorators.http import require_http_methods

from .state import snapshot


@require_http_methods(["GET"])
def get_traffic(request):
    return JsonResponse(snapshot())

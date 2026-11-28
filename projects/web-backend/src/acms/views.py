import requests
from django.conf import settings
from django.http import HttpResponse, JsonResponse
from django.urls import reverse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from .handlers import acms, detection_fields, detections

CONNECT_TIMEOUT_S = 5.0
READ_TIMEOUT_S = 20.0


@csrf_exempt
@require_POST
def command(request, name: str) -> JsonResponse:
    """Forward a flight command to ACMS and relay its {"success", "message"} reply and status."""
    url = f"{settings.ACMS_COMMANDS_URL.rstrip('/')}/{name}"
    try:
        response = _post(url, request.body)
    except requests.Timeout:
        return _result(
            False, f"ACMS at {url} did not answer within {READ_TIMEOUT_S:.0f} s", 504
        )
    except requests.RequestException as e:
        return _result(False, f"cannot reach ACMS at {url}: {e}", 503)
    return _relay(response)


def _post(url: str, body: bytes) -> requests.Response:
    return requests.post(
        url,
        data=body or None,
        headers={"Content-Type": "application/json"},
        timeout=(CONNECT_TIMEOUT_S, READ_TIMEOUT_S),
    )


def _relay(response: requests.Response) -> JsonResponse:
    try:
        body = response.json()
        success, message = bool(body["success"]), str(body["message"])
    except (ValueError, KeyError, TypeError):
        message = f"unexpected reply from ACMS ({response.status_code}): {response.text[:200]}"
        return _result(False, message, 502)
    return _result(success, message, response.status_code)


def _result(success: bool, message: str, status: int) -> JsonResponse:
    return JsonResponse({"success": success, "message": message}, status=status)


@require_GET
def link_status(request) -> JsonResponse:
    """{"state": connecting|connected|disconnected|kicked, "reason", "url", "since"}."""
    return JsonResponse(acms.status)


@require_GET
def detection_list(request) -> JsonResponse:
    """Current detections, oldest first. Each image is fetched separately from its image_url."""
    return JsonResponse(
        {"detections": [_detection_summary(request, d) for d in detections.list()]}
    )


@require_GET
def detection_image(request, detection_id: int) -> HttpResponse:
    """The confirmed frame as image/jpeg."""
    detection = detections.get(detection_id)
    if detection is None:
        return JsonResponse({"message": f"no detection {detection_id}"}, status=404)
    return HttpResponse(detection.jpeg, content_type="image/jpeg")


def _detection_summary(request, detection) -> dict:
    url = reverse("acms_detection_image", args=[detection.detection_id])
    return {**detection_fields(detection), "image_url": request.build_absolute_uri(url)}

"""Read-only views of the ACMS link: its state and the detections it has received."""

from django.http import HttpResponse, JsonResponse
from django.urls import reverse
from django.views.decorators.http import require_GET

from .handlers import acms, detection_fields, detections


@require_GET
def link_status(request):
    """{"state": connecting|connected|disconnected|kicked, "reason", "url", "since"}."""
    return JsonResponse(acms.status)


@require_GET
def detection_list(request):
    """Current detections, oldest first. Each image is fetched separately from its image_url."""
    return JsonResponse(
        {
            "detections": [
                {
                    **detection_fields(d),
                    "image_url": request.build_absolute_uri(
                        reverse("acms_detection_image", args=[d.detection_id])
                    ),
                }
                for d in detections.list()
            ]
        }
    )


@require_GET
def detection_image(request, detection_id: int):
    """The confirmed frame as image/jpeg."""
    detection = detections.get(detection_id)
    if detection is None:
        return JsonResponse({"message": f"no detection {detection_id}"}, status=404)
    return HttpResponse(detection.jpeg, content_type="image/jpeg")

from django.urls import path

from . import views

COMMANDS = [
    "prepare_takeoff",
    "add_route",
    "set_mode",
    "arm",
    "start_mission",
    "rtl",
    "autonomous_pickup",
]

urlpatterns = [
    *[path(n, views.command, {"name": n}, name=f"acms_{n}") for n in COMMANDS],
    path("link_status", views.link_status, name="acms_link_status"),
    path("detections", views.detection_list, name="acms_detections"),
    path(
        "detections/<int:detection_id>/image",
        views.detection_image,
        name="acms_detection_image",
    ),
]

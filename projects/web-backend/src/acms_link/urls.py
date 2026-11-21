from django.urls import path

from . import views

urlpatterns = [
    path("link_status", views.link_status, name="acms_link_status"),
    path("detections", views.detection_list, name="acms_detections"),
    path(
        "detections/<int:detection_id>/image",
        views.detection_image,
        name="acms_detection_image",
    ),
]

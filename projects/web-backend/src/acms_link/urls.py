from django.urls import path

from . import views

urlpatterns = [
    path("link_status", views.link_status, name="acms_link_status"),
]

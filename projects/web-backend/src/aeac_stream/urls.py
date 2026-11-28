from django.urls import path

from .views import get_traffic

urlpatterns = [
    path("traffic/", get_traffic, name="aeac-traffic"),
]

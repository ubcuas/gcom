from django.urls import path

from . import views

COMMANDS = ["prepare_takeoff", "add_route", "set_mode", "arm", "start_mission", "rtl"]

urlpatterns = [
    path(name, views.command, {"name": name}, name=f"acms_{name}") for name in COMMANDS
]

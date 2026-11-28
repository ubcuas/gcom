import os

import django
import socketio
from django.core.asgi import get_asgi_application

from mapping.aeac_forwarder import start as start_aeac
from mapping.aeac_forwarder import stop as stop_aeac
from websocket_connection.sockets import sio  # your AsyncServer instance

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "gcom.settings")
django.setup()

django_asgi_app = get_asgi_application()
application = socketio.ASGIApp(
    sio,
    django_asgi_app,
    on_startup=start_aeac,
    on_shutdown=stop_aeac,
)

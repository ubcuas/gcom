import os

import django
import socketio
from django.core.asgi import get_asgi_application

from websocket_connection.sockets import sio  # your AsyncServer instance

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "gcom.settings")
django.setup()

from acms import handlers as acms  # noqa: E402

django_asgi_app = get_asgi_application()
application = socketio.ASGIApp(
    sio, django_asgi_app, on_startup=acms.startup, on_shutdown=acms.shutdown
)

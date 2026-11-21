import os

import django
import socketio
from django.core.asgi import get_asgi_application

from websocket_connection.sockets import sio  # your AsyncServer instance

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "gcom.settings")
django.setup()

from acms_link import handlers as acms_link  # noqa: E402  (needs settings configured)

django_asgi_app = get_asgi_application()
# The lifespan hooks run the ACMS link (and its frontend relay) as background tasks.
application = socketio.ASGIApp(
    sio, django_asgi_app, on_startup=acms_link.startup, on_shutdown=acms_link.shutdown
)

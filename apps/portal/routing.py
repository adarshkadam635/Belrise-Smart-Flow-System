"""WebSocket routes (optional - the app works without Channels)."""
from django.urls import re_path

from . import consumers

websocket_urlpatterns = [
    re_path(r"^ws/shopfloor/$", consumers.ShopFloorConsumer.as_asgi()),
]

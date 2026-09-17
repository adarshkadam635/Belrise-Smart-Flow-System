"""
Live shop-floor updates.

Used to push machine status, queue changes, production counts, quality alerts
and notifications.  The application degrades gracefully when Channels or Redis
is unavailable - every screen still works over plain HTTP.
"""
from __future__ import annotations

import json

try:
    from channels.generic.websocket import AsyncWebsocketConsumer
except Exception:  # pragma: no cover
    AsyncWebsocketConsumer = object  # type: ignore


GROUP = "shopfloor"


class ShopFloorConsumer(AsyncWebsocketConsumer):  # pragma: no cover - requires Channels
    async def connect(self):
        user = self.scope.get("user")
        if user is None or not user.is_authenticated:
            await self.close()
            return
        await self.channel_layer.group_add(GROUP, self.channel_name)
        await self.accept()

    async def disconnect(self, close_code):
        try:
            await self.channel_layer.group_discard(GROUP, self.channel_name)
        except Exception:
            pass

    async def shopfloor_event(self, event):
        await self.send(text_data=json.dumps(event.get("payload", {})))


def broadcast(payload: dict) -> None:
    """Fire-and-forget broadcast; silently no-ops without a channel layer."""
    try:
        from asgiref.sync import async_to_sync
        from channels.layers import get_channel_layer

        layer = get_channel_layer()
        if layer is None:
            return
        async_to_sync(layer.group_send)(
            GROUP, {"type": "shopfloor.event", "payload": payload}
        )
    except Exception:
        return

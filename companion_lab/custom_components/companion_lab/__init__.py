"""Opt-in Companion experiment, isolated from the built-in mobile app integration."""

from typing import Any

import probatio as p

from homeassistant.components import websocket_api as ws
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .calls import Conflict, Unavailable
from .hub import VERSION, Hub

DOMAIN = "companion_lab"
CONFIG_SCHEMA = cv.empty_config_schema(DOMAIN)
ACTIONS = ("get", "answer", "decline", "busy", "hangup", "offer", "candidate", "ready")


@ws.websocket_command(
    {
        p.Required("type"): "companion_lab/subscribe",
        p.Required("webhook_id"): p.All(str, p.Length(min=1, max=256)),
        p.Required("versions"): p.All([int], p.Length(min=1, max=8)),
        p.Required("capabilities"): p.All(
            [p.All(str, p.Length(min=1, max=64))], p.Length(max=32)
        ),
    }
)
@callback
def subscribe(
    hass: HomeAssistant, connection: ws.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Negotiate on a registration owned by this connection's user."""
    if (
        not all(type(v) is int and v > 0 for v in msg["versions"])
        or VERSION not in msg["versions"]
    ):
        connection.send_error(msg["id"], ws.ERR_NOT_SUPPORTED, "No common version")
        return
    try:
        hass.data[DOMAIN].subscribe(connection, msg)
    except Unavailable:
        connection.send_error(
            msg["id"], ws.ERR_UNAUTHORIZED, "Registration unavailable"
        )


@ws.websocket_command(
    {
        p.Required("type"): "companion_lab/call",
        p.Required("invitation_id"): p.Match(
            r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}\Z"
        ),
        p.Required("action"): p.In(ACTIONS),
        p.Optional("sdp"): p.All(str, p.Length(min=1, max=65536)),
        p.Optional("candidate"): p.All(str, p.Length(max=1024)),
        p.Optional("sdpMid"): p.Any(None, p.All(str, p.Length(max=64))),
        p.Optional("sdpMLineIndex"): p.Any(None, 0),
    }
)
@ws.async_response
async def control(
    hass: HomeAssistant, connection: ws.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Every command uses the subscribed connection, including trickle ICE."""
    action = msg["action"]
    fields = {
        k: v
        for k, v in msg.items()
        if k not in ("type", "id", "action", "invitation_id")
    }
    if action == "offer":
        valid = fields.keys() == {"sdp"}
    elif action == "candidate":
        valid = "candidate" in fields and "sdp" not in fields
    else:
        valid = not fields
    if not valid:
        connection.send_error(
            msg["id"], ws.ERR_INVALID_FORMAT, "Unexpected call fields"
        )
        return
    try:
        call = hass.data[DOMAIN].resolve(connection, msg["invitation_id"])
        result = await call.act(connection, action, fields)
    except Unavailable:
        if action in ("get", "answer"):
            ended = hass.data[DOMAIN].ended(connection, msg["invitation_id"])
            if ended:
                connection.send_result(msg["id"], ended)
                return
        connection.send_error(msg["id"], ws.ERR_NOT_FOUND, "Invitation unavailable")
    except Conflict:
        connection.send_error(msg["id"], "invalid_state", "Action unavailable")
    else:
        connection.send_result(msg["id"], result)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Install two commands only when companion_lab is configured."""
    hub = hass.data[DOMAIN] = Hub(hass)
    hub.start()
    ws.async_register_command(hass, subscribe)
    ws.async_register_command(hass, control)

    async def stop(_event):
        await hub.close()

    hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, stop)
    return True

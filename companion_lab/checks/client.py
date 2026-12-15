"""Commands shared by the wire and service tests."""

from collections.abc import Callable
from typing import Protocol

from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.typing import MockHAClientWebSocket, WebSocketGenerator

from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntry

type Handset = Callable[..., tuple[MockConfigEntry, DeviceEntry]]


class Ref(Protocol):
    """The client only knows the opaque reference."""

    id: str


async def subscribe(
    client: MockHAClientWebSocket,
    name: str,
    request_id: int = 1,
    caps: list[str] | None = None,
    versions: list[int] | None = None,
) -> dict:
    """Request a negotiated subscription."""
    await client.send_json(
        {
            "type": "companion_lab/subscribe",
            "id": request_id,
            "webhook_id": "test-" + name,
            "capabilities": caps if caps is not None else ["notify", "calls.audio"],
            "versions": versions if versions is not None else [2, 1],
        }
    )
    return await client.receive_json()


async def connect(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, name: str
) -> MockHAClientWebSocket:
    """Connect a registered installation and verify its greeting."""
    client = await hass_ws_client(hass)
    result = await subscribe(client, name)
    assert result["success"], result
    assert result["result"]["version"] == 1
    assert (await client.receive_json())["event"]["type"] == "hello"
    return client


async def act(
    client: MockHAClientWebSocket,
    invitation: Ref,
    action: str,
    request_id: int = 2,
    **fields: object,
) -> dict:
    """Send one command and return the first frame from HA."""
    await client.send_json(
        {
            "id": request_id,
            "type": "companion_lab/call",
            "action": action,
            "invitation_id": invitation.id,
            **fields,
        }
    )
    return await client.receive_json()

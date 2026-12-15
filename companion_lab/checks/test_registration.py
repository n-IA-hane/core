"""Identity stays with a verified installation, independently of its socket."""

import asyncio
from unittest.mock import AsyncMock

from custom_components.companion_lab.hub import Hub
from pytest_homeassistant.typing import ClientSessionGenerator, WebSocketGenerator

from homeassistant.auth.models import User
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from .client import Handset, act, connect, subscribe


async def test_real_mobile_reload(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    hass_ws_client: WebSocketGenerator,
    hub: Hub,
) -> None:
    """A real entry reload retains the live socket and can ring without an app toggle."""
    assert await async_setup_component(hass, "mobile_app", {})
    http = await hass_client()
    registration = await http.post(
        "/api/mobile_app/registrations",
        json={
            "app_id": "test.example.lab",
            "app_name": "Companion",
            "app_version": "1",
            "device_name": "Kitchen",
            "device_id": "testphone",
            "manufacturer": "Lab",
            "model": "Test",
            "os_name": "Android",
            "os_version": "17",
            "app_data": {"push_websocket_channel": True},
        },
    )
    assert registration.status == 201
    data = await registration.json()
    await hass.async_block_till_done()
    (entry,) = hass.config_entries.async_entries("mobile_app")
    client = await hass_ws_client(hass)
    await client.send_json(
        {
            "id": 1,
            "type": "companion_lab/subscribe",
            "webhook_id": data["webhook_id"],
            "versions": [1],
            "capabilities": ["calls.audio"],
        }
    )
    assert (await client.receive_json())["success"]
    assert (await client.receive_json())["event"]["type"] == "hello"
    (phone,) = hub.targets("calls.audio")
    for number in (2, 3):
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        await client.send_json({"id": number, "type": "ping"})
        assert (await client.receive_json())["type"] == "pong"
        assert phone in hub.targets("calls.audio")
        call = hub.ring(phone, entry.data["user_id"], "Visitor", 10, AsyncMock())
        assert call is not None
        assert (await client.receive_json())["event"]["invitation_id"] == call.id
        await call.end()
        assert (await client.receive_json())["event"]["kind"] == "end"


async def test_pause_is_not_consent_to_reregister(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, hub: Hub, handset: Handset
) -> None:
    """A rotation while the integration is unloaded must not inherit the subscription."""
    entry, phone = handset("changed")
    client = await connect(hass, hass_ws_client, "changed")
    entry.mock_state(hass, ConfigEntryState.UNLOAD_IN_PROGRESS)
    await hass.async_block_till_done()
    assert not hub.targets("calls.audio")
    assert hub.ring(phone.id, entry.data["user_id"], "Visitor", 10, AsyncMock()) is None
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "webhook_id": "rotated"}
    )
    entry.mock_state(hass, ConfigEntryState.LOADED)
    await hass.async_block_till_done()
    assert not hub.targets("calls.audio")
    await client.send_json({"id": 2, "type": "unsubscribe_events", "subscription": 1})
    assert not (await client.receive_json())["success"]


async def test_socket_takeover_is_scoped_to_same_login(
    hass: HomeAssistant,
    hass_admin_user: User,
    hass_ws_client: WebSocketGenerator,
    hub: Hub,
    handset: Handset,
) -> None:
    """The retiring socket cannot answer, release or inherit the replacement's call."""
    entry, phone = handset("hall")
    old = await connect(hass, hass_ws_client, "hall")
    provider = AsyncMock()
    call = hub.ring(phone.id, entry.data["user_id"], "Visitor", 10, provider)
    start = (await old.receive_json())["event"]
    login = await hass.auth.async_create_refresh_token(
        hass_admin_user, "https://example.test/"
    )
    token = hass.auth.async_create_access_token(login)
    other = await hass_ws_client(hass, access_token=token)
    assert not (await subscribe(other, "hall"))["success"]
    assert (await act(old, call, "get"))["success"]
    new = await connect(hass, hass_ws_client, "hall")
    assert (await asyncio.wait_for(new.receive_json(), 2))["event"] == start
    assert not (await act(old, call, "answer", 3))["success"]
    await old.send_json({"id": 4, "type": "unsubscribe_events", "subscription": 1})
    assert not (await old.receive_json())["success"]
    await old.close()
    await hass.async_block_till_done()
    assert (await act(new, call, "get"))["result"]["state"] == "ringing"
    assert (await act(new, call, "answer", 3))["result"]["state"] == "connecting"
    provider.async_answer.assert_awaited_once()
    await call.end()
    provider.async_close.assert_awaited_once()


async def test_socket_takeover_cannot_transfer_live_media(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, hub: Hub, handset: Handset
) -> None:
    """A new socket can resume a ring but must never acquire a live microphone."""
    entry, phone = handset("kitchen")
    old = await connect(hass, hass_ws_client, "kitchen")
    participant = AsyncMock()
    participant.async_offer.return_value = "answer"
    participant.async_ready.return_value = True
    call = hub.ring(phone.id, entry.data["user_id"], "Door", 10, participant)
    await old.receive_json()
    await act(old, call, "answer")
    await act(old, call, "offer", 3, sdp="offer")
    assert (await act(old, call, "ready", 4))["result"]["state"] == "active"
    new = await connect(hass, hass_ws_client, "kitchen")
    await hass.async_block_till_done()
    assert (await old.receive_json())["event"]["reason"] == "revoked"
    assert not (await act(new, call, "get"))["success"]
    participant.async_close.assert_awaited_once_with("revoked", withdraw=True)
    again = hub.ring(phone.id, entry.data["user_id"], "Door", 10, AsyncMock())
    assert again and again.id != call.id
    assert (await new.receive_json())["event"]["invitation_id"] == again.id
    await again.end()

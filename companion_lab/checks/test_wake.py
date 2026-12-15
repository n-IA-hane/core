"""Simulate a registered wake adapter without APNs, FCM or real device tokens."""

import asyncio
from unittest.mock import AsyncMock, Mock

from custom_components.companion_lab.calls import Unavailable
from custom_components.companion_lab.hub import Hub
import pytest
from pytest_homeassistant.typing import WebSocketGenerator

from homeassistant.auth.models import User
from homeassistant.core import HomeAssistant

from .client import Handset, act, subscribe


async def test_sleeping_installation_must_reauthenticate(
    hass: HomeAssistant, hub: Hub, handset: Handset, hass_ws_client: WebSocketGenerator
) -> None:
    """A trusted wake registration outlives the app socket, never the invitation."""
    entry, phone = handset("hall")
    user = entry.data["user_id"]
    client = await hass_ws_client(hass)
    assert (await subscribe(client, "hall"))["success"]
    hello = (await client.receive_json())["event"]
    inbox = []
    with pytest.raises(Unavailable):
        hub.attach_wake(phone.id, "wrong-id", inbox.append)
    detach = hub.attach_wake(phone.id, hello["binding_id"], inbox.append)
    live = hub.ring(phone.id, user, "Visitor", 10, AsyncMock())
    await client.receive_json()
    await live.end()
    await client.receive_json()
    assert not inbox
    await client.close()
    await hass.async_block_till_done()
    assert phone.id in hub.targets("calls.audio")
    assert phone.id not in hub.targets("notify")
    door = AsyncMock()
    call = hub.ring(phone.id, user, "Private name", 10, door)
    assert call is not None
    (snapshot,) = inbox
    assert snapshot.keys() == {"hello", "start", "state", "remaining_ms"}
    assert snapshot["hello"] == hello
    assert snapshot["start"] == call.start_message()
    assert 0 < snapshot["remaining_ms"] <= 10000
    assert snapshot["state"] == "ringing"
    for private in (phone.id, user, entry.data["webhook_id"], "Private name"):
        assert private not in repr(snapshot)
    assert hub.ring(phone.id, user, "Second", 10, AsyncMock()) is None
    fresh = await hass_ws_client(hass)
    assert not (await act(fresh, call, "get", 1))["success"]
    assert (await subscribe(fresh, "hall", 2))["success"]
    assert (await fresh.receive_json())["event"] == hello
    assert (await fresh.receive_json())["event"] == snapshot["start"]
    assert (await act(fresh, call, "get", 3))["result"]["caller"] == "Private name"
    await call.end("answered_elsewhere")
    assert (await fresh.receive_json())["event"]["reason"] == "answered_elsewhere"
    detach()
    await fresh.close()
    await hass.async_block_till_done()
    assert not hub.targets("calls.audio")
    assert len(inbox) == 1


@pytest.mark.parametrize(
    "reason",
    [
        "logout",
        "unregister",
        "opt_out",
        "rotate",
        "cancelled",
        "answered_elsewhere",
        "expiry",
    ],
)
async def test_stale_wake_cannot_resurrect_a_call(
    hass: HomeAssistant,
    hub: Hub,
    handset: Handset,
    hass_ws_client: WebSocketGenerator,
    hass_admin_user: User,
    reason: str,
) -> None:
    """A revoked registration, cancelled invitation or late wake carries no rights."""
    entry, phone = handset("room")
    login = await hass.auth.async_create_refresh_token(
        hass_admin_user, "https://example.test/"
    )
    token = hass.auth.async_create_access_token(login)
    client = await hass_ws_client(hass, access_token=token)
    assert (await subscribe(client, "room"))["success"]
    hello = (await client.receive_json())["event"]
    wake = Mock()
    detach = hub.attach_wake(phone.id, hello["binding_id"], wake)
    if reason == "opt_out":
        await client.send_json(
            {"id": 2, "type": "unsubscribe_events", "subscription": 1}
        )
        assert (await client.receive_json())["success"]
    await client.close()
    await hass.async_block_till_done()
    provider = AsyncMock()
    call = hub.ring(
        phone.id,
        hass_admin_user.id,
        "Visitor",
        0.1 if reason == "expiry" else 8,
        provider,
    )
    if reason == "opt_out":
        assert call is None
        wake.assert_not_called()
        return
    assert call is not None
    if reason == "logout":
        hass.auth.async_remove_refresh_token(login)
    elif reason == "rotate":
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, "webhook_id": "different"}
        )
    elif reason == "unregister":
        detach()
    elif reason in ("cancelled", "answered_elsewhere"):
        await call.end(reason)
    else:
        await asyncio.sleep(0.2)
    await hass.async_block_till_done()
    assert call.state == "ended"
    if reason in ("cancelled", "answered_elsewhere", "expiry"):
        next_client = await hass_ws_client(hass, access_token=token)
        assert (await subscribe(next_client, "room"))["success"]
        assert (await next_client.receive_json())["event"]["type"] == "hello"
        # A late wake cannot recover the caller or even the terminal reason.
        for command_id, action in enumerate(("get", "answer"), 2):
            reply = await act(next_client, call, action, command_id)
            assert reply["id"] == command_id
            assert reply["error"]["code"] == "not_found"
            assert "Visitor" not in repr(reply)
    else:
        assert not hub.targets("calls.audio")
    wake.assert_called_once()
    provider.async_close.assert_awaited_once()
    provider.async_answer.assert_not_awaited()
    detach()


async def test_end_during_network_loss_keeps_the_wake_route(
    hass: HomeAssistant,
    hub: Hub,
    handset: Handset,
    hass_ws_client: WebSocketGenerator,
) -> None:
    """Completing one invitation must not unregister the installation."""
    entry, phone = handset("speaker")
    client = await hass_ws_client(hass)
    assert (await subscribe(client, "speaker"))["success"]
    hello = (await client.receive_json())["event"]
    inbox = []
    off = hub.attach_wake(phone.id, hello["binding_id"], inbox.append)
    call = hub.ring(phone.id, entry.data["user_id"], "Visitor", 10, AsyncMock())
    await client.receive_json()
    await client.close()
    await hass.async_block_till_done()
    await call.end("answered_elsewhere")
    assert not inbox
    next_call = hub.ring(phone.id, entry.data["user_id"], "Visitor", 10, AsyncMock())
    assert next_call and len(inbox) == 1
    assert inbox[0]["start"]["invitation_id"] != call.id
    await next_call.end()
    off()


async def test_replacing_wake_transport_is_generation_safe(
    hass: HomeAssistant,
    hub: Hub,
    handset: Handset,
    hass_ws_client: WebSocketGenerator,
) -> None:
    """A late cleanup for a retired registration cannot detach its replacement."""
    entry, phone = handset("patio")
    client = await hass_ws_client(hass)
    assert (await subscribe(client, "patio"))["success"]
    hello = (await client.receive_json())["event"]
    old, new = Mock(), Mock()
    first = hub.attach_wake(phone.id, hello["binding_id"], old)
    last = hub.attach_wake(phone.id, hello["binding_id"], new)
    first()
    await client.close()
    await hass.async_block_till_done()
    call = hub.ring(phone.id, entry.data["user_id"], "Visitor", 10, AsyncMock())
    assert call
    old.assert_not_called()
    new.assert_called_once()
    await call.end()
    last()

"""Exercise the actual HA WebSocket and registry with a small doorbell provider."""

import asyncio
from fractions import Fraction
from types import SimpleNamespace
from unittest.mock import AsyncMock

import aiortc as rtc
import av
from custom_components import companion_lab_demo
from custom_components.companion_lab.hub import Hub
import numpy as np
import pytest
from pytest_homeassistant.typing import WebSocketGenerator

from homeassistant.auth.models import User
from homeassistant.components.mobile_app import websocket_api as mobile_ws
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import Unauthorized
from homeassistant.helpers import device_registry as dr

from .client import Handset, act, connect, subscribe


async def test_ring_and_notice(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, hub: Hub, handset: Handset
) -> None:
    """Keep caller data out of the invitation and handle late answers."""
    mobile, phone = handset("kitchen")
    client = await connect(hass, hass_ws_client, "kitchen")
    user = mobile.data["user_id"]
    hub.notify(phone.id, user, "Hello")
    assert (await client.receive_json())["event"] == {
        "type": "notification",
        "message": "Hello",
    }
    door = AsyncMock()
    call = hub.ring(phone.id, user, "Visitor", 10, door)
    assert call and not hub.ring(phone.id, user, "Another", 10, door)
    start = (await client.receive_json())["event"]
    assert start.keys() == {"type", "kind", "invitation_id", "expires_at_ms"}
    assert start["invitation_id"] == call.id
    assert (await act(client, call, "get"))["result"]["caller"] == "Visitor"
    await call.end("answered_elsewhere")
    assert (await client.receive_json())["event"]["reason"] == "answered_elsewhere"
    await call.end()
    assert (await act(client, call, "answer", 3))["result"] == {
        "state": "ended",
        "reason": "answered_elsewhere",
    }
    door.async_close.assert_awaited_once_with("answered_elsewhere", withdraw=False)
    door.async_answer.assert_not_awaited()


async def test_auth_is_not_just_the_invitation_or_user(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    hass_read_only_access_token: str,
    hub: Hub,
    handset: Handset,
) -> None:
    """Reject both a foreign account and a sibling phone owned by the same user."""
    mobile, first = handset("a")
    handset("b")
    forbidden = await hass_ws_client(hass, access_token=hass_read_only_access_token)
    assert not (await subscribe(forbidden, "a"))["success"]
    a = await connect(hass, hass_ws_client, "a")
    b = await connect(hass, hass_ws_client, "b")
    assert not (await subscribe(b, "a", 2))["success"]
    assert hub.ring(first.id, "someone else", "Door", 8, AsyncMock()) is None
    call = hub.ring(first.id, mobile.data["user_id"], "Door", 10, AsyncMock())
    await a.receive_json()
    for client, req in ((b, 3), (forbidden, 2)):
        res = await act(client, call, "get", req)
        assert not res["success"] and "Door" not in repr(res)
    assert (await act(a, call, "get"))["success"]
    await call.end()


async def test_version_selection_and_capabilities(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, hub: Hub, handset: Handset
) -> None:
    """Negotiate only common capabilities, leaving notifications independent."""
    mobile, phone = handset("notice")
    client = await hass_ws_client(hass)
    for i, bad in enumerate(([99], [True], [], [1] * 9), start=1):
        assert not (await subscribe(client, "notice", i, versions=bad))["success"]
    res = await subscribe(client, "notice", 5, caps=["unknown", "notify"])
    assert res["result"] == {"version": 1, "capabilities": ["notify"]}
    assert (await client.receive_json())["event"]["type"] == "hello"
    assert phone.id in hub.targets("notify")
    assert hub.ring(phone.id, mobile.data["user_id"], "Door", 10, AsyncMock()) is None
    assert not hub.targets("calls.audio")


@pytest.mark.parametrize("reason", ["decline", "busy", "hangup"])
async def test_device_withdraws_only_itself(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    hub: Hub,
    handset: Handset,
    reason: str,
) -> None:
    """End a single offer without affecting an immediate redial."""
    mobile, phone = handset("office")
    client = await connect(hass, hass_ws_client, "office")
    attempts = [AsyncMock(), AsyncMock()]
    first = hub.ring(phone.id, mobile.data["user_id"], "Visitor", 10, attempts[0])
    await client.receive_json()
    reply = await act(client, first, reason)
    expected = "declined" if reason == "decline" else reason
    assert reply["event"]["reason"] == expected
    assert (await client.receive_json())["result"]["state"] == "ended"
    attempts[0].async_close.assert_awaited_once_with(expected, withdraw=True)
    again = hub.ring(phone.id, mobile.data["user_id"], "Visitor", 10, attempts[1])
    assert again.id != first.id
    await client.receive_json()
    assert not (await act(client, first, "hangup", 3))["success"]
    assert (await act(client, again, "get", 4))["result"]["state"] == "ringing"
    await again.end()


@pytest.mark.parametrize("reason", ["expiry", "disable", "webhook", "shutdown"])
async def test_revoke(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    hub: Hub,
    handset: Handset,
    reason: str,
) -> None:
    """Retire an invitation when the call or registration expires."""
    entry, phone = handset("hall")
    client = await connect(hass, hass_ws_client, "hall")
    door = AsyncMock()
    call = hub.ring(
        phone.id,
        entry.data["user_id"],
        "Visitor",
        0.1 if reason == "expiry" else 10,
        door,
    )
    await client.receive_json()
    if reason == "disable":
        dr.async_get(hass).async_update_device(
            phone.id, disabled_by=dr.DeviceEntryDisabler.USER
        )
    elif reason == "webhook":
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, "webhook_id": "rotated"}
        )
    elif reason == "shutdown":
        await hub.close()
    expected = "timeout" if reason == "expiry" else "revoked"
    event = await asyncio.wait_for(client.receive_json(), 2)
    assert event["event"]["reason"] == expected
    response = await act(client, call, "answer")
    if reason == "expiry":
        assert response["result"] == {"state": "ended", "reason": "timeout"}
    else:
        assert not response["success"]
    door.async_close.assert_awaited_once_with(expected, withdraw=True)


async def test_handshake_and_idempotence(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, hub: Hub, handset: Handset
) -> None:
    """Keep negotiation ordered and accept each participant only once."""
    entry, phone = handset("west")
    client = await connect(hass, hass_ws_client, "west")
    provider = AsyncMock()
    provider.async_offer.return_value = "reply"
    provider.async_ready.return_value = True
    call = hub.ring(phone.id, entry.data["user_id"], "Visitor", 10, provider)
    await client.receive_json()
    assert not (await act(client, call, "ready", 2))["success"]
    for i in [3, 4]:
        assert (await act(client, call, "answer", i))["result"]["state"] == "connecting"
    provider.async_answer.assert_awaited_once()
    assert not (await act(client, call, "decline", 5))["success"]
    assert not (await act(client, call, "offer", 6))["success"]
    assert not (await act(client, call, "offer", 7, sdp="s" * 65537))["success"]
    assert not (await act(client, call, "offer", 8, sdp="s", candidate="bad"))[
        "success"
    ]
    assert (await act(client, call, "offer", 9, sdp="request"))["result"] == {
        "type": "answer",
        "sdp": "reply",
    }
    assert not (await act(client, call, "offer", 10, sdp="request"))["success"]
    assert (
        await act(
            client, call, "candidate", 11, candidate="", sdpMLineIndex=0, sdpMid="0"
        )
    )["success"]
    provider.async_offer.assert_awaited_once_with("request")
    provider.async_ready.assert_not_awaited()
    for i in [12, 13]:
        assert (await act(client, call, "ready", i))["result"]["state"] == "active"
    provider.async_ready.assert_awaited_once()
    await call.end("hangup")
    provider.async_close.assert_awaited_once_with("hangup", withdraw=False)


async def test_provider_can_cancel_during_answer(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, hub: Hub, handset: Handset
) -> None:
    """Do not block remote cancellation behind an outstanding answer."""
    entry, phone = handset("living")
    client = await connect(hass, hass_ws_client, "living")
    provider = AsyncMock()
    waiting = asyncio.Event()

    async def stalled() -> None:
        waiting.set()
        await asyncio.Event().wait()

    provider.async_answer.side_effect = stalled
    call = hub.ring(phone.id, entry.data["user_id"], "Visitor", 10, provider)
    await client.receive_json()
    reply = asyncio.create_task(act(client, call, "answer"))
    await asyncio.wait_for(waiting.wait(), 1)
    await call.end("answered_elsewhere")
    assert (await reply)["event"]["reason"] == "answered_elsewhere"
    assert (await asyncio.wait_for(client.receive_json(), 1))["result"] == {
        "state": "ended",
        "reason": "answered_elsewhere",
    }
    provider.async_close.assert_awaited_once()
    assert call.state == "ended"


async def test_reconnect_only_pending_rings(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, hub: Hub, handset: Handset
) -> None:
    """Resume ringing without extending the deadline or reopening media."""
    entry, phone = handset("hall")
    device = await connect(hass, hass_ws_client, "hall")
    provider = AsyncMock()
    call = hub.ring(phone.id, entry.data["user_id"], "Visitor", 10, provider)
    first = (await device.receive_json())["event"]
    await device.close()
    await hass.async_block_till_done()
    device = await connect(hass, hass_ws_client, "hall")
    resumed = (await asyncio.wait_for(device.receive_json(), 1))["event"]
    assert resumed["invitation_id"] == first["invitation_id"]
    assert abs(resumed["expires_at_ms"] - first["expires_at_ms"]) <= 2
    assert (await act(device, call, "answer"))["result"]["state"] == "connecting"
    await device.close()
    await hass.async_block_till_done()
    assert call.state == "ended"
    provider.async_close.assert_awaited_once_with("failed", withdraw=True)


async def test_two_devices_ready_together_no_sip(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    handset: Handset,
    hub: Hub,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two real ICE sessions. The provider admits one and returns only its audio."""
    monkeypatch.setattr("aioice.ice.get_host_addresses", lambda **kwargs: ["127.0.0.1"])
    assert await companion_lab_demo.async_setup(hass, {})
    mobile, first = handset("Android")
    _, second = handset("iOS")
    context = Context(user_id=mobile.data["user_id"])
    clients = [await connect(hass, hass_ws_client, name) for name in ("Android", "iOS")]
    targets = {"device_ids": [first.id, second.id]}
    await hass.services.async_call(
        "companion_lab_demo", "notice", targets, context=context, blocking=True
    )
    for client in clients:
        assert (await client.receive_json())["event"]["type"] == "notification"

    class Tone(rtc.AudioStreamTrack):
        def __init__(self, frequency):
            super().__init__()
            self.frequency = frequency
            self.offset = 0

        async def recv(self):
            await asyncio.sleep(0.02)
            samples = 960
            wave = 6000 * np.sin(
                2 * np.pi * self.frequency * (np.arange(samples) + self.offset) / 48000
            )
            frame = av.AudioFrame(format="s16", layout="mono", samples=samples)
            frame.planes[0].update(wave.astype("int16").tobytes())
            frame.pts = self.offset
            frame.time_base = Fraction(1, 48000)
            frame.sample_rate = 48000
            self.offset += samples
            return frame

    peers = []
    calls = []
    frequencies = [550, 830]
    try:
        await hass.services.async_call(
            "companion_lab_demo", "ring", targets, context=context, blocking=True
        )
        for i, client in enumerate(clients):
            invitation = (await client.receive_json())["event"]["invitation_id"]
            calls.append(SimpleNamespace(id=invitation))
            assert (await act(client, calls[i], "answer"))["result"][
                "state"
            ] == "connecting"
            peer = rtc.RTCPeerConnection(rtc.RTCConfiguration(iceServers=[]))
            peers.append(peer)
            peer.addTrack(Tone(frequencies[i]))
            await peer.setLocalDescription(await peer.createOffer())
            response = await act(
                client, calls[i], "offer", 3, sdp=peer.localDescription.sdp
            )
            await peer.setRemoteDescription(
                rtc.RTCSessionDescription(**response["result"])
            )
        async with asyncio.timeout(4):
            while any(pc.connectionState != "connected" for pc in peers):
                await asyncio.sleep(0.01)
            replies = await asyncio.gather(
                *(
                    act(client, ref, "ready", 4)
                    for client, ref in zip(clients, calls, strict=True)
                )
            )
            (winner,) = [
                i
                for i, reply in enumerate(replies)
                if reply.get("result", {}).get("state") == "active"
            ]
            assert calls[0].id == calls[1].id
            other = 1 - winner
            lost = [replies[other], await clients[other].receive_json()]
            assert any(
                r.get("event", {}).get("reason") == "answered_elsewhere" for r in lost
            ), lost
            assert any(r.get("success") is False for r in lost)
            assert (await act(clients[other], calls[other], "get", 5))["result"] == {
                "state": "ended",
                "reason": "answered_elsewhere",
            }
            assert (await act(clients[winner], calls[winner], "get", 5))["result"][
                "state"
            ] == "active"
            track = peers[winner].getReceivers()[0].track
            pcm = []
            for _ in range(20):
                frame = await track.recv()
                pcm.extend(
                    frame.to_ndarray().reshape(-1)[:: len(frame.layout.channels)]
                )
            peak = np.argmax(abs(np.fft.rfft(pcm))) * 48000 / len(pcm)
            assert abs(peak - frequencies[winner]) < 5
        await hass.services.async_call(
            "companion_lab_demo", "cancel", {}, blocking=True, context=context
        )
        assert (await clients[winner].receive_json())["event"]["reason"] == "hangup"
        for index, reason in ((other, "answered_elsewhere"), (winner, "hangup")):
            assert (await act(clients[index], calls[index], "answer", 6))["result"] == {
                "state": "ended",
                "reason": reason,
            }
        await hass.services.async_call(
            "companion_lab_demo", "ring", targets, context=context, blocking=True
        )
        await hass.services.async_call(
            "companion_lab_demo", "cancel", {}, blocking=True, context=context
        )
    finally:
        await asyncio.gather(*(peer.close() for peer in peers))


async def test_explicit_unsubscribe_withdraws_without_reconnect_delay(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, hub: Hub, handset: Handset
) -> None:
    """Treat opt-out as immediate withdrawal, unlike network loss."""
    mobile, phone = handset("owner")
    client = await connect(hass, hass_ws_client, "owner")
    provider = AsyncMock()
    call = hub.ring(phone.id, mobile.data["user_id"], "Visitor", 10, provider)
    await client.receive_json()
    await client.send_json({"id": 2, "type": "unsubscribe_events", "subscription": 1})
    assert (await client.receive_json())["success"]
    await hass.async_block_till_done()
    assert not hub.targets("calls.audio")
    assert call.state == "ended"
    provider.async_close.assert_awaited_once_with("revoked", withdraw=True)


async def test_invalid_offer_and_provider_recovery(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, hub: Hub, handset: Handset
) -> None:
    """Keep negotiation errors private and permit another call."""
    mobile, phone = handset("phone")
    client = await connect(hass, hass_ws_client, "phone")
    provider = AsyncMock()
    provider.async_offer.side_effect = ValueError("private offer data")
    call = hub.ring(phone.id, mobile.data["user_id"], "Visitor", 8, provider)
    await client.receive_json()
    await act(client, call, "answer")
    messages = [
        await act(client, call, "offer", 3, sdp="malformed"),
        await client.receive_json(),
    ]
    assert messages[0]["event"]["reason"] == "failed"
    assert not messages[1]["success"]
    assert "private offer data" not in repr(messages)
    provider.async_close.assert_awaited_once_with("failed", withdraw=True)
    again = hub.ring(phone.id, mobile.data["user_id"], "Another", 8, AsyncMock())
    assert again is not None
    await again.end()


async def test_unrelated_notifications_keep_their_own_subscription(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    hub: Hub,
    handset: Handset,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failed call and its cancellation must leave ordinary messages alone."""
    entry, phone = handset("speaker")
    webhook = entry.data["webhook_id"]
    channels = {}
    monkeypatch.setitem(
        hass.data,
        "mobile_app",
        {"config_entries": {webhook: entry}, "push_channel": channels},
    )
    mobile_ws.async_setup_commands(hass)
    client = await connect(hass, hass_ws_client, "speaker")
    await client.send_json(
        {"id": 2, "type": "mobile_app/push_notification_channel", "webhook_id": webhook}
    )
    assert (await client.receive_json())["success"]
    channel = channels[webhook]
    provider = AsyncMock()
    call = hub.ring(phone.id, entry.data["user_id"], "Visitor", 10, provider)
    assert (await client.receive_json())["id"] == 1
    normal = {"message": "Heating schedule updated", "data": {"tag": "boiler"}}
    channel.async_send_notification(normal, AsyncMock())
    assert (await client.receive_json()) == {"id": 2, "type": "event", "event": normal}
    await call.end()
    assert (await client.receive_json())["event"]["kind"] == "end"
    await client.send_json({"id": 3, "type": "unsubscribe_events", "subscription": 1})
    assert (await client.receive_json())["success"]
    assert channels[webhook] is channel
    channel.async_send_notification(normal, AsyncMock())
    assert (await client.receive_json()) == {"id": 2, "type": "event", "event": normal}


async def test_wall_clock_change_does_not_extend_live_invite(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    hub: Hub,
    handset: Handset,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A system clock correction does not change an invitation or reset its budget."""
    entry, phone = handset("skew")
    client = await connect(hass, hass_ws_client, "skew")
    call = hub.ring(phone.id, entry.data["user_id"], "Visitor", 90, AsyncMock())
    start = (await client.receive_json())["event"]
    skewed = hub.now_ms() - 1300
    assert start["expires_at_ms"] - skewed > 90000
    monkeypatch.setattr(hub, "now_ms", lambda: skewed)
    assert call.start_message() == start
    assert 0 < (await act(client, call, "get"))["result"]["remaining_ms"] <= 90000
    await call.end()


async def test_no_access_to_admin_doorbell(
    hass: HomeAssistant, hub: Hub, hass_read_only_user: User
) -> None:
    """A non-admin cannot ring arbitrary installations."""
    assert await companion_lab_demo.async_setup(hass, {})
    with pytest.raises(Unauthorized):
        await hass.services.async_call(
            "companion_lab_demo",
            "ring",
            {"device_ids": ["screen"]},
            context=Context(user_id=hass_read_only_user.id),
            blocking=True,
        )

"""Optional, admin-only loopback intercom. No PBX or telephony account required."""

import asyncio
from typing import Any
from uuid import uuid4

from aiortc import (
    AudioStreamTrack,
    RTCConfiguration,
    RTCPeerConnection,
    RTCSessionDescription,
)
from aiortc.sdp import candidate_from_sdp
import probatio as p

from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.helpers.typing import ConfigType

DOMAIN = "companion_lab_demo"
CONFIG_SCHEMA = cv.empty_config_schema(DOMAIN)


class Doorbell:
    """Arbitrate a single door call, including simultaneous answers."""

    def __init__(self, hub):
        """Keep the session local to this demo."""
        self.hub = hub
        self.legs = {}
        self.winner = None

    def ring(self, devices: list[str]) -> None:
        """Ask each available installation to ring once."""
        if self.legs:
            raise ServiceValidationError("The demo doorbell is busy")
        targets = self.hub.targets("calls.audio")
        call_id = uuid4()
        for device_id in dict.fromkeys(devices):
            if target := targets.get(device_id):
                leg = Echo(self)
                invitation = self.hub.ring(
                    device_id, target.user_id, "Demo doorbell", 30, leg, call_id=call_id
                )
                if invitation:
                    self.legs[leg] = invitation
        if not self.legs:
            raise ServiceValidationError("No selected phone is available")

    async def accept(self, leg: Echo) -> bool:
        """The first connected phone wins the demo."""
        if leg not in self.legs:
            raise ConnectionError
        if self.winner is not None:
            return False
        self.winner = leg
        await asyncio.gather(
            *(
                inv.end("answered_elsewhere")
                for other, inv in tuple(self.legs.items())
                if other is not leg
            )
        )
        return True

    async def cancel(self) -> None:
        """End only calls made by this demo."""
        await asyncio.gather(
            *(
                inv.end("hangup" if self.winner is leg else "cancelled")
                for leg, inv in tuple(self.legs.items())
            )
        )


class Echo(AudioStreamTrack):
    """Send only this answering phone's own audio back to it, on the LAN."""

    def __init__(self, door: Doorbell):
        """Keep the session local to this demo."""
        super().__init__()
        self.door = door
        self.connected = asyncio.Event()
        self.peer = None

    async def recv(self):
        """Discard samples until this connection wins."""
        track = self.peer.getReceivers()[0].track
        while True:
            frame = await track.recv()
            if self.door.winner is self:
                return frame

    async def async_answer(self) -> None:
        """Reserve no audio resources during ringing."""

    async def async_offer(self, sdp: str) -> str:
        """Answer one audio offer without using cloud services."""
        media = [row for row in sdp.splitlines() if row.startswith("m=")]
        if (
            len(media) != 1
            or not media[0].startswith("m=audio ")
            or "a=sendrecv" not in sdp.splitlines()
        ):
            raise ValueError("Expected a single two-way audio track")
        pc = self.peer = RTCPeerConnection(RTCConfiguration(iceServers=[]))

        @pc.on("connectionstatechange")
        async def changed():
            if pc.connectionState == "connected":
                self.connected.set()
            elif pc.connectionState == "failed" and self in self.door.legs:
                await self.door.legs[self].end("failed")

        await pc.setRemoteDescription(RTCSessionDescription(sdp, "offer"))
        pc.addTrack(self)
        await pc.setLocalDescription(await pc.createAnswer())
        if pc.getTransceivers()[0].currentDirection != "sendrecv":
            raise ValueError("Missing audio direction")
        return pc.localDescription.sdp

    async def async_candidate(self, fields: dict[str, Any]) -> None:
        """Forward ICE details to this connection."""
        value = fields["candidate"]
        candidate = None
        if value:
            candidate = candidate_from_sdp(value.removeprefix("candidate:"))
            candidate.sdpMid = fields.get("sdpMid")
            candidate.sdpMLineIndex = fields.get("sdpMLineIndex", 0)
        await self.peer.addIceCandidate(candidate)

    async def async_ready(self) -> bool:
        """Check connectivity before releasing audio."""
        await self.connected.wait()
        if self.peer.connectionState != "connected":
            raise ConnectionError
        return await self.door.accept(self)

    async def async_close(self, reason: str, *, withdraw: bool) -> None:
        """Detach pending and active participants on every termination path."""
        self.door.legs.pop(self, None)
        if self.door.winner is self:
            self.door.winner = None
        self.stop()
        if self.peer:
            await self.peer.close()


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Add the demo actions separately from the capability and call interface."""
    hub = hass.data["companion_lab"]
    door = Doorbell(hub)

    async def ring(call: ServiceCall) -> None:
        """Ask each available installation to ring once."""
        door.ring(call.data["device_ids"])

    async def cancel(call: ServiceCall) -> None:
        """End only calls made by this demo."""
        await door.cancel()

    async def notice(call: ServiceCall) -> None:
        targets = hub.targets("notify")
        selected = set(call.data["device_ids"]).intersection(targets)
        if not selected:
            raise ServiceValidationError("No selected device can receive the notice")
        for key in selected:
            hub.notify(key, targets[key].user_id, "Companion Lab is connected")

    schema = p.Schema(
        {
            p.Required("device_ids"): p.All(
                p.EnsureList(), [str], p.Length(min=1, max=16)
            )
        }
    )
    async_register_admin_service(hass, DOMAIN, "notice", notice, schema)
    async_register_admin_service(hass, DOMAIN, "ring", ring, schema)
    async_register_admin_service(hass, DOMAIN, "cancel", cancel)
    return True

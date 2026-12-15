"""Authenticated installation bindings shared by notices and incoming audio."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
import time
from typing import Any
from uuid import uuid4

from homeassistant.components import websocket_api
from homeassistant.config_entries import (
    SIGNAL_CONFIG_ENTRY_CHANGED,
    ConfigEntry,
    ConfigEntryChange,
    ConfigEntryState,
)
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.dispatcher import (
    async_dispatcher_connect,
    async_dispatcher_send,
)

from .calls import MAX_RING_SECONDS, Invitation, Provider, Unavailable

AVAILABLE = "companion_lab_availability"
CAPABILITIES = ("notify", "calls.audio")
VERSION = 1
RECONNECT_SECONDS = 15


@dataclass(frozen=True, slots=True)
class Target:
    """A provider can address this device without access to its credentials."""

    device_id: str
    user_id: str
    name: str
    capabilities: tuple[str, ...]


@dataclass(slots=True, eq=False)
class Binding:
    """A registration can resume only with the same authenticated login."""

    target: Target
    registration: str
    webhook: str = field(repr=False)
    token_id: str = field(repr=False)
    id: str = field(default_factory=lambda: str(uuid4()))
    connection: websocket_api.ActiveConnection | None = None
    subscription: int = 0
    grace: asyncio.TimerHandle | None = None

    def send(self, message: dict[str, Any]) -> None:
        """Send on the negotiated subscription only."""
        if self.connection is not None:
            self.connection.send_message(
                websocket_api.messages.event_message(self.subscription, message)
            )


class Hub:
    """Routes messages on HA's existing connection. No sockets or polling tasks."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Keep independent registries for each HA instance."""
        self.hass = hass
        self.loop = hass.loop
        self._bindings: dict[str, Binding] = {}
        self._calls: dict[str, Invitation] = {}
        self._unsubscribe: list[Callable[[], None]] = []

    @staticmethod
    def now_ms() -> int:
        """Return the absolute time for transport deadlines."""
        return time.time_ns() // 1_000_000

    def _identity(self, webhook: str, user_id: str) -> tuple[str, str, str]:
        registry = dr.async_get(self.hass)
        matches = []
        for entry in self.hass.config_entries.async_entries(
            "mobile_app", include_disabled=False
        ):
            if (
                entry.state is not ConfigEntryState.LOADED
                or entry.data.get("webhook_id") != webhook
                or entry.data.get("user_id") != user_id
            ):
                continue
            device = registry.async_get_device_by_identifier(
                ("mobile_app", entry.data.get("device_id", "")), entry.entry_id
            )
            if device and not device.disabled_by:
                matches.append(
                    (
                        entry.entry_id,
                        device.id,
                        device.name_by_user or device.name or entry.title,
                    )
                )
        if len(matches) != 1:
            raise Unavailable
        return matches[0]

    def _valid(self, binding: Binding) -> bool:
        if binding.connection and not binding.connection.user.is_active:
            return False
        entry = self.hass.config_entries.async_get_entry(binding.registration)
        if (
            not entry
            or entry.disabled_by
            or entry.state is not ConfigEntryState.LOADED
            or entry.data.get("webhook_id") != binding.webhook
            or entry.data.get("user_id") != binding.target.user_id
        ):
            return False
        device = dr.async_get(self.hass).async_get_device_by_identifier(
            ("mobile_app", entry.data.get("device_id", "")), binding.registration
        )
        return bool(
            device and not device.disabled_by and device.id == binding.target.device_id
        )

    @callback
    def _changed(self, change: ConfigEntryChange, entry: ConfigEntry) -> None:
        if entry.domain == "mobile_app":
            for binding in tuple(self._bindings.values()):
                if binding.registration == entry.entry_id and not self._valid(binding):
                    self._forget(binding, "revoked")

    @callback
    def _device_changed(self, event: Event) -> None:
        link = self._bindings.get(event.data["device_id"])
        if link and not self._valid(link):
            self._forget(link, "revoked")

    @callback
    def start(self) -> None:
        """Watch registration changes without polling."""
        self._unsubscribe = [
            async_dispatcher_connect(
                self.hass, SIGNAL_CONFIG_ENTRY_CHANGED, self._changed
            ),
            self.hass.bus.async_listen(
                dr.EVENT_DEVICE_REGISTRY_UPDATED, self._device_changed
            ),
        ]

    def _announce(self, device_id: str) -> None:
        async_dispatcher_send(self.hass, AVAILABLE, device_id)

    def target(self, device_id: str, capability: str) -> Target | None:
        """Maintain a pending call through brief network loss, never queue notices."""
        link = self._bindings.get(device_id)
        if not link or capability not in link.target.capabilities:
            return None
        if link.connection or (capability == "calls.audio" and link.grace):
            return link.target
        return None

    def targets(self, capability: str) -> dict[str, Target]:
        """Select installations by negotiated capability."""
        return {
            key: item
            for key in self._bindings
            if (item := self.target(key, capability))
        }

    def _forget(self, link: Binding, reason: str) -> None:
        key = link.target.device_id
        if self._bindings.get(key) is not link:
            return
        del self._bindings[key]
        if link.grace:
            link.grace.cancel()
        if call := self._calls.get(key):
            call.stop(reason)
        self._announce(key)

    def subscribe(self, connection: websocket_api.ActiveConnection, msg: dict) -> None:
        """Open or resume a single subscription on this connection."""
        user = connection.user
        if not user.is_active or not connection.refresh_token_id:
            raise Unavailable
        webhook = msg["webhook_id"]
        registration, key, name = self._identity(webhook, user.id)
        caps = tuple(item for item in CAPABILITIES if item in msg["capabilities"])
        if not caps:
            raise Unavailable
        link = self._bindings.get(key)
        if link and (
            link.registration != registration
            or link.webhook != webhook
            or link.target.user_id != user.id
            or link.token_id != connection.refresh_token_id
        ):
            raise Unavailable
        if any(other.connection is connection for other in self._bindings.values()):
            raise Unavailable
        target = Target(key, user.id, name, caps)
        if link is None:
            link = self._bindings[key] = Binding(
                target, registration, webhook, connection.refresh_token_id
            )
        elif link.connection is not None:
            raise Unavailable
        if link.grace:
            link.grace.cancel()
            link.grace = None
        link.connection, link.subscription, link.target = connection, msg["id"], target

        @callback
        def disconnect() -> None:
            if link.connection is not connection:
                return
            link.connection = None
            if self._bindings.get(key) is not link:
                return
            # HA removes an explicit unsubscribe before the callback. A socket
            # close invokes callbacks while subscriptions are still attached.
            if link.subscription not in connection.subscriptions:
                self._forget(link, "revoked")
                return
            call = self._calls.get(key)
            if call and call.state == "ringing":
                link.grace = self.loop.call_later(
                    RECONNECT_SECONDS, self._forget, link, "failed"
                )
            else:
                self._forget(link, "failed")

        connection.subscriptions[msg["id"]] = disconnect
        accepted = {"version": VERSION, "capabilities": list(caps)}
        connection.send_result(msg["id"], accepted)
        link.send({"type": "hello", **accepted, "binding_id": link.id})
        self._announce(key)
        if call := self._calls.get(key):
            if (
                call.binding is link
                and call.state == "ringing"
                and "calls.audio" in caps
            ):
                if call.describe()["remaining_ms"] > 0:
                    link.send(call.start_message())
            else:
                call.stop("revoked")

    def _target(self, device_id: str, user_id: str, capability: str) -> Binding:
        link = self._bindings.get(device_id)
        if (
            not link
            or not link.connection
            or capability not in link.target.capabilities
            or link.target.user_id != user_id
            or not self._valid(link)
        ):
            raise Unavailable
        return link

    def notify(self, device_id: str, user_id: str, message: str) -> None:
        """A non-call capability on the same connection."""
        if not message.strip():
            raise ValueError("Empty notice")
        self._target(device_id, user_id, "notify").send(
            {"type": "notification", "message": message[:256]}
        )

    def ring(
        self,
        device_id: str,
        user_id: str,
        caller: str,
        timeout: float,
        provider: Provider,
    ) -> Invitation | None:
        """Offer a call to one installation after the provider has authorized its user."""
        try:
            link = self._target(device_id, user_id, "calls.audio")
        except Unavailable:
            return None
        if device_id in self._calls or not 0 < timeout <= MAX_RING_SECONDS:
            return None
        call = self._calls[device_id] = Invitation(
            self, link, caller, timeout, provider
        )
        try:
            link.send(call.start_message())
        except Exception:
            call.stop("failed")
            raise
        return call

    def remove(self, call: Invitation) -> None:
        """Release the slot only if it still belongs to this invitation."""
        key = call.binding.target.device_id
        if self._calls.get(key) is call:
            del self._calls[key]
            if call.binding.grace:
                self._forget(call.binding, "failed")

    def resolve(
        self, connection: websocket_api.ActiveConnection, invitation_id: str
    ) -> Invitation:
        """Find a live invitation belonging to this authenticated subscription."""
        for link in self._bindings.values():
            if link.connection is connection and self._valid(link):
                call = self._calls.get(link.target.device_id)
                if call and call.binding is link and call.id == invitation_id:
                    return call
        raise Unavailable

    async def close(self) -> None:
        """Withdraw invitations and detach subscriptions on shutdown."""
        for unsubscribe in self._unsubscribe:
            unsubscribe()
        self._unsubscribe.clear()
        for link in tuple(self._bindings.values()):
            if link.grace:
                link.grace.cancel()
            if link.connection:
                link.connection.subscriptions.pop(link.subscription, None)
        self._bindings.clear()
        await asyncio.gather(*(call.revoke() for call in tuple(self._calls.values())))

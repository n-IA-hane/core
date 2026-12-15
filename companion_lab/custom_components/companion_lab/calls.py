"""One phone's invitation. The provider owns the call and awards the media session."""

import asyncio
import logging
from typing import TYPE_CHECKING, Any, Protocol
from uuid import UUID

if TYPE_CHECKING:
    from .hub import Binding, Hub

_LOGGER = logging.getLogger(__name__)
MAX_RING_SECONDS = 90
CONNECT_SECONDS = 25
END_REASONS = frozenset(
    {
        "cancelled",
        "answered_elsewhere",
        "timeout",
        "declined_elsewhere",
        "declined",
        "busy",
        "failed",
        "hangup",
        "revoked",
    }
)


class Provider(Protocol):
    """Implement for one authorized recipient. No SIP or platform-specific types."""

    async def async_answer(self) -> None:
        """Prepare this participant. Other devices can still win."""

    async def async_offer(self, sdp: str) -> str:
        """Negotiate one bidirectional audio track and return the SDP answer."""

    async def async_candidate(self, candidate: dict[str, Any]) -> None:
        """Forward a remote WebRTC candidate or end of candidates."""

    async def async_ready(self) -> bool:
        """Return True on adoption or False if another participant already won."""

    async def async_close(self, reason: str, *, withdraw: bool) -> None:
        """Release media once. Only withdraw this leg if the provider did not end it."""


class Unavailable(Exception):
    """Expired, unknown or unavailable to this installation."""


class Conflict(Exception):
    """An operation does not match the current stage of the invitation."""


class Invitation:
    """Bound the lifetime of a single offer, independently of other participants."""

    def __init__(
        self,
        hub: Hub,
        target: Binding,
        caller: str,
        timeout: float,
        provider: Provider,
        call_id: UUID,
    ) -> None:
        """Schedule expiry as soon as the provider offers the call."""
        self.hub = hub
        self.binding = target
        self.id = str(call_id)
        self.ring_seconds = timeout
        self.reason: str | None = None
        self.caller = caller[:128] or "Incoming call"
        self.provider = provider
        self.state = "ringing"
        self._lock = asyncio.Lock()
        self._offered = False
        self._candidates = 0
        self._deadline = hub.loop.time() + timeout
        self._expires_at_ms = hub.now_ms() + round(timeout * 1000)
        self._expiry = hub.loop.call_at(self._deadline, self.stop, "timeout")
        self._pending: asyncio.Task | None = None

    def _remaining(self) -> int:
        return max(0, round((self._deadline - self.hub.loop.time()) * 1000))

    def start_message(self) -> dict[str, Any]:
        """Only an opaque reference and a deadline may travel in a wake message."""
        return {
            "type": "call",
            "kind": "start",
            "invitation_id": self.id,
            "expires_at_ms": self._expires_at_ms,
        }

    def describe(self) -> dict[str, Any]:
        """Return caller details only to the authenticated recipient."""
        if self.reason:
            return {"state": "ended", "reason": self.reason}
        return {
            "invitation_id": self.id,
            "caller": self.caller,
            "state": self.state,
            "remaining_ms": self._remaining() if self.state == "ringing" else 0,
        }

    def stop(self, reason: str) -> None:
        """Handle expiry or revocation from the event loop."""
        if self.state != "ended":
            self.hub.hass.async_create_task(self._finish(reason, withdraw=True))

    async def revoke(self) -> None:
        """Withdraw a participant when its registration is removed."""
        await self._finish("revoked", withdraw=True)

    async def end(self, reason: str = "cancelled") -> None:
        """The provider withdrew this invitation, possibly in favor of a sibling."""
        await self._finish(reason, withdraw=False)

    async def _finish(self, reason: str, *, withdraw: bool) -> None:
        if reason == "expired":
            reason = "timeout"
        if reason not in END_REASONS:
            raise ValueError("Invalid call end reason")
        if self.state == "ended":
            return
        self.state = "ended"
        self._expiry.cancel()
        self.reason = reason
        self.hub.remove(self, reason)
        if self._pending and self._pending is not asyncio.current_task():
            self._pending.cancel()
        try:
            self.binding.send(
                {
                    "type": "call",
                    "kind": "end",
                    "invitation_id": self.id,
                    "reason": reason,
                }
            )
        finally:
            await self.provider.async_close(reason, withdraw=withdraw)

    async def _check(self, connection: Any) -> None:
        if self.state == "ended" or self.binding.connection is not connection:
            raise Unavailable
        if self.state != "active" and self.hub.loop.time() >= self._deadline:
            await self._finish(
                "timeout" if self.state == "ringing" else "failed", withdraw=True
            )
            raise Unavailable

    async def act(
        self, connection: Any, action: str, fields: dict[str, Any]
    ) -> dict[str, Any]:
        """Serialize negotiation, but never queue a hangup behind ICE."""
        await self._check(connection)
        if action == "get":
            return self.describe()
        if action in ("decline", "busy", "hangup"):
            if action != "hangup" and self.state != "ringing":
                raise Conflict
            await self._finish(
                "declined" if action == "decline" else action, withdraw=True
            )
            return self.describe()
        async with self._lock:
            await self._check(connection)
            try:
                reply = await self._step(action, fields)
            except Conflict, Unavailable:
                raise
            except asyncio.CancelledError:
                if self.state == "ended":
                    raise Unavailable from None
                await self._finish("failed", withdraw=True)
                raise
            except Exception as err:  # noqa: BLE001 - isolate provider errors from the shared socket.
                _LOGGER.debug("Call provider failed (%s)", type(err).__name__)
                await self._finish("failed", withdraw=True)
                raise Unavailable from None
            await self._check(connection)
            return reply

    async def _step(self, action: str, fields: dict[str, Any]) -> dict[str, Any]:
        if action == "answer" and self.state == "connecting":
            return self.describe()
        if action == "ready" and self.state == "active":
            return self.describe()
        if action == "answer" and self.state == "ringing":
            self._expiry.cancel()
            self.state = "connecting"
            self._deadline = self.hub.loop.time() + CONNECT_SECONDS
            self._expiry = self.hub.loop.call_at(self._deadline, self.stop, "failed")
            await self._run(self.provider.async_answer())
        elif action == "offer" and self.state == "connecting" and not self._offered:
            sdp = await self._run(self.provider.async_offer(fields["sdp"]))
            self._offered = True
            return {"type": "answer", "sdp": sdp}
        elif action == "candidate" and self._offered and self._candidates < 48:
            self._candidates += 1
            await self._run(self.provider.async_candidate(fields))
            return {}
        elif action == "ready" and self._offered and self.state == "connecting":
            if not await self._run(self.provider.async_ready()):
                await self.end("answered_elsewhere")
                raise Unavailable
            self._expiry.cancel()
            self.state = "active"
        else:
            raise Conflict
        return self.describe()

    async def _run(self, operation):
        # Cancel only the provider operation on teardown, never HA's WS worker.
        task = self._pending = self.hub.hass.async_create_task(operation)
        try:
            async with asyncio.timeout(15):
                result = await task
            if self.state == "ended":
                raise Unavailable
            return result
        finally:
            self._pending = None

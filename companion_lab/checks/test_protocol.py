"""Conformance checks against real output, including shared platform fixtures."""

import json
from pathlib import Path
from unittest.mock import AsyncMock

from custom_components.companion_lab.calls import END_REASONS
from custom_components.companion_lab.hub import CAPABILITIES, Hub
from jsonschema import Draft202012Validator
import pytest
from pytest_homeassistant.typing import WebSocketGenerator

from homeassistant.core import HomeAssistant

from .client import Handset, act, subscribe

PROTOCOL = Path(__file__).parents[1] / "protocol"
SPEC = json.loads((PROTOCOL / "v1.schema.json").read_text())
VECTORS = json.loads((PROTOCOL / "vectors.json").read_text())
VALIDATOR = Draft202012Validator(SPEC)


def test_contract_and_examples() -> None:
    """Check the examples shared with Android, iOS and the wake simulator."""
    Draft202012Validator.check_schema(SPEC)
    for name in ("hello", "start", "end", "wake"):
        VALIDATOR.validate(VECTORS[name])
    assert VECTORS["wake"] == {
        **VECTORS["start"],
        "binding_id": VECTORS["hello"]["binding_id"],
        "version": 1,
    }
    assert set(SPEC["$defs"]["end"]["properties"]["reason"]["enum"]) == END_REASONS
    assert (
        tuple(SPEC["$defs"]["accepted"]["properties"]["capabilities"]["items"]["enum"])
        == CAPABILITIES
    )


@pytest.mark.parametrize(
    "extra",
    [
        {"caller": "John"},
        {"sdp": "opaque"},
        {"token": "secret"},
        {"webhook_id": "registration"},
        {"url": "https://example.test/"},
    ],
)
def test_wake_has_no_personal_or_signaling_data(extra: dict) -> None:
    """Reject data that must stay on the authenticated channel."""
    assert not VALIDATOR.is_valid({**VECTORS["wake"], **extra})
    assert not VALIDATOR.is_valid({**VECTORS["start"], **extra})


async def test_real_messages(
    hass: HomeAssistant, hub: Hub, handset: Handset, hass_ws_client: WebSocketGenerator
) -> None:
    """Compare real connection events with the portable schema."""
    mobile, phone = handset("speaker")
    client = await hass_ws_client(hass)
    VALIDATOR.validate((await subscribe(client, "speaker"))["result"])
    hello = (await client.receive_json())["event"]
    VALIDATOR.validate(hello)
    hub.notify(phone.id, mobile.data["user_id"], "Ready")
    VALIDATOR.validate((await client.receive_json())["event"])
    provider = AsyncMock()
    provider.async_offer.return_value = "answer"
    provider.async_ready.return_value = True
    call = hub.ring(phone.id, mobile.data["user_id"], "The door", 10, provider)
    start = (await client.receive_json())["event"]
    VALIDATOR.validate(start)
    VALIDATOR.validate({**start, "binding_id": hello["binding_id"], "version": 1})
    for i, (action, data) in enumerate(
        (
            ("get", {}),
            ("answer", {}),
            ("offer", {"sdp": "offer"}),
            ("candidate", {"candidate": ""}),
            ("ready", {}),
        ),
        start=2,
    ):
        VALIDATOR.validate(
            {
                "type": "companion_lab/call",
                "action": action,
                "invitation_id": call.id,
                **data,
            }
        )
        VALIDATOR.validate((await act(client, call, action, i, **data))["result"])
    await call.end("hangup")
    VALIDATOR.validate((await client.receive_json())["event"])
    ended = (await act(client, call, "get", 7))["result"]
    VALIDATOR.validate(ended)
    assert ended == {"state": "ended", "reason": "hangup"}
    assert not VALIDATOR.is_valid({**ended, "caller": "The door"})

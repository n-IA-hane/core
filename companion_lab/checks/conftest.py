"""Run against the native Home Assistant test fixtures."""

from collections.abc import AsyncIterator, Iterator

from custom_components import companion_lab
from custom_components.companion_lab.hub import Hub
import pytest
from pytest_homeassistant.common import MockConfigEntry

from homeassistant.auth.models import User
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.setup import async_setup_component

from .client import Handset


@pytest.fixture
async def hub(hass: HomeAssistant) -> AsyncIterator[Hub]:
    """Run the Lab on the HA fixture's own WebSocket server."""
    assert await async_setup_component(hass, "websocket_api", {})
    assert await companion_lab.async_setup(hass, {})
    instance = hass.data[companion_lab.DOMAIN]
    yield instance
    await instance.close()


@pytest.fixture
def handset(hass: HomeAssistant, hass_admin_user: User) -> Iterator[Handset]:
    """Create real device records for each mobile registration."""
    created = []

    def register(
        name: str, owner: User | None = None
    ) -> tuple[MockConfigEntry, dr.DeviceEntry]:
        data = {
            "device_id": name,
            "webhook_id": "test-" + name,
            "user_id": (owner or hass_admin_user).id,
        }
        entry = MockConfigEntry(
            domain="mobile_app", title=name, data=data, state=ConfigEntryState.LOADED
        )
        entry.add_to_hass(hass)
        created.append(entry)
        device = dr.async_get(hass).async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={("mobile_app", name)},
            name=name,
        )
        return entry, device

    yield register
    for entry in created:
        entry.mock_state(hass, ConfigEntryState.NOT_LOADED)

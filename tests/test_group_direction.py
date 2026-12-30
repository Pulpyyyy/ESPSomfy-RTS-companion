"""Which way a group runs: the same way as each of its members on its own.

flipPosition only mirrors the positions the firmware reports, never the commands,
so it must not reverse a group. Only awnings open on Down.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from homeassistant.const import CONF_HOST, CONF_PIN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.espsomfy_rts_companion.const import DOMAIN

from .conftest import API_URL, DISCOVERY_PAYLOAD, DISCOVERY_URL, HOST, LOGIN_URL, SERVER_ID

ROLLER = 0
AWNING = 3


def _shade(shade_id: int, shade_type: int, flip_position: bool) -> dict:
    return {
        "shadeId": shade_id, "type": shade_type, "shadeType": shade_type,
        "name": f"Shade {shade_id}",
        "remoteAddress": 100000 + shade_id, "direction": 0, "position": 50, "target": 50,
        "myPos": -1, "tiltType": 0, "tiltPosition": -1, "tiltDirection": 0,
        "flipCommands": False, "flipPosition": flip_position, "paired": True,
        "bitLength": 56, "proto": 0, "flags": 0,
    }


@pytest.mark.parametrize(
    ("members", "open_calls", "close_calls"),
    [
        ([(ROLLER, False), (ROLLER, False)], ["open_group"], ["close_group"]),
        ([(ROLLER, True), (ROLLER, True)], ["open_group"], ["close_group"]),
        ([(ROLLER, True), (ROLLER, False)], ["open_group"], ["close_group"]),
        ([(AWNING, False), (AWNING, False)], ["close_group"], ["open_group"]),
        ([(AWNING, True), (AWNING, True)], ["close_group"], ["open_group"]),
        # Opposite commands: one group frame cannot serve both.
        (
            [(ROLLER, False), (AWNING, False)],
            ["close_shade", "open_shade"],
            ["close_shade", "open_shade"],
        ),
    ],
    ids=["plain", "inverted", "partly-inverted", "awnings", "inverted-awnings", "mixed"],
)
async def test_group_runs_the_way_of_its_members(
    hass: HomeAssistant, aioclient_mock, members, open_calls, close_calls
) -> None:
    """Open and close reach the board as the members themselves would send them."""
    shades = [_shade(i, kind, flip) for i, (kind, flip) in enumerate(members, 1)]
    group = {
        "groupId": 1, "name": "All", "remoteAddress": 200001, "roomId": 0, "flags": 0,
        "bitLength": 56, "proto": 0, "flipCommands": False, "repeats": 2, "sortOrder": 0,
        "linkedShades": shades,
    }
    aioclient_mock.get(DISCOVERY_URL, json=DISCOVERY_PAYLOAD)
    aioclient_mock.put(LOGIN_URL, json={"success": True, "apiKey": "0123456789"})
    aioclient_mock.get(f"{API_URL}/shades", json=shades)
    aioclient_mock.get(f"{API_URL}/groups", json=[group])
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_HOST: HOST, CONF_PIN: "1234"},
        unique_id=f"espsomfy_{SERVER_ID}",
    )
    entry.add_to_hass(hass)
    with patch(
        "custom_components.espsomfy_rts_companion.controller.ESPSomfyController.ws_connect",
        return_value=None,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    controller = entry.runtime_data
    entity_id = er.async_get(hass).async_get_entity_id(
        "cover", DOMAIN, f"{controller.unique_id}_group1"
    )
    assert entity_id is not None

    for service, expected in (("open_cover", open_calls), ("close_cover", close_calls)):
        sent: list[str] = []
        names = ("open_group", "close_group", "open_shade", "close_shade")
        mocks = {
            name: AsyncMock(side_effect=lambda *_, _name=name, **__: sent.append(_name))
            for name in names
        }
        with patch.multiple(controller.api, **mocks):
            await hass.services.async_call(
                "cover", service, {"entity_id": entity_id}, blocking=True
            )
            await hass.async_block_till_done()
        assert sorted(sent) == expected

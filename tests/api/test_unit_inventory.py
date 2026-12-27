"""Inventory reads for safe local device removal."""

from unittest.mock import AsyncMock, patch

import pytest

from custom_components.melcloudhome.api.client import MELCloudHomeClient
from custom_components.melcloudhome.api.const_shared import API_USER_CONTEXT
from custom_components.melcloudhome.api.exceptions import ApiError


def _building(*, ata=(), atw=()):
    return {
        "airToAirUnits": [{"id": unit_id} for unit_id in ata],
        "airToWaterUnits": [{"id": unit_id} for unit_id in atw],
    }


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ({"buildings": [], "guestBuildings": []}, set()),
        (
            {
                "buildings": [_building(ata=("own-ata",), atw=("own-atw",))],
                "guestBuildings": [_building(ata=("guest-ata",), atw=("guest-atw",))],
            },
            {"own-ata", "own-atw", "guest-ata", "guest-atw"},
        ),
    ],
)
async def test_unit_inventory(payload, expected):
    """Both types and guest units are counted; explicit empty lists are valid."""
    client = MELCloudHomeClient()
    with patch.object(
        client, "_api_request", AsyncMock(return_value=payload)
    ) as request:
        assert await client.get_unit_inventory() == expected
        request.assert_awaited_once_with("GET", API_USER_CONTEXT)


@pytest.mark.parametrize(
    "payload",
    [
        None,
        {},
        {"buildings": []},
        {"guestBuildings": []},
        {"buildings": None, "guestBuildings": []},
        {"buildings": [{}], "guestBuildings": []},
        {"buildings": [{"airToAirUnits": []}], "guestBuildings": []},
        {"buildings": [{"airToWaterUnits": []}], "guestBuildings": []},
        {"buildings": [None], "guestBuildings": []},
        {
            "buildings": [],
            "guestBuildings": [{"airToAirUnits": [], "airToWaterUnits": None}],
        },
        {"buildings": [_building(ata=(None,))], "guestBuildings": []},
        {"buildings": [_building(atw=("",))], "guestBuildings": []},
        {
            "buildings": [{"airToAirUnits": [None], "airToWaterUnits": []}],
            "guestBuildings": [],
        },
    ],
)
async def test_incomplete_unit_inventory_is_not_empty(payload):
    """A missing or invalid field must never masquerade as an empty inventory."""
    client = MELCloudHomeClient()
    with (
        patch.object(client, "_api_request", AsyncMock(return_value=payload)),
        pytest.raises(ApiError),
    ):
        await client.get_unit_inventory()

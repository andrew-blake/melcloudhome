"""Units expose the cloud's isConnected flag, and a missing flag stays unknown.

The /context unit carries a top-level isConnected boolean next to timeZone and
rssi (see docs/archive/research/ATW/user_context_ata_only_anonymized.json). A
unit that omits it must not read as disconnected, so the model keeps None
rather than coercing it to False.
"""

import copy

import pytest

from custom_components.melcloudhome.api.models_ata import AirToAirUnit
from custom_components.melcloudhome.api.models_atw import AirToWaterUnit
from custom_components.melcloudhome.api.parsing import parse_optional_bool
from tests.api.fixtures.atw_fixtures import ATW_UNIT_HEATING_DHW


def _ata_data() -> dict:
    return {
        "id": "test-unit-id",
        "givenDisplayName": "Test Unit",
        "settings": [],
        "capabilities": {},
    }


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (True, True),
        (False, False),
        ("True", True),
        ("false", False),
        (None, None),
        ("", None),
        ("maybe", None),
        (1, None),
    ],
)
def test_parse_optional_bool(value, expected):
    assert parse_optional_bool(value) is expected


def test_ata_unit_parses_is_connected_false():
    data = _ata_data()
    data["isConnected"] = False
    assert AirToAirUnit.from_dict(data).is_connected is False


def test_ata_unit_parses_is_connected_true():
    data = _ata_data()
    data["isConnected"] = True
    assert AirToAirUnit.from_dict(data).is_connected is True


def test_ata_unit_is_connected_is_none_when_absent():
    assert AirToAirUnit.from_dict(_ata_data()).is_connected is None


def test_atw_unit_parses_is_connected_false():
    data = copy.deepcopy(ATW_UNIT_HEATING_DHW)
    data["isConnected"] = False
    assert AirToWaterUnit.from_dict(data).is_connected is False


def test_atw_unit_is_connected_is_none_when_absent():
    data = copy.deepcopy(ATW_UNIT_HEATING_DHW)
    data.pop("isConnected", None)
    assert AirToWaterUnit.from_dict(data).is_connected is None

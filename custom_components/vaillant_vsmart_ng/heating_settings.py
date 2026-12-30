"""Heating settings that the regular homesdata response reports for homes and rooms.

A setting that is None was not reported, or not with a valid value; False and 0 are
reported values. No Home Assistant or HTTP imports.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from vaillant_netatmo_api_ng import Home, api_number

_ROOM_OFFSET = "measure_offset_NAVaillant_temperature"


@dataclass(frozen=True)
class HeatingSettings:
    """The settings of one home; room_offsets has every room of the home, in °C."""

    anticipation: bool | None = None
    room_offsets: Mapping[str, float | None] = field(default_factory=dict)


def _room_offsets(rooms: Any) -> dict[str, float | None]:
    """Return the offset of each room; repeated room records count only if they agree."""

    offsets: dict[str, float | None] = {}
    for room in rooms if isinstance(rooms, list) else []:
        room_id = room.get("id")
        offset = api_number(room.get(_ROOM_OFFSET))
        if room_id in offsets and offsets[room_id] != offset:
            offset = None
        offsets[room_id] = offset
    return offsets


def resolve_heating_settings(homes: Iterable[Home]) -> dict[str, HeatingSettings]:
    """Return the reported settings by home ID."""

    settings = {}
    for home in homes:
        anticipation = home.record.get("anticipation")
        settings[home.id] = HeatingSettings(
            anticipation if isinstance(anticipation, bool) else None,
            _room_offsets(home.record.get("rooms")),
        )
    return settings

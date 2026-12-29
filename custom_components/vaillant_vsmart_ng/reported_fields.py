"""Look up the raw homestatus records of gateways and thermostats by stable IDs.

A record that is missing means that homestatus could not be read, or could not be
mapped, at this refresh. A field that is missing from a record was not reported;
0 and False are reported values.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any


def _drop_conflicts(pairs: Iterable[tuple[str, dict]]) -> dict[str, dict]:
    """Index records by ID, leaving out IDs whose records disagree."""

    records: dict[str, dict] = {}
    conflicting: set[str] = set()
    for record_id, record in pairs:
        if records.setdefault(record_id, record) != record:
            conflicting.add(record_id)
    return {key: value for key, value in records.items() if key not in conflicting}


def resolve_module_records(home_statuses: Mapping[str, Any]) -> dict[str, dict]:
    """Return the raw module records of all homes by module ID."""

    return _drop_conflicts(
        item
        for status in home_statuses.values()
        for item in status.module_records.items()
    )


def resolve_room_records(homes, home_statuses: Mapping[str, Any]) -> dict[str, dict]:
    """Return the raw room record of each module, using homesdata rooms[].module_ids."""

    return _drop_conflicts(
        (module_id, home_statuses[home.id].room_records[room.id])
        for home in homes
        if home.id in home_statuses
        for room in home.rooms
        if room.id in home_statuses[home.id].room_records
        for module_id in room.module_ids
    )

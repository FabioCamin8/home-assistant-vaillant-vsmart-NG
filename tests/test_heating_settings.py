"""Heating anticipation per home and temperature offset per room.

The real library client runs against a fake cloud: only the HTTP transport is replaced.
"""

import asyncio
from datetime import timedelta
import json
import logging
from pathlib import Path
import traceback
from types import SimpleNamespace

from homeassistant.components.number import NumberMode
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM
import httpx
import pytest
from vaillant_netatmo_api_ng import (
    MIGO_PROFILE,
    VAILLANT_PROFILE,
    ThermostatClient,
    Token,
    TokenStore,
)

from custom_components.vaillant_vsmart_ng import entity as entity_module, number, switch
from custom_components.vaillant_vsmart_ng.const import DOMAIN
from custom_components.vaillant_vsmart_ng.entity import (
    READ_BACK_DELAYS,
    VaillantCoordinator,
)

OFFSET = "measure_offset_NAVaillant_temperature"
WRITES = ("sethomedata", "setroommeasureoffset")


class Cloud:
    """Two homes; the second one has two rooms, each with its own thermostat."""

    def __init__(self):
        """Start with false and 0, which are valid values."""

        self.homes = [
            self.home("home-a", {"room-a": ["thermostat-a"]}),
            self.home(
                "home-b", {"room-b": ["thermostat-b"], "room-c": ["thermostat-c"]}
            ),
        ]
        self.gateways = {
            "gateway-a": ["thermostat-a"],
            "gateway-b": ["thermostat-b", "thermostat-c"],
        }
        self.requests = []
        self.stale_reads = 0  # homesdata answers that still have the old value
        self.pending = []
        self.write_answer = (200, {"status": "ok"})
        self.read_answers = []  # overrides for the next homesdata answers

    @staticmethod
    def home(home_id, rooms):
        """Return a homesdata record."""

        return {
            "id": home_id,
            "anticipation": False,
            "rooms": [
                {"id": room_id, "module_ids": module_ids, OFFSET: 0}
                for room_id, module_ids in rooms.items()
            ],
        }

    def room(self, room_id):
        """Return the record of a room."""

        return next(
            room for home in self.homes for room in home["rooms"] if room["id"] == room_id
        )

    def paths(self):
        """Return the requested endpoints, without the measurements."""

        return [path for path, _ in self.requests if path != "getmeasure"]

    def writes(self):
        """Return the commands."""

        return [request for request in self.requests if request[0] in WRITES]

    def apply(self, path, data):
        """Apply a command to the addressed home or room only."""

        if path == "sethomedata":
            home = next(h for h in self.homes if h["id"] == data["home"]["id"])
            home["anticipation"] = data["home"]["anticipation"]
        else:
            home = next(h for h in self.homes if h["id"] == data["home_id"])
            room = next(r for r in home["rooms"] if r["id"] == data["room_id"])
            room[OFFSET] = data["offset"]

    def answer(self, path, data):
        """Return the status code and body of one answer, or the exception to raise."""

        if path in WRITES:
            if self.write_answer == (200, {"status": "ok"}):
                self.pending.append((path, data))
            return self.write_answer
        if path == "homesdata":
            if self.read_answers:
                return self.read_answers.pop(0)
            if self.pending and self.stale_reads:
                self.stale_reads -= 1
            else:
                while self.pending:
                    self.apply(*self.pending.pop(0))
            return 200, {"status": "ok", "body": {"homes": self.homes}}
        if path == "getthermostatsdata":
            devices = [
                {
                    "_id": gateway,
                    "type": "NAVaillant",
                    "system_mode": "winter",
                    "modules": [
                        {"_id": module, "type": "NAThermVaillant"} for module in modules
                    ],
                }
                for gateway, modules in self.gateways.items()
            ]
            return 200, {"status": "ok", "body": {"devices": devices}}
        if path == "homestatus":
            return 200, {"status": "ok", "body": {"home": {"rooms": [], "modules": []}}}
        return 200, {"status": "ok", "body": []}

    async def handle(self, request):
        """Answer one HTTP request."""

        path = request.url.path.rsplit("/", 1)[-1]
        is_json = request.headers["content-type"].startswith("application/json")
        data = json.loads(request.content) if is_json else None
        self.requests.append((path, data))
        answer = self.answer(path, data)
        if isinstance(answer, Exception):
            raise answer
        status_code, body = answer
        content = {"text": body} if isinstance(body, str) else {"json": body}
        response = httpx.Response(status_code, **content)
        response.elapsed = timedelta(0)
        return response


class Setup:
    """The coordinator and the settings entities that both platforms added."""

    def __init__(self, hass, cloud, profile):
        """Build a coordinator around a real client."""

        token = Token({"access_token": "a", "refresh_token": "r", "expires_at": ""})
        self.client = ThermostatClient(
            httpx.AsyncClient(transport=httpx.MockTransport(cloud.handle)),
            TokenStore("client", "secret", token, lambda _token: None),
            profile=profile,
        )
        self.coordinator = VaillantCoordinator(hass, self.client)
        self.entities = {}
        self.unload = []

    def add(self, entities):
        """Collect the settings entities, refusing a unique ID added twice."""

        for entity in entities:
            if hasattr(entity, "reported_value"):
                assert entity.unique_id not in self.entities
                self.entities[entity.unique_id] = entity


@pytest.fixture
def sleeps(monkeypatch):
    """Record the read-back delays instead of waiting."""

    recorded = []
    real_sleep = asyncio.sleep

    async def fake_sleep(delay):
        recorded.append(delay)
        await real_sleep(0)

    monkeypatch.setattr(entity_module.asyncio, "sleep", fake_sleep)
    return recorded


@pytest.fixture
async def start(hass, sleeps):
    """Return a function that refreshes once and sets up both platforms."""

    setups = []

    async def _start(cloud, profile=VAILLANT_PROFILE):
        setup = Setup(hass, cloud, profile)
        setups.append(setup)
        await setup.coordinator.async_refresh()
        hass.data.setdefault(DOMAIN, {})["entry"] = setup.coordinator
        entry = SimpleNamespace(entry_id="entry", async_on_unload=setup.unload.append)
        for platform in (switch, number):
            await platform.async_setup_entry(hass, entry, setup.add)
        sleeps.clear()
        cloud.requests.clear()
        return setup

    yield _start
    for setup in setups:
        for unload in setup.unload:
            unload()
        await setup.client._client.aclose()


@pytest.mark.parametrize("profile", [VAILLANT_PROFILE, MIGO_PROFILE])
async def test_one_switch_per_home_and_one_number_per_room(start, profile):
    """False and 0 create the entities, attached to the right gateway or thermostat."""

    setup = await start(Cloud(), profile)

    assert {
        unique_id: getattr(entity, "_module_id", entity._device_id)
        for unique_id, entity in setup.entities.items()
    } == {
        "home-a_anticipation": "gateway-a",
        "home-b_anticipation": "gateway-b",
        "room-a_temperature_offset": "thermostat-a",
        "room-b_temperature_offset": "thermostat-b",
        "room-c_temperature_offset": "thermostat-c",
    }
    assert setup.entities["home-a_anticipation"].is_on is False
    assert setup.entities["room-a_temperature_offset"].native_value == 0
    assert all(entity.available for entity in setup.entities.values())


async def test_a_refresh_sends_no_extra_request(hass, start):
    """The values come from the homesdata request that every refresh already sends."""

    cloud = Cloud()
    setup = await start(cloud)
    await setup.coordinator.async_refresh()

    assert cloud.paths() == [
        "homesdata", "getthermostatsdata", "homestatus", "homestatus"
    ]


@pytest.mark.parametrize("value", [None, 0, "false"])
async def test_anticipation_needs_a_boolean(start, value):
    """An invalid value creates no switch, and no default is shown."""

    cloud = Cloud()
    cloud.homes[0]["anticipation"] = value
    setup = await start(cloud)

    assert "home-a_anticipation" not in setup.entities
    assert "home-b_anticipation" in setup.entities


@pytest.mark.parametrize("value", [None, False, "0"])
async def test_offset_needs_a_number(start, value):
    """An invalid value creates no number, and no default is shown."""

    cloud = Cloud()
    cloud.room("room-b")[OFFSET] = value
    setup = await start(cloud)

    assert "room-b_temperature_offset" not in setup.entities
    assert "room-c_temperature_offset" in setup.entities


async def test_field_and_room_reported_later_add_their_entities_once(start):
    """No reload is needed, even for a room that homesdata did not list at first."""

    cloud = Cloud()
    del cloud.homes[0]["anticipation"]
    late_room = cloud.homes[1]["rooms"].pop()
    setup = await start(cloud)
    assert len(setup.entities) == 3

    cloud.homes[0]["anticipation"] = True
    cloud.homes[1]["rooms"].append(late_room)
    await setup.coordinator.async_refresh()
    assert setup.entities["home-a_anticipation"].is_on is True
    assert setup.entities["room-c_temperature_offset"].native_value == 0

    await setup.coordinator.async_refresh()  # add() fails on a duplicate.
    assert len(setup.entities) == 5


async def test_missing_field_is_unknown_and_missing_room_is_unavailable(start):
    """Neither shows the old value or a default, and both recover."""

    cloud = Cloud()
    setup = await start(cloud)
    anticipation = setup.entities["home-a_anticipation"]
    offset_a = setup.entities["room-a_temperature_offset"]
    offset_b = setup.entities["room-b_temperature_offset"]

    del cloud.homes[0]["anticipation"], cloud.room("room-a")[OFFSET]
    room_b = cloud.homes[1]["rooms"].pop(0)
    await setup.coordinator.async_refresh()
    assert anticipation.available and anticipation.is_on is None
    assert offset_a.available and offset_a.native_value is None
    assert not offset_b.available

    cloud.homes[0]["anticipation"] = True
    cloud.room("room-a")[OFFSET] = -0.5
    cloud.homes[1]["rooms"].append(room_b)
    await setup.coordinator.async_refresh()
    assert anticipation.is_on is True
    assert offset_a.native_value == -0.5
    assert offset_b.available and offset_b.native_value == 0


async def test_conflicting_room_records_are_not_used(start):
    """Repeated room records count only if they agree."""

    cloud = Cloud()
    cloud.homes[0]["rooms"].append({**cloud.room("room-a"), OFFSET: 1})
    cloud.homes[1]["rooms"].append({**cloud.room("room-b")})
    setup = await start(cloud)

    assert "room-a_temperature_offset" not in setup.entities
    assert setup.entities["room-b_temperature_offset"].native_value == 0


async def test_shared_room_and_shared_home_get_one_entity(start):
    """Two thermostats in a room, or two gateways in a home, do not repeat a setting."""

    cloud = Cloud()
    cloud.homes = [cloud.home("home", {"room": ["thermostat-1", "thermostat-2"]})]
    cloud.gateways = {"gateway-2": ["thermostat-2"], "gateway-1": ["thermostat-1"]}
    setup = await start(cloud)

    assert set(setup.entities) == {"home_anticipation", "room_temperature_offset"}
    assert setup.entities["home_anticipation"]._device_id == "gateway-1"
    assert setup.entities["room_temperature_offset"]._module_id == "thermostat-1"


@pytest.mark.parametrize("profile", [VAILLANT_PROFILE, MIGO_PROFILE])
@pytest.mark.parametrize("value", [True, False])
async def test_anticipation_is_written_to_its_own_home(start, profile, value):
    """Only anticipation is sent, and one read confirms it."""

    cloud = Cloud()
    cloud.homes[0]["anticipation"] = cloud.homes[1]["anticipation"] = not value
    setup = await start(cloud, profile)

    entity = setup.entities["home-b_anticipation"]
    await (entity.async_turn_on() if value else entity.async_turn_off())

    assert cloud.writes() == [
        ("sethomedata", {"home": {"id": "home-b", "anticipation": value}})
    ]
    assert cloud.paths() == ["sethomedata", "homesdata"]
    assert entity.is_on is value
    assert setup.entities["home-a_anticipation"].is_on is not value


@pytest.mark.parametrize("profile", [VAILLANT_PROFILE, MIGO_PROFILE])
@pytest.mark.parametrize(
    ("before", "requested", "sent"),
    [(0, 0.1, 0.1), (0.1, 0, 0), (0, -1.5, -1.5), (0, 0.1 + 0.2, 0.3)],
)
async def test_offset_is_written_to_its_own_room(start, profile, before, requested, sent):
    """The second room of the second home gets the value, and nothing else changes."""

    cloud = Cloud()
    cloud.room("room-c")[OFFSET] = before
    setup = await start(cloud, profile)

    entity = setup.entities["room-c_temperature_offset"]
    await entity.async_set_native_value(requested)

    assert cloud.writes() == [
        (
            "setroommeasureoffset",
            {
                "home_id": "home-b",
                "room_id": "room-c",
                "data_type": "temperature",
                "device_type": "NAVaillant",
                "offset": sent,
            },
        )
    ]
    assert cloud.paths() == ["setroommeasureoffset", "homesdata"]
    assert entity.native_value == sent
    assert setup.entities["room-a_temperature_offset"].native_value == 0
    assert setup.entities["room-b_temperature_offset"].native_value == 0


@pytest.mark.parametrize("profile", [VAILLANT_PROFILE, MIGO_PROFILE])
@pytest.mark.parametrize("unique_id", ["home-b_anticipation", "room-c_temperature_offset"])
async def test_delayed_value_is_read_again_without_resending(
    start, sleeps, profile, unique_id
):
    """The old value stays visible until homesdata reports the new one."""

    cloud = Cloud()
    cloud.stale_reads = 2
    setup = await start(cloud, profile)
    entity = setup.entities[unique_id]
    shown = []
    setup.unload.append(
        setup.coordinator.async_add_listener(lambda: shown.append(entity.reported_value))
    )

    if unique_id == "home-b_anticipation":
        await entity.async_turn_on()
        assert shown == [False, False, True]
    else:
        await entity.async_set_native_value(0.5)
        assert shown == [0, 0, 0.5]

    assert len(cloud.writes()) == 1
    assert cloud.paths()[1:] == ["homesdata"] * 3
    assert sleeps == list(READ_BACK_DELAYS[:3])


async def test_unconfirmed_value_is_reported_after_the_last_read(start, sleeps):
    """The number of reads is limited, and the entity keeps the reported value."""

    cloud = Cloud()
    cloud.stale_reads = 100
    setup = await start(cloud)
    entity = setup.entities["home-a_anticipation"]

    with pytest.raises(HomeAssistantError, match="not confirmed yet"):
        await entity.async_turn_on()
    assert entity.is_on is False
    assert len(cloud.writes()) == 1
    assert cloud.paths()[1:] == ["homesdata"] * len(READ_BACK_DELAYS)
    assert sleeps == list(READ_BACK_DELAYS)

    cloud.stale_reads = 0
    await setup.coordinator.async_refresh()
    assert entity.is_on is True


PRIVATE = "private-value"
CONTROLS = pytest.mark.parametrize(
    "unique_id", ["home-b_anticipation", "room-c_temperature_offset"]
)


async def change(entity):
    """Change either control to a value that differs from the reported one."""

    if hasattr(entity, "async_turn_on"):
        await entity.async_turn_on()
    else:
        await entity.async_set_native_value(1)


def assert_nothing_private(error, caplog):
    """Check the message, the traceback Home Assistant could log, and every log line."""

    shown = "".join(traceback.format_exception(error)) + caplog.text
    for value in (PRIVATE, "home-b", "room-c"):
        assert value not in shown


@pytest.mark.parametrize(
    ("answer", "message", "reason"),
    [
        ((200, {"status": "ok", "error": {"code": 21, "message": PRIVATE}}),
         "rejected", "NonOkResponseException"),
        ((200, {"status": "ok", "body": {"errors": [{"code": 6, "id": PRIVATE}]}}),
         "rejected", "NonOkResponseException"),
        ((400, {"error": PRIVATE}), "rejected", "RequestClientException, HTTP 400"),
        ((404, {"error": PRIVATE}), "rejected", "RequestUnsupportedException, HTTP 404"),
        ((429, {"error": PRIVATE}), "rejected", "RequestBackoffException, HTTP 429"),
        ((500, {"error": PRIVATE}), "may have been applied",
         "RequestServerException, HTTP 500"),
        ((200, f"<html>{PRIVATE}</html>"), "may have been applied", "JSONDecodeError"),
        (httpx.ReadTimeout(PRIVATE), "may have been applied", "NetworkTimeoutException"),
    ],
    ids=["error", "errors", "400", "404", "429", "500", "not-json", "timeout"],
)
@CONTROLS
async def test_failed_command_is_sent_once_and_shows_nothing_private(
    start, caplog, unique_id, answer, message, reason
):
    """Rejected and uncertain commands differ; none is resent or read back."""

    caplog.set_level(logging.DEBUG)
    cloud = Cloud()
    cloud.write_answer = answer
    setup = await start(cloud)
    caplog.clear()

    with pytest.raises(HomeAssistantError, match=message) as error:
        await change(setup.entities[unique_id])

    assert len(cloud.requests) == len(cloud.writes()) == 1
    assert not setup.entities[unique_id].reported_value
    assert any(line.endswith(f": {reason}") for line in caplog.messages)
    assert_nothing_private(error.value, caplog)


@pytest.mark.parametrize(
    "answers",
    [
        [(429, {"error": PRIVATE})],
        [(200, {"status": "error", "error": PRIVATE})] * len(READ_BACK_DELAYS),
    ],
    ids=["rate-limit", "application-error"],
)
@CONTROLS
async def test_failed_read_back_shows_nothing_private(start, caplog, unique_id, answers):
    """An accepted command whose check fails is not resent either."""

    caplog.set_level(logging.DEBUG)
    cloud = Cloud()
    setup = await start(cloud)
    caplog.clear()
    cloud.read_answers = list(answers)

    with pytest.raises(HomeAssistantError, match="not confirmed yet") as error:
        await change(setup.entities[unique_id])

    assert len(cloud.writes()) == 1
    assert cloud.paths()[1:] == ["homesdata"] * len(answers)
    assert_nothing_private(error.value, caplog)


async def test_failed_read_back_keeps_the_last_value(start, sleeps):
    """An unusable answer is read again; a rate limit ends the reads."""

    cloud = Cloud()
    setup = await start(cloud)
    entity = setup.entities["home-a_anticipation"]

    cloud.read_answers = [(200, {"status": "error"}), (200, {})]
    await entity.async_turn_on()
    assert entity.is_on is True
    assert cloud.paths() == ["sethomedata"] + ["homesdata"] * 3

    cloud.requests.clear()
    cloud.read_answers = [(429, {})]
    with pytest.raises(HomeAssistantError, match="not confirmed yet"):
        await entity.async_turn_off()
    assert entity.is_on is True and entity.available
    assert cloud.paths() == ["sethomedata", "homesdata"]


async def test_concurrent_changes_are_checked_one_at_a_time(start):
    """The second value is sent after the first one was confirmed."""

    cloud = Cloud()
    cloud.stale_reads = 1
    setup = await start(cloud)
    entity = setup.entities["room-a_temperature_offset"]

    await asyncio.gather(
        entity.async_set_native_value(0.5), entity.async_set_native_value(1)
    )
    assert [data["offset"] for _, data in cloud.writes()] == [0.5, 1]
    assert cloud.paths() == [
        "setroommeasureoffset", "homesdata", "homesdata",
        "setroommeasureoffset", "homesdata",
    ]
    assert entity.native_value == 1


async def test_running_refresh_does_not_bring_back_the_old_value(start, monkeypatch):
    """A refresh that read homesdata before the change ends after its confirmation."""

    cloud = Cloud()
    setup = await start(cloud)
    entity = setup.entities["home-a_anticipation"]
    read_homes = asyncio.Event()
    changed = asyncio.Event()
    get_thermostats = setup.client.async_get_thermostats_data

    async def slow_thermostats():
        read_homes.set()
        await changed.wait()
        return await get_thermostats()

    monkeypatch.setattr(setup.client, "async_get_thermostats_data", slow_thermostats)
    refresh = asyncio.create_task(setup.coordinator.async_refresh())
    await read_homes.wait()
    await entity.async_turn_on()
    changed.set()
    await refresh
    assert entity.is_on is True

    cloud.homes[0]["anticipation"] = False  # Changed in the app afterwards.
    await setup.coordinator.async_refresh()
    assert entity.is_on is False


async def test_offset_is_not_converted_like_an_absolute_temperature(
    hass, start, monkeypatch
):
    """0.5 °C stays 0.5 °C on a system in °F, and is not sent as 32.9."""

    hass.config.units = US_CUSTOMARY_SYSTEM
    cloud = Cloud()
    cloud.room("room-a")[OFFSET] = 0.5
    setup = await start(cloud)
    entity = setup.entities["room-a_temperature_offset"]
    entity.hass = hass
    # Looked up only once an entity platform has added the entity.
    monkeypatch.setattr(
        type(entity), "_unit_of_measurement_translation_key", None, raising=False
    )

    assert entity.unit_of_measurement == "°C"
    assert entity.value == 0.5
    assert (entity.min_value, entity.max_value, entity.step) == (-5.0, 5.0, 0.1)


async def test_offset_is_typed_in_and_the_duration_control_is_unchanged(hass, start):
    """Only the offset uses an input box, with the range of the official apps."""

    setup = await start(Cloud())
    entry = SimpleNamespace(entry_id="entry", async_on_unload=setup.unload.append)
    added = []
    await number.async_setup_entry(hass, entry, added.append)
    duration = added[0][0]
    offset = setup.entities["room-a_temperature_offset"]

    def limits(entity):
        return entity.native_min_value, entity.native_max_value, entity.native_step

    assert offset.mode == NumberMode.BOX
    assert limits(offset) == (-5.0, 5.0, 0.1)
    assert duration.mode == NumberMode.AUTO
    assert limits(duration) == (5.0, 720.0, 5.0)


@pytest.mark.parametrize("platform", [switch, number])
async def test_existing_controls_keep_their_unique_ids(hass, start, platform):
    """The hot water boost and default duration of each gateway are still added first."""

    setup = await start(Cloud())
    entry = SimpleNamespace(entry_id="entry", async_on_unload=setup.unload.append)
    added = []
    await platform.async_setup_entry(hass, entry, added.append)

    assert [entity.unique_id for entity in added[0]] == ["gateway-a", "gateway-b"]


def test_labels_exist_in_english_and_italian():
    """Both languages name the two settings."""

    folder = Path(entity_module.__file__).parent / "translations"
    for language in ("en", "it"):
        entities = json.loads((folder / f"{language}.json").read_text("utf-8"))["entity"]
        assert entities["switch"]["anticipation"]["name"]
        assert entities["number"]["temperature_offset"]["name"]

"""Offline tests: a stand-in for Home Assistant and a pretend battery on this computer.

Run with: python3 -m unittest discover tests
"""
import asyncio
import importlib
import json
import pathlib
import sys
import types
import unittest


notifications = {}


class HomeAssistantError(Exception):
    pass


class CoordinatorEntity:
    def __init__(self, coordinator):
        self.coordinator = coordinator

    @property
    def available(self):
        return self.coordinator.last_update_success


class SelectEntity:
    @property
    def options(self):
        return self._attr_options


def install_stand_ins():
    class Anything:
        def __getattr__(self, name):
            return name

    modules = {
        "homeassistant": {}, "homeassistant.components": {"persistent_notification": types.SimpleNamespace(
            async_create=lambda hass, message, title, notification_id: notifications.update({notification_id: message}),
            async_dismiss=lambda hass, notification_id: notifications.pop(notification_id, None),
        )}, "homeassistant.helpers": {},
        "homeassistant.components.select": {"SelectEntity": SelectEntity},
        "homeassistant.components.switch": {"SwitchEntity": type("SwitchEntity", (), {})},
        "homeassistant.components.sensor": {
            "SensorEntity": type("SensorEntity", (), {}),
            "SensorDeviceClass": Anything(), "SensorStateClass": Anything(),
        },
        "homeassistant.config_entries": {"ConfigEntry": object},
        "homeassistant.const": {
            "Platform": Anything(), "PERCENTAGE": "%", "UnitOfPower": Anything(), "UnitOfTime": Anything(),
        },
        "homeassistant.core": {"HomeAssistant": object},
        "homeassistant.exceptions": {"HomeAssistantError": HomeAssistantError},
        "homeassistant.helpers.entity": {"DeviceInfo": dict},
        "homeassistant.helpers.entity_platform": {"AddEntitiesCallback": object},
        "homeassistant.helpers.update_coordinator": {
            "CoordinatorEntity": CoordinatorEntity, "DataUpdateCoordinator": object, "UpdateFailed": Exception,
        },
    }
    for name, members in modules.items():
        module = types.ModuleType(name)
        module.__path__ = []
        module.__dict__.update(members)
        sys.modules[name] = module


install_stand_ins()
sys.path.insert(0, str(pathlib.Path(__file__).parents[1] / "custom_components"))
api_module = importlib.import_module("cozylife_battery.api")
platforms = [importlib.import_module(f"cozylife_battery.{name}") for name in ("select", "switch", "sensor")]
api_module.CONFIRM_DELAY = 0.01
api_module.TIMEOUT = 0.3


class Battery:
    """Answers like the battery. `respond` can replace the answer to a request."""

    def __init__(self):
        self.values = {"1": 1, "3": 875, "4": 120, "21": 0, "30": 90, "47": 1200, "48": 300}
        self.requests = []
        self.connections = 0
        self.respond = lambda request, answer: [answer]

    async def start(self):
        self.server = await asyncio.start_server(self._serve, "127.0.0.1", 0)
        api_module.PORT = self.server.sockets[0].getsockname()[1]

    async def _serve(self, reader, writer):
        self.connections += 1
        while line := await reader.readline():
            request = json.loads(line)
            self.requests.append(request)
            answer = {"pv": 0, "cmd": request["cmd"], "sn": request["sn"], "res": 0}
            before = dict(self.values)
            if request["cmd"] == 3:
                self.values.update(request["msg"]["data"])
                answer["msg"] = request["msg"]
            else:
                wanted = [str(a) for a in request["msg"]["attr"]]
                answer["msg"] = {"attr": request["msg"]["attr"], "data": {a: self.values[a] for a in wanted if a in self.values}}
            replies = self.respond(request, answer)
            if replies == "refuse":
                self.values = before
                replies = [{**answer, "res": 1, "msg": {}}]
            for reply in replies:
                if isinstance(reply, (int, float)):
                    await asyncio.sleep(reply)
                else:
                    writer.write(reply if isinstance(reply, bytes) else json.dumps(reply).encode() + b"\r\n")
            await writer.drain()
        writer.close()

    def sets(self):
        return [r["msg"]["data"] for r in self.requests if r["cmd"] == 3]


class Coordinator:
    """Keeps the last good data and marks failures, as Home Assistant's does.

    It has no way to accept data that didn't come from a full update.
    """

    def __init__(self, api):
        self.api = api
        self.hass = None
        self.config_entry = types.SimpleNamespace(entry_id="entry")
        self.data = None
        self.last_update_success = True
        self.refreshes = 0
        self.shown = []

    def async_set_update_error(self, err):
        self.last_update_success = False
        self.shown.append(str(err))

    async def async_refresh(self):
        self.refreshes += 1
        try:
            self.data = await self.api.update()
            self.last_update_success = True
        except Exception:
            self.last_update_success = False


class BatteryTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        notifications.clear()
        self.battery = Battery()
        await self.battery.start()
        self.api = api_module.CozyLifeAPI("127.0.0.1")

    async def asyncTearDown(self):
        await self.api.async_close()
        self.battery.server.close()

    async def entities(self):
        self.coordinator = Coordinator(self.api)
        self.coordinator.data = await self.api.update()
        hass = types.SimpleNamespace(data={"cozylife_battery": {"entry": {"coordinator": self.coordinator, "api": self.api}}})
        entry = types.SimpleNamespace(entry_id="entry", title="Battery")
        found = []
        for platform in platforms:
            await platform.async_setup_entry(hass, entry, found.extend)
        return {entity._attr_name: entity for entity in found}

    async def test_reads_every_entity(self):
        found = await self.entities()
        self.assertEqual(found["AC Charging Power"].options, ["800W", "1200W", "1500W", "1800W"])
        self.assertEqual(found["AC Slow Charging Power"].options, ["100W", "200W", "300W", "400W", "500W", "600W"])
        self.assertEqual(found["AC Charging Power"].current_option, "1200W")
        self.assertEqual(found["AC Slow Charging Power"].current_option, "300W")
        self.assertIs(found["AC Power"].is_on, True)
        self.assertEqual(
            [found[name].native_value for name in ("Battery Level", "Output Watts", "Incoming Watts", "Minutes Remaining")],
            [87.5, 120, 0, 90],
        )
        self.assertEqual([entity._attr_unique_id for entity in found.values()],
                         ["entry_47", "entry_48", "entry_1", "entry_3", "entry_4", "entry_21", "entry_30"])

    async def test_changes_only_the_setting_it_was_asked_to(self):
        found = await self.entities()
        await found["AC Slow Charging Power"].async_select_option("600W")
        await found["AC Charging Power"].async_select_option("800W")
        await found["AC Power"].async_turn_off()
        self.assertEqual(self.battery.sets(), [{"48": 600}, {"47": 800}, {"1": 0}])
        self.assertEqual(found["AC Slow Charging Power"].current_option, "600W")
        self.assertEqual(found["AC Charging Power"].current_option, "800W")
        self.assertIs(found["AC Power"].is_on, False)
        self.assertEqual(self.battery.connections, 1)

    async def test_waits_for_a_battery_that_applies_a_setting_late(self):
        found = await self.entities()
        reads = []

        def late(request, answer):
            if request["cmd"] == 2:
                reads.append(request)
                if len(reads) < 3:
                    answer["msg"]["data"] = {"48": 300}
            return [answer]

        self.battery.respond = late
        await found["AC Slow Charging Power"].async_select_option("500W")
        self.assertEqual(found["AC Slow Charging Power"].current_option, "500W")

    async def test_a_change_the_battery_does_not_confirm_is_an_error(self):
        def ignored(request, answer):
            self.battery.values.update({"1": 1, "47": 1200, "48": 300})
            if request["cmd"] == 2:
                answer["msg"]["data"] = {str(a): self.battery.values[str(a)] for a in request["msg"]["attr"]}
            return [answer]

        cases = {
            "refused": lambda request, answer: "refuse" if request["cmd"] == 3 else [answer],
            "ignored": ignored,
            "no answer": lambda request, answer: [] if request["cmd"] == 3 else [answer],
            "not JSON": lambda request, answer: [b"oops\r\n"] if request["cmd"] == 3 else [answer],
            "not an object": lambda request, answer: [b"[]\r\n"] if request["cmd"] == 3 else [answer],
            "read back without the value": lambda request, answer:
                [{**answer, "msg": {}}] if request["cmd"] == 2 and len(request["msg"]["attr"]) == 1 else [answer],
        }
        for name, respond in cases.items():
            with self.subTest(name):
                self.battery.respond = lambda request, answer: [answer]
                self.battery.values.update({"1": 1, "47": 1200, "48": 300})
                found = await self.entities()
                self.battery.respond = respond
                for act in (
                    lambda: found["AC Slow Charging Power"].async_select_option("600W"),
                    lambda: found["AC Charging Power"].async_select_option("1800W"),
                    found["AC Power"].async_turn_off,
                ):
                    with self.assertRaises(HomeAssistantError):
                        await act()
                    # What is shown afterwards is what the battery says, never the wish.
                    self.battery.respond = lambda request, answer: [answer]
                    await self.coordinator.async_refresh()
                    self.assertEqual(self.coordinator.data, self.battery.values)
                    self.battery.respond = respond

    async def test_an_error_says_what_is_known_and_older_readings_are_withheld(self):
        cases = {
            "refused": (lambda request, answer: "refuse" if request["cmd"] == 3 else [answer],
                        "was not changed: the battery refused the request (1)"),
            "timeout": (lambda request, answer: [] if request["cmd"] == 3 else [answer],
                        "not known whether AC Charging Power changed: the battery did not answer in time"),
            "garbled": (lambda request, answer: [b"oops\r\n"] if request["cmd"] == 3 else [answer],
                        "not known whether AC Charging Power changed: the battery's answer could not be read"),
            "read back refused": (lambda request, answer: "refuse" if request["msg"]["attr"] == [47] and request["cmd"] == 2 else [answer],
                                  "not known whether AC Charging Power changed: the battery took the request, then"),
            "read back differs": (lambda request, answer: [{**answer, "msg": {"data": {"47": 1200}}}]
                                  if request["msg"]["attr"] == [47] and request["cmd"] == 2 else [answer],
                                  "does not report the new value"),
        }
        for name, (respond, message) in cases.items():
            with self.subTest(name):
                self.battery.respond = lambda request, answer: [answer]
                self.battery.values["47"] = 1200
                found = await self.entities()
                charging, during = found["AC Charging Power"], []
                refresh = self.coordinator.async_refresh

                async def watched():
                    during.append(charging.available)
                    await refresh()

                self.coordinator.async_refresh = watched
                self.battery.respond = respond
                with self.assertRaises(HomeAssistantError) as raised:
                    await charging.async_select_option("1800W")
                self.assertIn(message, str(raised.exception))
                # While an unknown result is being checked, no earlier reading is shown.
                self.assertEqual(during, [name == "refused"])
                # Afterwards it shows only what the battery reported in that full update.
                self.assertEqual(charging.current_option, f"{self.battery.values['47']}W")

    async def test_a_refusal_after_an_unanswered_try_does_not_prove_nothing_changed(self):
        found = await self.entities()

        def respond(request, answer):
            if request["cmd"] != 3:
                return [answer]
            return [] if len(self.battery.sets()) == 1 else "refuse"

        self.battery.respond = respond
        with self.assertRaises(HomeAssistantError) as raised:
            await found["AC Charging Power"].async_select_option("800W")
        self.assertIn("not known whether", str(raised.exception))
        # The first try did work, and the fresh reading shows it.
        self.assertEqual(found["AC Charging Power"].current_option, "800W")

    async def test_a_lost_connection_is_named_and_leaves_nothing_looking_fresh(self):
        found = await self.entities()
        await self.api.async_close()
        self.battery.server.close()
        with self.assertRaises(HomeAssistantError) as raised:
            await found["AC Power"].async_turn_off()
        self.assertIn("not known whether AC Power changed: the connection to the battery failed", str(raised.exception))
        self.assertFalse(any(entity.available for entity in found.values()))
        with self.assertRaises(HomeAssistantError) as raised:
            await found["AC Power"].async_turn_off()
        self.assertIn("not up to date", str(raised.exception))

    async def test_an_interrupted_change_is_shown_as_unknown_until_the_next_update(self):
        found = await self.entities()
        slow = found["AC Slow Charging Power"]
        self.battery.respond = lambda request, answer: [0.05, answer]
        task = asyncio.create_task(slow.async_select_option("600W"))
        await asyncio.sleep(0.02)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertFalse(any(entity.available for entity in found.values()))
        self.assertEqual(self.coordinator.shown, ["the change to AC Slow Charging Power was interrupted"])
        self.battery.respond = lambda request, answer: [answer]
        await self.coordinator.async_refresh()
        self.assertEqual((slow.available, slow.current_option), (True, "600W"))

    async def test_says_whether_a_control_is_unsupported_or_only_unavailable_now(self):
        found = await self.entities()
        self.battery.values["47"] = 1000
        await self.coordinator.async_refresh()
        with self.assertRaises(HomeAssistantError) as raised:
            await found["AC Charging Power"].async_select_option("800W")
        self.assertIn("may not support it", str(raised.exception))
        for reply, said in ((lambda a: [{**a, "msg": {}}], "may not have it"), (lambda a: "refuse", "may not have it"),
                            (lambda a: [], "can be temporary"), (lambda a: [b"{\r\n"], "can be temporary")):
            with self.subTest(said):
                api = api_module.CozyLifeAPI("127.0.0.1")
                self.battery.respond = lambda request, answer: reply(answer) if request["msg"]["attr"] == [48] else [answer]
                with self.assertLogs("cozylife_battery.api", "WARNING") as logs:
                    await api.update()
                self.assertIn(said, logs.output[0])
                await api.async_close()

    async def test_slow_charging_is_offered_only_with_a_known_setting(self):
        for value in (None, 0, 50, 650, 1800, 300.5, True, "fast", [300], {}, "missing"):
            with self.subTest(value=value):
                self.api = api_module.CozyLifeAPI("127.0.0.1")
                self.battery.values["48"] = value
                if value == "missing":
                    del self.battery.values["48"]
                found = await self.entities()
                self.assertNotIn("AC Slow Charging Power", found)
                self.assertEqual(found["AC Charging Power"].current_option, "1200W")
                await self.api.async_close()

    async def test_a_battery_that_rejects_the_optional_question_keeps_everything_else(self):
        for name, reply in {"refused": "refuse", "silent": [], "broken": [b"{\r\n"]}.items():
            with self.subTest(name):
                self.api = api_module.CozyLifeAPI("127.0.0.1")
                self.battery.requests.clear()
                self.battery.respond = lambda request, answer: reply if request["msg"]["attr"] == [48] else [answer]
                found = await self.entities()
                self.assertNotIn("AC Slow Charging Power", found)
                await found["AC Charging Power"].async_select_option("800W")
                await self.coordinator.async_refresh()
                self.assertEqual(found["AC Charging Power"].current_option, "800W")
                asked = [r for r in self.battery.requests if r["msg"]["attr"] == [48]]
                self.assertLessEqual(len(asked), 2)
                await self.api.async_close()

    async def test_slow_charging_becomes_unavailable_and_refuses_changes_without_a_current_value(self):
        found = await self.entities()
        slow = found["AC Slow Charging Power"]
        del self.battery.values["48"]
        await self.coordinator.async_refresh()
        self.assertFalse(slow.available)
        with self.assertRaises(HomeAssistantError):
            await slow.async_select_option("600W")
        self.assertEqual(self.battery.sets(), [])
        self.battery.values["48"] = "200"
        await self.coordinator.async_refresh()
        self.assertEqual((slow.available, slow.current_option), (True, "200W"))

    async def test_rejects_options_that_are_not_listed(self):
        found = await self.entities()
        for name in ("AC Slow Charging Power", "AC Charging Power"):
            for option in ("700W", "600", "600w", "", "-100W"):
                with self.assertRaises(HomeAssistantError):
                    await found[name].async_select_option(option)
        self.assertEqual(self.battery.sets(), [])

    async def test_missing_and_malformed_values_are_unknown(self):
        found = await self.entities()
        self.battery.values = {"1": "x", "3": None, "4": "NaN", "21": 5, "47": [1]}
        await self.coordinator.async_refresh()
        self.assertIsNone(found["AC Power"].is_on)
        self.assertIsNone(found["AC Charging Power"].current_option)
        self.assertEqual(
            [found[name].native_value for name in ("Battery Level", "Output Watts", "Incoming Watts", "Minutes Remaining")],
            [None, None, 5, None],
        )

    async def test_controls_need_their_own_valid_reading(self):
        found = await self.entities()
        controls = {
            "AC Power": ("1", 1, [None, 2, -1, 0.5, True, "on", [], "missing"], found["AC Power"].async_turn_off),
            "AC Charging Power": ("47", 1200, [None, 0, 1000, 600, "x", {}, "missing"],
                                  lambda: found["AC Charging Power"].async_select_option("800W")),
            "AC Slow Charging Power": ("48", 300, [None, 0, 50, 800, "x", {}, "missing"],
                                       lambda: found["AC Slow Charging Power"].async_select_option("100W")),
        }
        for name, (attribute, good, bad_values, act) in controls.items():
            others = [found[other] for other in controls if other != name]
            for bad in bad_values:
                with self.subTest(name, reported=bad):
                    self.battery.values[attribute] = bad
                    if bad == "missing":
                        del self.battery.values[attribute]
                    await self.coordinator.async_refresh()
                    self.assertFalse(found[name].available)
                    with self.assertRaises(HomeAssistantError):
                        await act()
                    self.assertEqual(self.battery.sets(), [])
                    self.assertTrue(all(other.available for other in others))
                    self.assertEqual(found["Battery Level"].native_value, 87.5)
            self.battery.values[attribute] = good
            await self.coordinator.async_refresh()
            self.assertTrue(found[name].available)

    async def test_out_of_range_readings_are_unknown(self):
        found = await self.entities()
        self.battery.values.update({"3": 1001, "4": -5, "21": -1, "30": float("1e400")})
        await self.coordinator.async_refresh()
        names = ("Battery Level", "Output Watts", "Incoming Watts", "Minutes Remaining")
        self.assertEqual([found[name].native_value for name in names], [None] * 4)
        self.battery.values.update({"3": 1000, "4": 0, "21": 0, "30": 0})
        await self.coordinator.async_refresh()
        self.assertEqual([found[name].native_value for name in names], [100, 0, 0, 0])

    async def test_garbled_readings_never_interrupt_an_update(self):
        found = await self.entities()
        names = ("Battery Level", "Output Watts", "Incoming Watts", "Minutes Remaining")
        for bad in (10**400, -10**400, "1e999", 1e300, 2**31, "9" * 5000, "", " ", "\u0000", False, [], {"a": 1}):
            with self.subTest(str(bad)[:20]):
                self.battery.values.update({key: bad for key in ("1", "3", "4", "21", "30", "47", "48")})
                await self.coordinator.async_refresh()
                self.assertTrue(self.coordinator.last_update_success)
                self.assertEqual([found[name].native_value for name in names], [None] * 4)
                self.assertIsNone(found["AC Power"].is_on)
                for name in ("AC Charging Power", "AC Slow Charging Power"):
                    self.assertIsNone(found[name].current_option)
                    self.assertFalse(found[name].available)

    async def test_a_confirmed_change_does_not_make_older_readings_look_fresh(self):
        found = await self.entities()
        slow, level = found["AC Slow Charging Power"], found["Battery Level"]
        # Only full updates fail. The change itself is confirmed.
        self.battery.respond = lambda request, answer: "refuse" if len(request["msg"]["attr"]) > 1 else [answer]
        await slow.async_select_option("600W")
        self.assertEqual(self.battery.values["48"], 600)
        self.assertFalse(self.coordinator.last_update_success)
        self.assertFalse(slow.available)
        # The change did work, and that is not left to guess.
        self.assertIn("confirmed the change to AC Slow Charging Power", notifications["cozylife_battery_entry_48"])
        # Nothing can be changed until the readings are fresh again.
        with self.assertRaises(HomeAssistantError):
            await slow.async_select_option("100W")
        self.battery.values["3"] = 500
        self.battery.respond = lambda request, answer: [answer]
        await self.coordinator.async_refresh()
        self.assertEqual((slow.available, slow.current_option, level.native_value), (True, "600W", 50))
        await slow.async_select_option("100W")
        self.assertEqual(notifications, {})

    async def test_an_interrupted_update_after_a_change_withholds_every_older_reading(self):
        cases = {
            "confirmed": lambda request, answer: [answer],
            "refused": lambda request, answer: "refuse" if request["cmd"] == 3 else [answer],
            "unconfirmed": lambda request, answer: [b"oops\r\n"] if request["cmd"] == 3 else [answer],
        }
        for name, change in cases.items():
            with self.subTest(name):
                notifications.clear()
                self.battery.respond = lambda request, answer: [answer]
                self.battery.values["48"] = 300
                found = await self.entities()
                updating = asyncio.Event()

                def respond(request, answer):
                    if len(request["msg"]["attr"]) > 1:
                        updating.set()
                        return []
                    return change(request, answer)

                self.battery.respond = respond
                task = asyncio.create_task(found["AC Slow Charging Power"].async_select_option("600W"))
                await updating.wait()
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
                self.assertFalse(any(entity.available for entity in found.values()))
                self.assertEqual(list(notifications), ["cozylife_battery_entry_48"] if name == "confirmed" else [])
                # The next full update shows only what the battery reports then.
                self.battery.respond = lambda request, answer: [answer]
                await self.coordinator.async_refresh()
                self.assertTrue(all(entity.available for entity in found.values()))
                self.assertEqual(found["AC Slow Charging Power"].current_option, f"{self.battery.values['48']}W")

    async def test_repeated_changes_keep_every_reading_fresh(self):
        found = await self.entities()
        for step, watts in enumerate((100, 200, 300, 400, 500), start=1):
            self.battery.values["3"] = 800 - step
            await found["AC Slow Charging Power"].async_select_option(f"{watts}W")
            self.assertEqual(found["AC Slow Charging Power"].current_option, f"{watts}W")
            self.assertEqual(found["Battery Level"].native_value, (800 - step) / 10)
        self.assertEqual(self.coordinator.refreshes, 5)

    async def test_an_update_without_values_fails_instead_of_repeating_old_ones(self):
        await self.api.update()
        for reply in ({"msg": {}}, {"msg": None}, {"msg": {"data": {}}}, {"res": 1}, {"error": "busy"}):
            with self.subTest(reply):
                self.battery.respond = lambda request, answer: [{**answer, **reply}]
                with self.assertRaises(api_module.CozyLifeError):
                    await self.api.update()

    async def test_overlapping_operations_get_their_own_answers(self):
        found = await self.entities()
        self.battery.respond = lambda request, answer: [0.005, answer]
        await asyncio.gather(
            found["AC Slow Charging Power"].async_select_option("100W"),
            self.api.update(),
            found["AC Charging Power"].async_select_option("1500W"),
            self.api.update(),
            found["AC Power"].async_turn_off(),
        )
        self.assertEqual({k: self.battery.values[k] for k in ("1", "47", "48")}, {"1": 0, "47": 1500, "48": 100})
        self.assertEqual(self.coordinator.data, await self.api.update())
        self.assertEqual(self.battery.connections, 1)

    async def test_skips_status_pushes_and_answers_to_other_requests(self):
        stray = {"cmd": 10, "sn": "1", "res": 0, "msg": {"data": {"48": 600, "47": 1800}}}
        self.battery.respond = lambda request, answer: [stray, {**answer, "sn": "2", "msg": stray["msg"]}, answer]
        state = await self.api.update()
        self.assertEqual((state["47"], state["48"]), (1200, 300))

    async def test_accepts_answers_without_a_serial_number(self):
        def bare(request, answer):
            del answer["sn"]
            return [answer]

        self.battery.respond = bare
        self.assertEqual(await self.api.update(), self.battery.values)

    async def test_a_late_answer_never_reaches_a_later_request(self):
        await self.api.update()
        # Slower than the timeout, and with no serial number to tell answers apart.
        def slow(request, answer):
            del answer["sn"]
            answer["msg"]["data"] = {a: 0 for a in answer["msg"]["data"]}
            return [0.4, answer]

        self.battery.respond = slow
        with self.assertRaises(asyncio.TimeoutError):
            await self.api.update()
        self.battery.respond = lambda request, answer: [answer]
        self.assertEqual(await self.api.update(), self.battery.values)

    async def test_a_canceled_change_does_not_mix_up_the_next_request(self):
        await self.api.update()
        self.battery.respond = lambda request, answer: [0.05, answer]
        task = asyncio.create_task(self.api.set_state("48", 600))
        await asyncio.sleep(0.02)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.battery.respond = lambda request, answer: [answer]
        self.assertEqual(await self.api.update(), self.battery.values)
        await self.api.set_state("48", 200)
        self.assertEqual(self.battery.values["48"], 200)

    async def test_reconnects_once_when_the_connection_was_lost(self):
        await self.api.update()
        self.api._writer.close()
        self.assertEqual(await self.api.update(), self.battery.values)
        self.assertEqual(self.battery.connections, 2)


if __name__ == "__main__":
    unittest.main()

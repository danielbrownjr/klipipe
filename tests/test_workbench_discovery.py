import unittest
from unittest.mock import AsyncMock, call

from klipipe.errors import ClientError, RpcError
from klipipe.workbench._model import KlippyState, MAX_ENTITIES
from klipipe.workbench.discovery import discover, printer_software_version, probe_websocket_id, server_klippy_state
from klipipe.workbench.provider import GenericMoonrakerProvider


class WorkbenchDiscoveryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.provider = GenericMoonrakerProvider("private-fixture")
        self.current = True

    def is_current(self):
        return self.current

    async def test_only_projected_registration_metadata_can_add_admitted_entities(self):
        read = AsyncMock(side_effect=[
            {"objects": ["heaters", "extruder3", "heater_fixture", "temperature_fixture sample",
                         "configfile", "gcode_macro KEEP_OUT", "heater_generic private-fixture",
                         "heater_generic bad\x1b", None]},
            {"status": {
                "heaters": {"available_heaters": ["heater_fixture", "configfile", "heater_unlisted"],
                            "available_sensors": ["temperature_fixture sample"],
                            "available_monitors": ["temperature_unlisted"]},
                "configfile": {"raw": "never retained"},
            }},
        ])
        capabilities = await discover(self.provider, read, is_current=self.is_current)
        self.assertEqual(read.await_args_list, [
            call("printer.objects.list", {}),
            call("printer.objects.query", {
                "objects": {"heaters": ["available_heaters", "available_sensors"]},
            }),
        ])
        self.assertEqual(tuple(self.provider.projection(capabilities)),
                         ("extruder3", "heater_fixture", "temperature_fixture sample"))
        self.assertTrue(capabilities.limited)
        self.assertNotIn("private-fixture", repr(capabilities))

    async def test_without_registration_only_one_bounded_discovery_read(self):
        entities = [f"extruder{i}" for i in range(MAX_ENTITIES + 2)]
        read = AsyncMock(return_value={"objects": ["toolhead", "configfile", *entities]})
        capabilities = await discover(self.provider, read, is_current=self.is_current)
        read.assert_awaited_once_with("printer.objects.list", {})
        self.assertEqual(tuple(entity.object_id for entity in capabilities.entities),
                         tuple(entities[:MAX_ENTITIES]))
        self.assertEqual(capabilities.status_objects, ("toolhead",))
        self.assertTrue(capabilities.limited)

    async def test_unavailable_optional_metadata_keeps_discovered_stock_entities(self):
        read = AsyncMock(side_effect=[
            {"objects": ["heater_bed", "heaters", "heater_fixture"]},
            {"status": {"heaters": {"available_heaters": "heater_fixture", "available_sensors": None}}},
        ])
        capabilities = await discover(self.provider, read, is_current=self.is_current)
        self.assertEqual(tuple(self.provider.projection(capabilities)), ("heater_bed",))

    async def test_malformed_object_list_has_a_fixed_diagnostic(self):
        for result in (None, [], {}, {"objects": {"heaters": "private-fixture"}}):
            with self.subTest(result=result):
                read = AsyncMock(return_value=result)
                with self.assertRaisesRegex(ClientError, "^invalid Moonraker object list$"):
                    await discover(self.provider, read, is_current=self.is_current)
                read.assert_awaited_once_with("printer.objects.list", {})

    async def test_obsolete_generation_cannot_initiate_or_complete_discovery(self):
        async def list_after_boundary(_method, _params):
            self.current = False
            return {"objects": ["heaters", "heater_bed"]}

        obsolete_list = AsyncMock(side_effect=list_after_boundary)
        self.assertIsNone(await discover(self.provider, obsolete_list, is_current=self.is_current))
        obsolete_list.assert_awaited_once_with("printer.objects.list", {})
        already_obsolete = AsyncMock()
        self.assertIsNone(await discover(self.provider, already_obsolete, is_current=self.is_current))
        already_obsolete.assert_not_awaited()

        async def metadata_after_boundary(method, _params):
            if method == "printer.objects.list":
                return {"objects": ["heaters", "heater_bed"]}
            self.current = False
            return {"status": {"heaters": {"available_heaters": ["heater_bed"]}}}

        self.current = True
        obsolete_metadata = AsyncMock(side_effect=metadata_after_boundary)
        self.assertIsNone(await discover(self.provider, obsolete_metadata, is_current=self.is_current))
        self.assertEqual(obsolete_metadata.await_count, 2)

    async def test_metadata_authorization_failure_is_not_a_successful_discovery(self):
        read = AsyncMock(side_effect=[
            {"objects": ["heaters", "heater_bed"]},
            RpcError(-32602, "Unauthorized"),
        ])
        with self.assertRaises(RpcError) as error:
            await discover(self.provider, read, is_current=self.is_current)
        self.assertTrue(error.exception.unauthorized)

    def test_authorization_and_identity_narrowly_validate_their_own_fields(self):
        self.assertEqual(probe_websocket_id({"websocket_id": 10, "other": "private-fixture"}), 10)
        for result in (None, {"websocket_id": False}, {"websocket_id": "10"}):
            with self.subTest(result=result), self.assertRaisesRegex(ClientError, "authorization check"):
                probe_websocket_id(result)
        self.assertEqual(printer_software_version({"software_version": "fixture-version",
                                                  "config_file": "/private/fixture"}), "fixture-version")
        for result in (None, {}, {"software_version": ""}, {"software_version": 12}):
            with self.subTest(result=result):
                self.assertIsNone(printer_software_version(result))

    def test_server_info_lifecycle_has_only_pinned_states(self):
        for state in KlippyState:
            if state is not KlippyState.UNKNOWN:
                with self.subTest(state=state):
                    self.assertIs(server_klippy_state({"klippy_state": state.value}), state)
        for result in (None, {}, {"klippy_state": True}, {"klippy_state": []},
                       {"klippy_state": "unknown"}, {"klippy_state": "private-fixture"}):
            with self.subTest(result=result):
                with self.assertRaisesRegex(ClientError, "^invalid Klippy state in Moonraker server info$"):
                    server_klippy_state(result)

import unittest

from klipipe.workbench._model import Capabilities, EntityKind, EntitySpec, FieldState, Generation, MAX_ENTITIES
from klipipe.workbench.provider import GenericMoonrakerProvider, MAX_OBJECT_ID

from .workbench_u1_fixture import DISCOVERY_METADATA, OBJECTS, STATUS


class GenericProviderTests(unittest.TestCase):
    def setUp(self):
        self.provider = GenericMoonrakerProvider()
        self.generation = Generation(2, 4)

    def update(self, capabilities, status, *, baseline=False, eventtime=None):
        return self.provider.apply(capabilities, self.generation, status, baseline=baseline,
                                   received_monotonic=25.5, eventtime=eventtime)

    def test_discovery_is_stable_distinct_and_bounded(self):
        names = [f"heater_generic fixture_{n:02d}" for n in range(MAX_ENTITIES + 3)]
        capabilities = self.provider.discover([names[0], "not a heater", *names, "toolhead"])
        self.assertEqual(tuple(entity.object_id for entity in capabilities.entities),
                         tuple(names[:MAX_ENTITIES]))
        self.assertEqual(capabilities.status_objects, ("toolhead",))
        self.assertTrue(capabilities.limited)
        self.assertFalse(self.provider.discover(names[:MAX_ENTITIES]).limited)

    def test_projection_is_narrow_and_can_use_generic_thermal_metadata(self):
        objects = ["extruder", "heater_fixture", "temperature_fixture named", "controller_fan test",
                   "print_stats", "configfile", "gcode_macro FIXTURE", "extruder_bad"]
        metadata = {"heaters": {
            "available_heaters": ["heater_fixture", "configfile", "heater_generic unlisted"],
            "available_sensors": ["temperature_fixture named", "gcode_macro FIXTURE"],
        }}
        capabilities = self.provider.discover(objects, metadata)
        self.assertEqual([(item.object_id, item.kind) for item in capabilities.entities], [
            ("extruder", EntityKind.EXTRUDER),
            ("heater_fixture", EntityKind.HEATER),
            ("temperature_fixture named", EntityKind.SENSOR),
            ("controller_fan test", EntityKind.FAN),
        ])
        self.assertEqual(self.provider.projection(capabilities), {
            "extruder": ["temperature", "target", "power"],
            "heater_fixture": ["temperature", "target", "power"],
            "temperature_fixture named": ["temperature"],
            "controller_fan test": ["speed", "rpm"],
            "print_stats": ["state", "filename", "print_duration", "total_duration", "message", "info"],
        })
        self.assertIn("info.total_layer", capabilities.status_fields["print_stats"])
        projection = self.provider.projection(capabilities)
        projection["extruder"].append("can_extrude")
        self.assertNotIn("can_extrude", self.provider.projection(capabilities)["extruder"])

    def test_unsafe_object_ids_are_not_rewritten_into_projection(self):
        provider = GenericMoonrakerProvider("test-key")
        capabilities = provider.discover(["heater_generic \x1b[2J", "fan_generic test-key",
                                          "temperature_sensor " + "q" * MAX_OBJECT_ID,
                                          "extruder4", "extruder2"])
        self.assertTrue(capabilities.limited)
        self.assertEqual(tuple(provider.projection(capabilities)), ("extruder4", "extruder2"))
        self.assertNotIn("test-key", repr(capabilities))
        self.assertEqual([item.label for item in capabilities.entities], ["extruder4", "extruder2"])

    def test_projection_refuses_foreign_objects_and_extra_fields(self):
        for fabricated in (
            Capabilities((EntitySpec("configfile", EntityKind.HEATER, "configfile",
                                     ("temperature", "target", "power")),), (), False),
            Capabilities((EntitySpec("extruder", EntityKind.EXTRUDER, "extruder",
                                     ("temperature", "raw_configuration")),), (), False),
            Capabilities((), ("gcode_macro FIXTURE",), False),
        ):
            with self.subTest(fabricated=fabricated), self.assertRaises(ValueError):
                self.provider.projection(fabricated)

    def test_baseline_distinguishes_unknown_absent_and_malformed(self):
        capabilities = self.provider.discover(("extruder", "heater_bed", "toolhead", "print_stats"))
        output = self.update(capabilities, {"heater_bed": {"temperature": 31.5},
                                            "toolhead": False, "print_stats": {"info": None}},
                             baseline=True)
        extruder = output.entities["extruder"]["temperature"]
        self.assertIs(extruder.state, FieldState.UNKNOWN)
        self.assertIsNone(extruder.received_monotonic)
        self.assertIs(output.entities["heater_bed"]["target"].state, FieldState.ABSENT)
        temperature = output.entities["heater_bed"]["temperature"]
        self.assertIs(temperature.state, FieldState.REPORTED)
        self.assertEqual((temperature.source, temperature.generation, temperature.received_monotonic),
                         ("heater_bed.temperature", self.generation, 25.5))
        self.assertIs(output.status["toolhead"]["position"].state, FieldState.MALFORMED)
        self.assertIs(output.status["print_stats"]["info.total_layer"].state, FieldState.MALFORMED)

    def test_delta_ignores_omitted_objects_fields_and_compound_siblings(self):
        capabilities = self.provider.discover(("extruder", "toolhead", "print_stats"))
        output = self.update(capabilities, {
            "extruder": {"temperature": -5.25, "can_extrude": False},
            "print_stats": {"info": {"current_layer": 12, "vendor_extra": "hidden"}},
            "unprojected": {"temperature": 55},
        }, eventtime=83.63)
        self.assertEqual(list(output.entities["extruder"]), ["temperature"])
        self.assertEqual(output.entities["extruder"]["temperature"].value, -5.25)
        self.assertEqual(list(output.status), ["print_stats"])
        self.assertEqual(list(output.status["print_stats"]), ["info.current_layer"])
        self.assertEqual(output.status["print_stats"]["info.current_layer"].source,
                         "print_stats.info.current_layer")
        self.assertEqual(output.eventtime, 83.63)
        self.assertIsNone(self.update(capabilities, {}).eventtime)
        for invalid in (True, "34", float("nan"), float("inf"), 10**100):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.update(capabilities, {}, eventtime=invalid)
        with self.assertRaises(ValueError):
            self.update(capabilities, [])

    def test_synthetic_u1_shape_remains_generic(self):
        capabilities = self.provider.discover(OBJECTS, DISCOVERY_METADATA)
        output = self.update(capabilities, STATUS, baseline=True)
        self.assertFalse(capabilities.limited)
        self.assertEqual([item.object_id for item in capabilities.entities[:4]],
                         ["extruder", "extruder1", "extruder2", "extruder3"])
        self.assertEqual(output.status["toolhead"]["extruder"].value, "extruder1")
        self.assertEqual(output.status["toolhead"]["position"].value, (-15.0, 42.0, 13.5, -2.0))
        self.assertEqual(output.entities["extruder"]["target"].value, 64.0)
        self.assertEqual(output.entities["extruder"]["temperature"].value, 61.0)
        self.assertEqual(set(output.entities["extruder"]), {"temperature", "target", "power"})
        self.assertIs(output.entities["extruder3"]["temperature"].state, FieldState.MALFORMED)
        self.assertIs(output.entities["fan"]["speed"].state, FieldState.MALFORMED)
        self.assertIs(output.entities["fan"]["rpm"].state, FieldState.ABSENT)
        self.assertEqual(output.status["print_stats"]["info.total_layer"].value, 76)
        self.assertEqual(output.status["virtual_sdcard"]["progress"].value, 0.2)
        self.assertEqual(output.status["display_status"]["progress"].value, 0.3)
        for forbidden in ("gcode_macro FIXTURE", "configfile", "print_task_config",
                          "exception_manager", "machine_state_manager"):
            self.assertNotIn(forbidden, self.provider.projection(capabilities))
            self.assertNotIn(forbidden, output.status)

"""Synthetic discovery and status shaped by Mauker's U1 example.

Uses the example's generic field shapes, four extruders and one warm
non-commanded extruder. All measurements, filenames, vendor payloads and
timestamps below are fabricated. No vendor field defines a WP6 contract.
"""

OBJECTS = (
    "toolhead", "extruder", "extruder1", "extruder2", "extruder3", "heater_bed",
    "temperature_sensor enclosure", "fan", "print_stats", "virtual_sdcard",
    "display_status", "webhooks", "idle_timeout", "print_task_config",
    "exception_manager", "machine_state_manager", "configfile", "gcode_macro FIXTURE",
)

DISCOVERY_METADATA = {
    "heaters": {
        "available_heaters": ["extruder", "extruder1", "extruder2", "extruder3", "heater_bed"],
        "available_sensors": ["temperature_sensor enclosure"],
    },
}

STATUS = {
    "toolhead": {"homed_axes": "xyz", "position": [-15.0, 42.0, 13.5, -2.0],
                 "extruder": "extruder1", "vendor_motion_code": 7301},
    "extruder": {"temperature": 61.0, "target": 64.0, "power": 0.1,
                 "state": "FIXTURE_NON_ACTIVE", "park_pin": True,
                 "real_extruder_stats": ["fixture_extension", -3]},
    "extruder1": {"temperature": 212.5, "target": 214.0, "power": 0.4,
                  "state": "FIXTURE_ACTIVE", "switch_count": 17},
    "extruder2": {"temperature": 28.25, "target": 0.0, "power": 0.0},
    "extruder3": {"temperature": "invalid-fixture-number", "target": 0.0, "power": None},
    "heater_bed": {"temperature": 56.0, "target": 57.0, "power": 0.2},
    "temperature_sensor enclosure": {"temperature": -8.5, "target": 18.0, "alarm": "fixture"},
    "fan": {"speed": True, "rpm": None},
    "print_stats": {"state": "printing", "filename": "synthetic-fixture.gcode", "message": "",
                    "print_duration": 331.5, "total_duration": 358.0,
                    "info": {"current_layer": 21, "total_layer": 76, "vendor_flag": True}},
    "virtual_sdcard": {"progress": 0.2, "is_active": True, "file_path": "fixture-only"},
    "display_status": {"progress": 0.3, "message": None},
    "webhooks": {"state": "ready", "state_message": "fixture"},
    "idle_timeout": {"state": "Printing"},
    "print_task_config": {"extruder_map_table": [3, 1, 0, 2]},
    "exception_manager": {"event": "fixture_only"},
    "machine_state_manager": {"numeric_state": 570},
    "configfile": {"config": {"ignored": True}},
}

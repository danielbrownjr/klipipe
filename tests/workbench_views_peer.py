"""Stock-shaped, read-only synthetic data for production PHASEGLASS PTYs."""

import asyncio
import json

from websockets.exceptions import ConnectionClosedError

from .mock_moonraker import notify, respond
from .workbench_shell_pty import ShellPeer
from klipipe.workbench.provider import GenericMoonrakerProvider


SECRET = "SYNTHETIC_CLIP_BOUNDARY_SECRET"
CONTROLS = "\x1b[6n\x1b]71;SYNTHETIC\x07\x1bPSYNTHETIC\x1b\\\x00\x9b\u202e"
_CATALOG = {"G28": {}, "G90": {}, "QUERY_ENDSTOPS": {}, "STATUS": {}}
_STATUS = ("webhooks", "print_stats", "virtual_sdcard", "display_status", "toolhead", "idle_timeout")
_THERMAL = ("extruder", "heater_bed", "heater_generic chamber", "extruder1", "extruder2", "extruder3",
            "temperature_sensor enclosure")


class ViewsPeer(ShellPeer):
    def __init__(self, count=3, *, extra=False, hostile=False):
        super().__init__()
        self.names = (_THERMAL + tuple(f"heater_generic zone_{number:02d}" for number in range(32)))[:count]
        self.objects = [*self.names, *_STATUS]
        if extra:
            self.objects += ["fan_generic circulation", "u1_toolchanger", "gcode_macro HIDDEN", "configfile"]
        self.catalog = dict(_CATALOG)
        self.history = []
        self.time = 1.0
        self.closure = None
        self.auth_seen = False
        self.hostile = hostile

    def upgrade(self, connection, request):
        super().upgrade(connection, request)
        self.auth_seen = request.headers.get("X-Api-Key") == SECRET

    def baseline(self):
        result = {name: {"temperature": 23 + i * 18.51, "target": 55 + i * 15, "power": .16}
                  for i, name in enumerate(self.names)}
        if "fan_generic circulation" in self.objects:
            result["fan_generic circulation"] = {"speed": .52, "rpm": 1780}
        result.update(
            webhooks={"state": "ready", "state_message": "Synthetic Klippy ready"},
            print_stats={"state": "printing", "filename": "geometric-study.gcode", "print_duration": 1282,
                         "total_duration": 1470, "info": {"current_layer": 35, "total_layer": 96}},
            virtual_sdcard={"progress": .427, "is_active": True},
            display_status={"progress": .381, "message": "Synthetic display progress"},
            toolhead={"homed_axes": "xyz", "position": [122.42, 81.4, 10.25, 31.2], "extruder": "extruder3"},
            idle_timeout={"state": "Printing"},
        )
        if self.hostile:
            result["print_stats"].update(filename="fixture界e\u0301-" + CONTROLS + SECRET)
            result["webhooks"]["state_message"] = "x" * 500 + SECRET + CONTROLS
            for i, value in enumerate((float("nan"), float("inf"), 1e308, -1e308)):
                if i < len(self.names):
                    result[self.names[i]]["temperature"] = value
        return result

    async def __call__(self, socket):
        self.connections += 1
        self.closed.clear()
        self.socket = socket
        try:
            async for frame in socket:
                request = json.loads(frame)
                self.receipts.append(request)
                name, params = request["method"], request["params"]
                if name == "printer.objects.query":
                    value = {"status": {"gcode": {"commands": self.catalog}}}
                elif name == "printer.objects.subscribe":
                    value = {"eventtime": self.time, "status": self.baseline()}
                else:
                    value = {
                        "server.websocket.id": {"websocket_id": self.connections},
                        "server.info": {"klippy_state": "ready"},
                        "printer.info": {"software_version": "synthetic-klippy"},
                        "printer.objects.list": {"objects": self.objects},
                        "server.gcode_store": {"gcode_store": self.history},
                    }[name]
                await respond(socket, request, value)
                if name == "printer.objects.subscribe":
                    self.subscribed.set()
        except ConnectionClosedError:
            if socket.close_code != 1006:
                raise
        finally:
            self.closure = socket.close_code
            self.closed.set()

    async def update(self, values):
        self.time += 1
        await self.status(values, self.time)

    async def traffic(self, text):
        await notify(self.socket, text)

    async def shutdown(self):
        await self.socket.send(json.dumps({"jsonrpc": "2.0", "method": "notify_klippy_shutdown"}))

    def assert_read_only(self, test):
        provider = GenericMoonrakerProvider(SECRET)
        expected = {
            "server.websocket.id": {},
            "server.info": {},
            "printer.info": {},
            "printer.objects.list": {},
            "printer.objects.subscribe": {"objects": provider.projection(provider.discover(self.objects))},
            "printer.objects.query": {"objects": {"gcode": ["commands"]}},
            "server.gcode_store": {"count": 128},
        }
        for request in self.receipts:
            test.assertIn(request["method"], expected)
            test.assertEqual(request["params"], expected[request["method"]])

    async def ready(self):
        await asyncio.wait_for(self.subscribed.wait(), 5)

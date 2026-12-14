"""Exercise fixture-only descriptor ownership without opening a network socket."""

import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from . import workbench_shell_pty as fixture


class PressureOwner:
    returncode = None

    def __init__(self, session, *, fail=False):
        self.session = session
        self.fail = fail

    async def wait(self):
        if self.session.master is not None:
            raise AssertionError("supervisor wait preceded master closure")
        if self.fail:
            raise TimeoutError("synthetic supervisor reap timeout")
        self.returncode = 143
        return self.returncode


class WorkbenchPtyTeardownTests(unittest.IsolatedAsyncioTestCase):
    async def test_pressure_fallback_closes_master_once_and_keeps_output_separate(self):
        await self.check_pressure_reap(fail=False)

    async def test_reap_timeout_preserves_foreground_and_records_closed_master(self):
        await self.check_pressure_reap(fail=True)

    async def check_pressure_reap(self, *, fail):
        master, writer = os.pipe()
        os.set_blocking(master, False)
        os.write(writer, b"discarded")
        if fail:
            os.close(writer)
        else:
            self.addCleanup(os.close, writer)
        session = fixture.ShellPty(
            None, master, None, None,
            {"pid": 24, "foreground": 24, "initial_modes": "[1]"},
            "test", 80, 24,
        )
        self.addCleanup(session.close_master)
        session.process = PressureOwner(session, fail=fail)
        session.after = session.raw_after = session.baseline
        session.returncode = 143
        session.exited_at = 1
        session.output.extend(b"application")
        with tempfile.TemporaryDirectory() as work, patch.dict(
            os.environ, {"KLIP_WORKBENCH_SHELL_EVIDENCE": str(Path(work) / "new" / "receipts")},
        ), patch.object(fixture.os, "close", wraps=os.close) as close:
            base = Path(work) / "new" / "receipts"
            self.assertFalse(base.exists())
            if fail:
                with self.assertRaisesRegex(TimeoutError, "synthetic supervisor"):
                    await session.reap_darwin_pressure_owner()
            else:
                await session.reap_darwin_pressure_owner()
            self.assertIsNone(session.master)
            self.assertEqual(session.drain(), b"application")
            with self.assertRaisesRegex(RuntimeError, "master is closed"):
                session.send(b"q")
            session.close_master()
            self.assertEqual(sum(call.args == (master,) for call in close.call_args_list), 1)

            foreground = base / "foreground-before-teardown-24.json"
            raw = foreground.read_bytes()
            with self.assertRaises(FileExistsError):
                await session.reap_darwin_pressure_owner()
            self.assertEqual(foreground.read_bytes(), raw)
            preflight = json.loads(raw)
            teardown = json.loads((base / "supervisor-teardown-24.json").read_bytes())
            self.assertEqual(preflight["transcript_bytes"], len(b"application"))
            self.assertTrue(preflight["settled_exact"])
            self.assertTrue(teardown["supplemental"])
            self.assertEqual(teardown["candidate"], preflight["candidate"])
            self.assertEqual(teardown["discarded_bytes"], len(b"discarded"))
            self.assertEqual(teardown["master_closure"], "closed-for-reap")
            self.assertLessEqual(teardown["drain_started_at"], teardown["drain_finished_at"])
            self.assertGreaterEqual(teardown["drain_elapsed_seconds"], 0)
            if fail:
                self.assertEqual(teardown["error"], "TimeoutError")
                self.assertIsNone(teardown["supervisor_status"])
            else:
                self.assertEqual(teardown["supervisor_status"], 143)
                self.assertGreaterEqual(teardown["drain_elapsed_seconds"], .5)
                self.assertLessEqual(teardown["master_close_finished_at"], teardown["supervisor_reaped_at"])

    async def test_fixture_exception_closes_transport_and_slave_after_master_was_closed(self):
        loop = asyncio.get_running_loop()
        connect = loop.connect_read_pipe
        transports = []

        async def capture_transport(*args):
            result = await connect(*args)
            transports.append(result[0])
            return result

        with patch.object(loop, "connect_read_pipe", side_effect=capture_transport), patch.object(
            fixture.os, "close", wraps=os.close,
        ) as close, self.assertRaisesRegex(RuntimeError, "controlled fixture exception"):
            async with fixture.terminal("unused", command=(sys.executable, "-c", "raise SystemExit(0)")) as session:
                self.assertEqual(await session.finish(), 0)
                master, slave = session.master, session.slave
                session.close_master()
                raise RuntimeError("controlled fixture exception")
        self.assertEqual(sum(call.args == (master,) for call in close.call_args_list), 1)
        self.assertEqual(sum(call.args == (slave,) for call in close.call_args_list), 1)
        self.assertEqual(len(transports), 1)
        self.assertTrue(transports[0].is_closing())

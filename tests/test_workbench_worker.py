"""Verify the Stage 3 thread boundary against disposable observer fixtures."""

import asyncio
import os
from threading import Event, get_ident
import unittest
from unittest.mock import Mock, patch

from klipipe.workbench._model import ConnectionState
from klipipe.workbench._worker import ObserverWorker
from klipipe.workbench.state import StateStore
from klipipe.workbench.transport import ObserverTransport, TransportOutcome

from .mock_moonraker import moonraker
from .test_workbench_transport import Peer, _SUBSCRIBE, until


class ObserverWorkerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        env = patch.dict(os.environ, {"MOONRAKER_API_KEY": "", "MOONRAKER_ACCESS_TOKEN": ""})
        env.start()
        self.addCleanup(env.stop)

    async def test_start_is_explicit_and_stop_unwinds_a_pending_rpc(self):
        peer = Peer(hold=(_SUBSCRIBE,))
        store = StateStore()
        async with moonraker(peer) as url:
            worker = ObserverWorker(ObserverTransport(url, store))
            self.assertEqual(peer.sockets, [])
            self.assertFalse(worker.done)
            worker.start()
            try:
                await until(lambda: peer.waiting)
                self.assertFalse(worker.join(0))
                self.assertIs(store.snapshot().connection, ConnectionState.CONNECTED)
                with self.assertRaisesRegex(RuntimeError, "already started"):
                    worker.start()
            finally:
                worker.stop()
                worker.stop()
                self.assertTrue(await asyncio.to_thread(worker.join, 2.0))
            await until(lambda: peer.closed)
            self.assertEqual(peer.closed, [1])
            self.assertEqual(peer.peak_pending, 1)
            self.assertEqual(peer.methods().count(_SUBSCRIBE), 1)
            self.assertNotIn("printer.gcode.script", peer.methods())
        self.assertTrue(worker.done)
        self.assertIsNone(worker.failure)
        self.assertIs(worker.outcome, TransportOutcome.STOPPED)
        self.assertIs(store.snapshot().connection, ConnectionState.DISCONNECTED)

    async def test_stop_interrupts_backoff_on_its_worker_loop(self):
        peer = Peer()
        store = StateStore()
        sleeping = Event()
        sleep_finished = Event()
        thread_ids = []

        async def hold_backoff(_delay):
            thread_ids.append(get_ident())
            sleeping.set()
            try:
                await asyncio.Future()
            finally:
                sleep_finished.set()

        async with moonraker(peer) as url:
            observer = ObserverTransport(url, store, sleep=hold_backoff, jitter=lambda: 0)
            worker = ObserverWorker(observer)
            worker.start()
            try:
                await until(lambda: store.snapshot().baseline_received)
                await peer.sockets[0].close()
                await until(sleeping.is_set)
                self.assertNotEqual(thread_ids, [get_ident()])
                self.assertIsNotNone(store.snapshot().retry_at_monotonic)
            finally:
                worker.stop()
                self.assertTrue(await asyncio.to_thread(worker.join, 2.0))
            self.assertTrue(sleep_finished.is_set())
            self.assertIsNone(store.snapshot().retry_at_monotonic)
            self.assertEqual(len(peer.sockets), 1)
            self.assertIs(worker.outcome, TransportOutcome.STOPPED)

    async def test_stop_before_start_never_opens_a_socket(self):
        peer = Peer()
        async with moonraker(peer) as url:
            worker = ObserverWorker(ObserverTransport(url, StateStore()))
            worker.stop()
            worker.start()
            self.assertTrue(await asyncio.to_thread(worker.join, 2.0))
        self.assertTrue(worker.done)
        self.assertIs(worker.outcome, TransportOutcome.STOPPED)
        self.assertEqual(peer.sockets, [])

    def test_thread_start_failure_is_bounded_and_never_calls_the_observer(self):
        observer = Mock(spec=ObserverTransport)
        worker = ObserverWorker(observer)
        with patch("klipipe.workbench._worker.Thread.start", side_effect=RuntimeError("private detail")):
            worker.start()
        self.assertTrue(worker.done)
        self.assertTrue(worker.join(0))
        self.assertEqual(worker.failure, "could not start the workbench observer worker")
        self.assertIsNone(worker.outcome)
        observer.run.assert_not_called()

    async def test_event_loop_failure_releases_pending_work_and_hides_exception_details(self):
        observer = Mock(spec=ObserverTransport)
        loops = []
        cancelled = Event()

        async def pending():
            try:
                await asyncio.Future()
            finally:
                cancelled.set()

        async def run():
            loops.append(asyncio.get_running_loop())
            asyncio.create_task(pending())
            await asyncio.sleep(0)
            raise RuntimeError("private detail\x1b[2J")

        observer.run.side_effect = run
        worker = ObserverWorker(observer)
        worker.start()
        self.assertTrue(await asyncio.to_thread(worker.join, 2.0))
        self.assertEqual(worker.failure, "workbench observer worker failed")
        self.assertIsNone(worker.outcome)
        self.assertTrue(worker.done)
        self.assertTrue(cancelled.is_set())
        self.assertTrue(loops[0].is_closed())

"""Exercise in-session Deck settings and layout through the real terminal."""

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import monotonic
import unittest

from .mock_moonraker import moonraker
from .test_workbench_shell_pressure import event, receipts, until
from .test_workbench_views_pty import keep_trace, launch
from .workbench_shell_pty import EXIT_SCREEN, WAIT, terminal
from .workbench_views_peer import ViewsPeer


class DeckPeer(ViewsPeer):
    def __init__(self, count):
        super().__init__(count=0)
        self.names = tuple("extruder" if not i else f"extruder{i}" for i in range(count))
        self.objects[:0] = reversed(self.names)


def _text(frame, expected):
    return any(expected in row["text"] for row in frame)


def _titles(frame, names):
    padded = {f" {name} ": name for name in names}
    return tuple((row["row"], row["column"], padded[row["text"]]) for row in frame
                 if row["text"] in padded)


def _complete_frames(trace, after):
    # Check watched curses writes from completed refreshes. ncurses may omit
    # unchanged cells from the wire, so byte searches alone miss pane titles.
    writes = []
    for row in receipts(trace):
        if row["event"] == "addstr":
            writes.append(row)
        elif row["event"] == "refresh-end":
            if writes and writes[0]["monotonic"] >= after:
                yield writes
            writes = []


@unittest.skipUnless(sys.platform == "linux", "requires the Linux controlling PTY fixture")
class DeckSettingsPtyTests(unittest.IsolatedAsyncioTestCase):
    @asynccontextmanager
    async def production(self, peer, name, *, width=77, height=30, ascii_mode=False, connections=1):
        with TemporaryDirectory() as temp:
            trace = Path(temp) / "deck.jsonl"
            try:
                async with moonraker(peer, process_request=peer.upgrade) as url, terminal(
                    url, width=width, height=height,
                    command=launch(url, trace, 10, "deck-ascii" if ascii_mode else "deck"),
                    evidence_name=name, peer=peer,
                ) as session:
                    await session.wait_output(b"PHASEGLASS")
                    await peer.ready()
                    session.active = session.sample("active")
                    self.assertNotEqual(session.active, session.baseline)
                    yield session, trace
                    session.mark("q: exit Deck")
                    session.send(b"q")
                    self.assertEqual(await session.finish(), 0)
                    self.assertEqual(session.raw_after, session.baseline)
                    self.assertFalse(session.fallback)
                    self.assertIn(EXIT_SCREEN, session.output)
                    await asyncio.wait_for(peer.closed.wait(), WAIT)
                    self.assertEqual(peer.connections, connections)
                    peer.assert_read_only(self)
                    self.assertEqual([rpc["method"] for rpc in peer.receipts
                                      if rpc["method"] != "server.gcode_store"], [
                        "server.websocket.id", "server.info", "printer.objects.list",
                        "printer.info", "printer.objects.subscribe",
                    ] * connections)
            finally:
                keep_trace(trace, name)

    async def frame(self, session, trace, predicate, *, after=0, label):
        latest = []

        def observed():
            nonlocal latest
            session.drain()
            for writes in _complete_frames(trace, after):
                latest = writes
                if predicate(writes):
                    return writes
            return None

        try:
            return await until(observed, timeout=WAIT)
        except TimeoutError:
            labels = [row["text"].strip() for row in latest if row["text"].strip()
                      and not any(glyph in row["text"] for glyph in "─│╭╮╰╯")]
            self.fail(f"{label} absent from completed PTY frame: {labels[:40]!r}")

    async def press(self, session, trace, keys, *markers):
        after = monotonic()
        session.mark(keys.decode("ascii"))
        session.send(keys)
        return await self.frame(session, trace, lambda writes: all(_text(writes, m) for m in markers),
                                after=after, label=str(markers))

    async def resize(self, session, trace, width, height, marker):
        after = monotonic()
        session.resize(width, height)
        return await self.frame(session, trace, lambda writes: _text(writes, marker),
                                after=after, label=f"{width}x{height} {marker}")

    async def test_instrument_editor_cancel_all_hidden_restore_and_reset_at_minimum(self):
        peer = DeckPeer(1)
        async with self.production(peer, "u1c-minimum", width=31, height=15, ascii_mode=True) as (session, trace):
            await self.frame(session, trace, lambda writes: _text(writes, "1/1 entities")
                             or _text(writes, "i Instruments"), label="instrument shortcut")
            await self.press(session, trace, b"l2\r", "Layout 2x2 > 1x1")
            await self.press(session, trace, b"i", "INSTRUMENTS", "1/1 Present Shown",
                             "Enter Apply  Esc Cancel")
            await self.press(session, trace, b"px", "1/1 Present Hidden Pinned")
            await self.press(session, trace, b"?", "INSTRUMENT KEYS", "r Reset all Deck settings")
            await self.press(session, trace, b"\x1b", "1/1 Present Hidden Pinned")
            await self.press(session, trace, b"\x1b", "Layout 2x2 > 1x1", " extruder ")

            await self.press(session, trace, b"ipx\r", "All instruments hidden", "i Restore or reset")
            await self.press(session, trace, b"i", "1/1 Present Hidden Pinned", "p Unpin  x Show")
            await self.resize(session, trace, 77, 30, "1/1 Present Hidden Pinned")
            await self.resize(session, trace, 31, 15, "1/1 Present Hidden Pinned")
            await self.press(session, trace, b"x\r", "Layout 2x2 > 1x1", " extruder ")
            await self.press(session, trace, b"ip", "1/1 Present Shown", "p Pin  x Hide")
            await self.press(session, trace, b"r\r", "Auto 3x2 > 1x1", " extruder ")
            await self.press(session, trace, b"i", "1/1 Present Shown", "p Pin  x Hide")

    async def test_fan_order_visibility_and_scope_across_compact_and_wide(self):
        peer = DeckPeer(7)
        fan = "fan_generic circulation"
        peer.objects.append(fan)
        async with self.production(peer, "u1c-fan", width=68, height=20) as (session, trace):
            await self.frame(session, trace, lambda writes: _text(writes, "1–3/8 entities"),
                             label="wide Deck with fan")
            await self.press(session, trace, b"i[", "8/8 Present Shown", fan)
            await self.press(session, trace, b"p", "Pin available thermal only")
            await self.press(session, trace, b"-------", "1/8 Present Shown", fan)
            await self.press(session, trace, b"\r", " fan_generic", "1–3/8 entities")
            await self.resize(session, trace, 40, 20, "Auto 3x2 > 1x1")
            await self.press(session, trace, b"if", "INSTRUMENTS")
            await self.press(session, trace, b"[x\r", "Auto 3x2 > 1x1")
            await self.resize(session, trace, 77, 30, "1–6/7 entities")
            await self.press(session, trace, b"f", "SCOPE 1/7")
            await self.press(session, trace, b"d", "1–6/7 entities")
            await self.press(session, trace, b"i[x", "1/8 Present Shown", fan)
            await self.press(session, trace, b"\r", "1–6/8 entities", " fan_generic")

    async def test_limited_discovery_wraps_full_distinct_ids_at_minimum(self):
        peer = ViewsPeer(count=0)
        names = tuple("heater_generic " + "a" * 40 + letter + "z" * 40 for letter in "AB")
        peer.names = (*names, *(f"temperature_sensor sensor_{index:02d}" for index in range(31)))
        peer.objects[:0] = peer.names
        async with self.production(peer, "u1c-limited", width=31, height=15) as (session, trace):
            await self.frame(session, trace, lambda writes: _text(writes, "LIMITED"), label="capped discovery")
            for keys, index in ((b"i", 0), (b"]", 1)):
                name = names[index]
                frame = await self.press(session, trace, keys, "INSTRUMENTS / LIMITED",
                                         f"{index + 1}/32 Present Shown", name[54:81])
                chunks = [row["text"] for row in frame if row["column"] == 2 and 5 <= row["row"] <= 8]
                self.assertEqual("".join(chunks), name)
            await self.press(session, trace, b"x\r", "LIMITED", "Auto 3x2 > 1x1")
            await self.press(session, trace, b"i]", "2/32 Present Hidden", names[1][54:81])

    async def test_applied_preferences_survive_reconnect_with_reordered_discovery(self):
        peer = DeckPeer(8)
        async with self.production(peer, "u1c-reconnect", connections=2) as (session, trace):
            await self.frame(session, trace, lambda writes: len(_titles(writes, peer.names)) == 6,
                             label="initial panes")
            await self.press(session, trace, b"i]p]]x\r", "1–6/7 entities")
            peer.objects.reverse()
            peer.subscribed.clear()
            session.mark("close synthetic socket and reverse discovery order")
            await peer.socket.close()
            await peer.ready()
            await self.press(session, trace, b"i", "2/8 Present Shown", "extruder")
            await self.press(session, trace, b"[", "1/8 Present Shown Pinned", "extruder1")
            await self.press(session, trace, b"]]", "3/8 Present Hidden", "extruder2")
            await self.press(session, trace, b"\x1b", "1–6/7 entities")

    async def test_layout_settings_apply_cancel_and_restore_auto(self):
        peer = DeckPeer(8)
        async with self.production(peer, "u1b-settings") as (session, trace):
            await self.frame(session, trace, lambda writes: len(_titles(writes, peer.names)) == 6,
                             label="six default panes")
            await self.press(session, trace, b"?", "INSTRUMENT KEYS", "l Deck layout")
            await self.press(session, trace, b"?", "Auto 3x2")
            await self.press(session, trace, b"l", "DECK LAYOUT", "Preferred Auto (3x2)",
                             "Effective 3x2", "Enter Apply  Esc Cancel")
            await self.press(session, trace, b"2r", "Preferred 2x1", "Effective 2x1")
            applied = await self.press(session, trace, b"\r", "Layout 2x1")
            self.assertEqual([name for _, _, name in _titles(applied, peer.names)], list(peer.names[:2]))

            await self.press(session, trace, b"l", "Preferred 2x1")
            await self.press(session, trace, b"3r", "Preferred 3x2")
            await self.press(session, trace, b"?", "INSTRUMENT KEYS")
            await self.press(session, trace, b"?", "Preferred 3x2")
            cancelled = await self.press(session, trace, b"\x1b", "Layout 2x1")
            self.assertEqual(_titles(cancelled, peer.names), _titles(applied, peer.names))

            await self.press(session, trace, b"l", "Preferred 2x1")
            await self.press(session, trace, b"r", "Preferred 2x2")
            stacked = await self.press(session, trace, b"\r", "Layout 2x2")
            self.assertEqual(len(_titles(stacked, peer.names)), 4)
            short = await self.resize(session, trace, 76, 30, "Layout 2x2 > 2x1 (fit)")
            self.assertEqual(_titles(short, peer.names), ((3, 2, "extruder"), (3, 41, "extruder1")))
            await self.resize(session, trace, 31, 15, "Layout 2x2 > 1x1 (compact)")
            restored = await self.resize(session, trace, 77, 30, "Layout 2x2")
            self.assertEqual(_titles(restored, peer.names), _titles(stacked, peer.names))

            await self.press(session, trace, b"l", "Preferred 2x2")
            await self.press(session, trace, b"a", "Preferred Auto (3x2)")
            reset = await self.press(session, trace, b"\r", "Auto 3x2")
            self.assertEqual([name for _, _, name in _titles(reset, peer.names)], list(peer.names[:6]))
            await self.press(session, trace, b"l", "DECK LAYOUT")

    async def test_page_focus_survives_cover_compact_and_wide_resizes(self):
        peer = DeckPeer(9)
        async with self.production(peer, "u1b-resize") as (session, trace):
            first = await self.frame(session, trace, lambda writes: len(_titles(writes, peer.names)) == 6,
                                     label="six panes at the first 3x2 viewport")
            self.assertEqual(_titles(first, peer.names), (
                (3, 2, "extruder"), (3, 28, "extruder1"), (3, 54, "extruder2"),
                (12, 2, "extruder3"), (12, 28, "extruder4"), (12, 54, "extruder5"),
            ))
            for title in ("JOB / RUN", "LINK / KLIPPY", "OBSERVER / ACTIVITY"):
                self.assertTrue(any(row["row"] == 20 and row["text"].strip() == title for row in first))

            async def focus(name):
                frame = await self.press(session, trace, b"f", "SCOPE")
                self.assertEqual([title for _, _, title in _titles(frame, peer.names)], [name])
                return await self.press(session, trace, b"d", "Auto 3x2")

            await self.press(session, trace, b"]" * 7, "extruder8")
            page = await focus("extruder7")
            self.assertEqual([name for _, _, name in _titles(page, peer.names)], list(peer.names[6:]))
            for width, height in ((76, 30), (77, 29), (68, 20)):
                with self.subTest(width=width, height=height):
                    single = await self.resize(session, trace, width, height, "Auto 3x2 > 3x1 (fit)")
                    self.assertEqual({row for row, _, _ in _titles(single, peer.names)}, {3})
                    self.assertEqual([name for _, _, name in _titles(single, peer.names)],
                                     list(peer.names[6:]))
                    await focus("extruder7")

            start = len(session.drain())
            session.resize(30, 14)
            await session.wait_output(b"Resize to 31 x 15", start=start)
            compact = await self.resize(session, trace, 31, 15, "Auto 3x2 > 1x1 (compact)")
            self.assertEqual(_titles(compact, peer.names), ((3, 2, "extruder7"),))
            self.assertTrue(_text(compact, "> extruder7"))
            await self.press(session, trace, b"l", "Effective 1x1 (compact)", "Enter Apply  Esc Cancel")
            await self.press(session, trace, b"\x1b", "Auto 3x2 > 1x1 (compact)")
            await focus("extruder7")
            restored = await self.resize(session, trace, 77, 30, "Auto 3x2")
            self.assertTrue(_text(restored, "OBSERVER / ACTIVITY"))
            await focus("extruder7")
            large = await self.resize(session, trace, 520, 132, "Auto 3x2")
            self.assertEqual(max(row["row"] for row in large), 127)
            self.assertEqual(max(row["column"] + len(row["text"]) for row in large), 512)
            self.assertEqual([name for _, _, name in _titles(large, peer.names)], list(peer.names[6:]))
            returned = await self.resize(session, trace, 77, 30, "Auto 3x2")
            self.assertEqual(_titles(returned, peer.names), _titles(restored, peer.names))
            await focus("extruder7")

            await self.press(session, trace, b"]]", "extruder5")
            await focus("extruder")
            scoped = await self.press(session, trace, b"3f", "SCOPE")
            self.assertEqual(_titles(scoped, peer.names), ((3, 2, "extruder2"),))
            await self.press(session, trace, b"j", "JOB / RUN", "LINK / KLIPPY")

    async def test_themes_and_glyph_modes_preserve_pane_geometry(self):
        expected = None
        for ascii_mode in (False, True):
            with self.subTest(ascii_mode=ascii_mode):
                peer = DeckPeer(6)
                async with self.production(peer, f"u1b-glyphs-{ascii_mode}",
                                           ascii_mode=ascii_mode) as (session, trace):
                    frame = await self.frame(session, trace,
                                             lambda writes: len(_titles(writes, peer.names)) == 6,
                                             label="themed six-pane Deck")
                    for theme in ("NEON", "INSTRUMENT", "MONO"):
                        if theme != "NEON":
                            frame = await self.press(session, trace, b"t", theme)
                        titles = _titles(frame, peer.names)
                        if expected is None:
                            expected = titles
                        self.assertEqual(titles, expected)
                        glyph = "+" if ascii_mode else "╭"
                        self.assertTrue(any(row["row"] == 3 and row["column"] == 0
                                            and row["text"].startswith(glyph) for row in frame))
                        self.assertTrue(any(row["row"] == 0 and row["text"] == theme for row in frame))

    async def test_visible_second_row_repaints_and_hold_preserves_snapshot(self):
        peer = DeckPeer(8)
        async with self.production(peer, "u1b-hold") as (session, trace):
            await self.frame(session, trace, lambda writes: len(_titles(writes, peer.names)) == 6,
                             label="second-row instrument at initial size")
            after = monotonic()
            await peer.update({"extruder4": {"temperature": 123.4}})
            await self.frame(session, trace, lambda writes: _text(writes, "123.4"), after=after,
                             label="visible second-row update")
            await self.press(session, trace, b" ", "HOLD", "123.4")
            await peer.update({"extruder4": {"temperature": 147.6}})
            await until(lambda: event(trace, "applied", eventtime=peer.time))
            held = await self.press(session, trace, b"t", "HOLD", "123.4")
            self.assertFalse(_text(held, "147.6"))
            live = await self.press(session, trace, b" ", "147.6")
            self.assertFalse(_text(live, "HOLD"))

    async def test_empty_and_partially_populated_decks(self):
        for count in (0, 1):
            with self.subTest(count=count):
                peer = DeckPeer(count)
                async with self.production(peer, f"u1b-partial-{count}") as (session, trace):
                    if count:
                        frame = await self.frame(session, trace, lambda writes: bool(_titles(writes, peer.names)),
                                                 label="single available scope")
                        self.assertEqual(_titles(frame, peer.names), ((3, 2, "extruder"),))
                        self.assertFalse(_text(frame, "Waiting for telemetry"))
                    else:
                        frame = await self.frame(session, trace,
                                                 lambda writes: _text(writes, "No generic telemetry discovered"),
                                                 label="true empty Deck")
                        self.assertFalse(_titles(frame, ("extruder",)))
                    await self.press(session, trace, b"l", "DECK LAYOUT")

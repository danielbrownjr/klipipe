import random
import unittest

from klipipe.editor import LineEditor

from .mock_moonraker import moonraker
from .test_editor_model import feed
from .test_interactive_editor import EditorPeer, Transcript
from .test_terminal import PROMPT, terminal, terminal_result


ESC = "\x1b"
STRING_PREFIXES = (ESC + "P", ESC + "]", ESC + "X", ESC + "^", ESC + "_", "\x90", "\x9d")
CANCELLED = ("warning", "unfinished terminal sequence discarded")
REPLIES = (
    ESC + "[?1;2c",
    ESC + "[24;80R",
    ESC + "]4;2;rgb:0000/ffff/0000\x07",
    ESC + "]10;rgb:ffff/ffff/ffff" + ESC + "\\",
    ESC + 'P1$r0m' + ESC + "\\",
    "\x900$r\x9c",
)


class EscapeRecoveryTests(unittest.TestCase):
    def test_meta_prefix_recovers_without_changing_or_submitting_the_draft(self):
        for prefix in STRING_PREFIXES:
            with self.subTest(prefix=prefix):
                editor = LineEditor()
                self.assertEqual(feed(editor, "M117 café" + ESC + "[D"), [])
                before = editor.text, editor.cursor
                self.assertEqual(feed(editor, prefix + "discarded\r\n"), [CANCELLED])
                self.assertEqual((editor.text, editor.cursor), before)
                self.assertEqual(feed(editor, REPLIES[1] + "\r\n"), [])
                self.assertEqual(feed(editor, "Z\r"), [("submit", "M117 cafZé")])

    def test_ctrl_d_exits_empty_draft_from_incomplete_escape(self):
        for prefix in (*STRING_PREFIXES, ESC, ESC + "[1;", ESC + "("):
            with self.subTest(prefix=prefix):
                self.assertEqual(feed(LineEditor(), prefix + "\x04"), [("eof", None)])

    def test_ctrl_d_does_not_delete_a_draft_until_recovery(self):
        editor = LineEditor()
        self.assertEqual(feed(editor, "éX\x01" + ESC + "]unfinished\x04"), [CANCELLED])
        self.assertEqual((editor.text, editor.cursor), ("éX", 0))
        self.assertEqual(feed(editor, "\x04\r"), [("submit", "X")])

    def test_control_boundaries_recover_from_partial_csi_and_escape(self):
        for prefix in (ESC, ESC + "[", ESC + "[1;", ESC + "(", "\x9b1;"):
            for boundary in ("\r", "\n", "\t", "\x15"):
                with self.subTest(prefix=prefix, boundary=boundary):
                    editor = LineEditor()
                    self.assertEqual(feed(editor, prefix + boundary), [CANCELLED])
                    self.assertEqual(feed(editor, "GET_POSITION\n"), [("submit", "GET_POSITION")])

    def test_oversize_control_keeps_its_tail_out_of_the_draft(self):
        warning = ("warning", "terminal sequence exceeds the input limit; finish or cancel it")
        editor = LineEditor()
        self.assertEqual(feed(editor, "ready" + ESC + "]" + "x" * 10_000), [warning])
        self.assertEqual(feed(editor, "tail\x07"), [])
        self.assertEqual((editor.text, editor.cursor), ("ready", 5))
        self.assertEqual(feed(editor, "\r"), [("submit", "ready")])

        editor = LineEditor()
        self.assertEqual(feed(editor, ESC + "[" + "1" * 10_000), [warning])
        self.assertEqual(feed(editor, "\r\n"), [CANCELLED])
        self.assertEqual(feed(editor, "QUERY_ENDSTOPS\r"), [("submit", "QUERY_ENDSTOPS")])

    def test_randomized_editing_with_replies_and_recovery_matches_reference(self):
        # The reference models completed ordinary edits, ignores valid replies,
        # and treats each malformed frame as a cancelled input operation.
        for seed in range(24):
            chooser = random.Random(seed + 8049)
            editor = LineEditor()
            text, position, recovery = "", 0, False
            for step in range(250):
                op = chooser.choice(("append", "left", "right", "delete", "clear", "enter",
                                     "reply", "cancel"))
                actions = []
                if op == "append":
                    data = chooser.choice(("x", "é", "界", "🌱", " "))
                    text = text[:position] + data + text[position:]
                    position += 1
                    recovery = False
                elif op in ("left", "right"):
                    if op == "left":
                        data = ESC + "[D"
                        position = max(0, position - 1)
                    else:
                        data = ESC + "OC"
                        position = min(len(text), position + 1)
                    recovery = False
                elif op == "delete":
                    data = "\x7f"
                    if position:
                        text = text[:position - 1] + text[position:]
                        position -= 1
                    recovery = False
                elif op == "clear":
                    data = "\x15"
                    text, position, recovery = "", 0, False
                elif op == "enter":
                    data = "\r"
                    if not recovery:
                        actions = [("submit", text)]
                        text, position = "", 0
                elif op == "reply":
                    data = chooser.choice(REPLIES)
                else:
                    data = chooser.choice(STRING_PREFIXES) + "discarded\r\n"
                    actions, recovery = [CANCELLED], True
                self.assertEqual(feed(editor, data), actions, (seed, step, op))
                self.assertEqual((editor.text, editor.cursor), (text, position), (seed, step, op))


class EscapeRecoveryPTYTests(unittest.IsolatedAsyncioTestCase):
    async def test_tty_recovers_meta_keys_and_keeps_the_only_explicit_submissions(self):
        peer = EditorPeer()
        state = {}
        async with moonraker(peer.handle) as url:
            async with terminal("--url", url, "--interactive", width=80, stdout="tty",
                                env={"NO_COLOR": "1"}, echo=True,
                                inspect_state=state, supervise=True) as (child, master):
                with Transcript(master) as display:
                    await display.wait(PROMPT)
                    for prior, sequence in enumerate((b"\x1bP", b"\x1b]", b"\x1bX")):
                        start = display.mark()
                        display.send(sequence + b"DISCARD THIS\r\n")
                        await display.wait(b"unfinished terminal sequence discarded", PROMPT, after=start)
                        self.assertEqual(len(peer.scripts), prior)

                        start = display.mark()
                        display.send(b"GET_POSITION\r")
                        self.assertEqual(await peer.next_script(), "GET_POSITION")
                        await display.wait(f"// ACK {len(peer.scripts)}".encode(), PROMPT, after=start)

                    display.send(b"\x1b]\x04")
                    _, _, rendered = await display.finish(child)
                    self.assertEqual(child.returncode, 0, rendered[-400:])
                    returncode, restored = await terminal_result(state)
                    self.assertEqual(returncode, 0, rendered[-400:])
                    self.assertEqual(restored, state["initial_modes"], state["raw_modes_after_exit"])
        self.assertEqual(peer.scripts, ["GET_POSITION"] * 3)

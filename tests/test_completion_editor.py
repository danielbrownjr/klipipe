import random
import re
import unittest

from klipipe.editor import COMMAND_NAME, MAX_LINE_BYTES, CompletionTarget, LineEditor

from .test_editor_model import DOWN, LEFT, PASTE_END, PASTE_START, RIGHT, UP, feed


TAB = "\t"
REFRESH = "\x12"
ACCEPT = "\x06"
COMPLETION_ACTIONS = dict(zip((TAB, REFRESH, ACCEPT),
                              ("complete", "refresh_completion", "accept_completion")))


class CompletionEditorTests(unittest.TestCase):
    def test_literal_first_token_boundary_preserves_arguments_and_comments(self):
        editor = LineEditor()
        self.assertEqual(feed(editor, "  get_p ARG=東京 ;keep" + LEFT * len(" ARG=東京 ;keep")), [])
        target = editor.completion_target()
        self.assertIsInstance(target, CompletionTarget)
        self.assertEqual((target.start, target.end, target.prefix), (2, 7, "get_p"))
        self.assertEqual(feed(editor, TAB + REFRESH + ACCEPT), [
            ("complete", None), ("refresh_completion", None), ("accept_completion", None),
        ])
        self.assertEqual((editor.text, editor.cursor), ("  get_p ARG=東京 ;keep", 7))
        self.assertTrue(editor.apply_completion(target, "osition"))
        self.assertEqual((editor.text, editor.cursor), ("  get_position ARG=東京 ;keep", 14))
        self.assertFalse(editor.apply_completion(target, "osition"))
        self.assertEqual(feed(editor, "\r"), [("submit", "  get_position ARG=東京 ;keep")])

    def test_eligibility_rejects_nonliteral_and_noncommand_contexts(self):
        for draft, cursor in (
            ("", 0), (" ", 1), (" GET", 0), ("GET_POSITION", 4), ("GET ARGUMENT", 12),
            (";GET", 4), ("GET;COMMENT", 3), ("GET ;COMMENT", 12), ("N1 G1", 2),
            ("N100 G1", 7), ("GET*2", 3), ("GET ARG*2", 3), ("ÜSER", 4),
            ("\u212aELVIN", 6), ("G1X", 3), ("G1.2.3", 6), ("X" * 65, 65),
        ):
            with self.subTest(draft=draft, cursor=cursor):
                editor = LineEditor()
                feed(editor, draft + LEFT * (len(draft) - cursor))
                self.assertIsNone(editor.completion_target())
                self.assertEqual(feed(editor, TAB + REFRESH + ACCEPT), [])
                self.assertEqual((editor.text, editor.cursor), (draft, cursor))

        for prefix in ("g", "g38.", "G38.2", "a_b2", "__", "A" * 64):
            with self.subTest(prefix=prefix):
                editor = LineEditor()
                self.assertEqual(feed(editor, prefix + TAB), [("complete", None)])
                self.assertEqual(editor.completion_target().prefix, prefix)

    def test_safe_grammar_keeps_supported_names_and_omits_controls(self):
        for name in ("G1", "g38.2", "QUICK_STOP", "__private", "A", "_", "AA0"):
            self.assertIsNotNone(COMMAND_NAME.fullmatch(name), name)
        for name in ("G1X", "G38.", "A.1", "A A", "A\x1b", "A\n", "A\u202e", "K\u212a", "M²"):
            self.assertIsNone(COMMAND_NAME.fullmatch(name), name)

    def test_paste_and_escape_handling_cannot_activate_completion(self):
        for key in COMPLETION_ACTIONS:
            with self.subTest(key=key):
                editor = LineEditor()
                feed(editor, "GET_P")
                target = editor.completion_target()
                feed(editor, PASTE_START)
                self.assertIsNone(editor.completion_target())
                self.assertFalse(editor.apply_completion(target, "OSITION"))
                self.assertEqual(feed(editor, f"IGNORED{key}\nIGNORED"), [])
                self.assertEqual(feed(editor, PASTE_END), [
                    ("warning", "paste ignored; enter one line of printable text"),
                ])
                self.assertEqual(editor.completion_target(), target)

                self.assertEqual(feed(editor, "\x1b["), [])
                self.assertIsNone(editor.completion_target())
                self.assertFalse(editor.apply_completion(target, "OSITION"))
                self.assertEqual(feed(editor, key + "\r\n"), [
                    ("warning", "unfinished terminal sequence discarded"),
                ])
                self.assertEqual(editor.completion_target(), target)
                self.assertEqual(feed(editor, key), [(COMPLETION_ACTIONS[key], None)])

    def test_proposal_rejects_reverted_changes(self):
        for change in (LEFT + RIGHT, "_" + "\x7f", UP + DOWN, "\rGET_P"):
            with self.subTest(change=change):
                editor = LineEditor()
                feed(editor, "PREVIOUS\rGET_P")
                old_target = editor.completion_target()
                feed(editor, change)
                self.assertEqual((editor.text, editor.cursor), ("GET_P", 5))
                self.assertNotEqual(editor.completion_target(), old_target)
                self.assertFalse(editor.apply_completion(old_target, "OSITION"))
                self.assertEqual((editor.text, editor.cursor), ("GET_P", 5))

    def test_suffix_rejection_is_atomic_at_utf8_capacity(self):
        editor = LineEditor()
        fragment = "GE"
        arguments = " " + "é" * ((MAX_LINE_BYTES - 4) // 2)
        feed(editor, PASTE_START + fragment + arguments + PASTE_END)
        feed(editor, "\x01" + RIGHT * len(fragment))
        self.assertEqual(len(editor.text.encode()), MAX_LINE_BYTES - 1)
        target = editor.completion_target()
        for suffix in ("T_POSITION", "\x1b", "\u202e", "", "X" * 64):
            self.assertFalse(editor.apply_completion(target, suffix))
            self.assertEqual(editor.completion_target(), target)
            self.assertEqual((editor.text, editor.cursor), (fragment + arguments, len(fragment)))
        self.assertTrue(editor.apply_completion(target, "T"))
        self.assertEqual(len(editor.text.encode()), MAX_LINE_BYTES)
        self.assertEqual(feed(editor, "\r"), [("submit", "GET" + arguments)])

    def test_state_machine_matches_independent_boundary_model(self):
        # Model ordinary editing with lists and inspect boundary position by
        # partitioning the whole line, independently of the editor's parser.
        command = re.compile(r"([A-Za-z_][A-Za-z_][A-Za-z_0-9]*|[A-Za-z_])\Z")
        for seed in range(16):
            rng = random.Random(seed)
            text, cursor = [], 0
            editor = LineEditor()
            for step in range(250):
                event = rng.choice(("G", "t", "_", " ", "界", LEFT, RIGHT, "\x7f", "\x15", "\r",
                                    TAB, ACCEPT, REFRESH))
                line = "".join(text)
                leading = len(line) - len(line.lstrip(" "))
                token = line[leading:].partition(" ")[0]
                eligible = bool(command.fullmatch(token)) and cursor == leading + len(token)
                expected = []
                if event in COMPLETION_ACTIONS:
                    if eligible:
                        expected = [(COMPLETION_ACTIONS[event], None)]
                elif event == LEFT:
                    cursor = max(cursor - 1, 0)
                elif event == RIGHT:
                    cursor = min(cursor + 1, len(text))
                elif event == "\x7f":
                    if cursor:
                        cursor -= 1
                        del text[cursor]
                elif event == "\x15":
                    text, cursor = [], 0
                elif event == "\r":
                    expected = [("submit", line)]
                    text, cursor = [], 0
                else:
                    text.insert(cursor, event)
                    cursor += 1
                self.assertEqual(feed(editor, event), expected, (seed, step, event))
                self.assertEqual((editor.text, editor.cursor), ("".join(text), cursor), (seed, step, event))

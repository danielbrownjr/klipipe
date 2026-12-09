import random
import unittest

from klipipe.editor import LineEditor, MAX_HISTORY_BYTES, MAX_HISTORY_ENTRIES, MAX_LINE_BYTES


UP = "\x1b[A"
DOWN = "\x1b[B"
LEFT = "\x1b[D"
RIGHT = "\x1b[C"
PASTE_START = "\x1b[200~"
PASTE_END = "\x1b[201~"


def feed(editor, text):
    actions = []
    for char in text:
        action = editor.key(char)
        if action is not None:
            actions.append(action)
    return actions


class EditorModelTests(unittest.TestCase):
    def test_history_restores_draft_and_cursor_and_edits_copies(self):
        editor = LineEditor()
        self.assertEqual(feed(editor, "first\rsecond\r"), [
            ("submit", "first"), ("submit", "second"),
        ])
        feed(editor, "draft" + LEFT * 2)
        self.assertEqual((editor.text, editor.cursor), ("draft", 3))
        feed(editor, UP + "\x7fX")
        self.assertEqual(editor.text, "seconX")
        feed(editor, UP + DOWN)
        self.assertEqual(editor.text, "second")
        feed(editor, DOWN)
        self.assertEqual((editor.text, editor.cursor), ("draft", 3))
        self.assertEqual(feed(editor, "!\r"), [("submit", "dra!ft")])

    def test_history_never_deduplicates_or_records_whitespace(self):
        editor = LineEditor()
        self.assertEqual(feed(editor, "repeat\rrepeat\r   \r"), [
            ("submit", "repeat"), ("submit", "repeat"), ("submit", "   "),
        ])
        feed(editor, UP)
        self.assertEqual(editor.text, "repeat")
        feed(editor, UP)
        self.assertEqual(editor.text, "repeat")
        feed(editor, DOWN + DOWN)
        self.assertEqual(editor.text, "")

    def test_history_count_and_utf8_byte_limits_evict_oldest(self):
        editor = LineEditor()
        for index in range(MAX_HISTORY_ENTRIES + 5):
            feed(editor, f"command-{index}\r")
        feed(editor, UP * (MAX_HISTORY_ENTRIES + 1))
        self.assertEqual(editor.text, "command-5")
        self.assertEqual(len(editor._history), MAX_HISTORY_ENTRIES)

        editor = LineEditor()
        texts = [str(index) + "🌱" * ((MAX_LINE_BYTES - 1) // 4) for index in range(7)]
        for text in texts:
            self.assertEqual(feed(editor, PASTE_START + text + PASTE_END + "\r"), [("submit", text)])
        self.assertEqual(tuple(editor._history), tuple(texts[-4:]))
        self.assertEqual(editor._history_bytes, sum(len(text.encode()) for text in texts[-4:]))
        self.assertLessEqual(editor._history_bytes, MAX_HISTORY_BYTES)

    def test_typed_overflow_cannot_send_a_truncated_command(self):
        editor = LineEditor()
        original = "é" * (MAX_LINE_BYTES // 2)
        feed(editor, original)
        overflow = feed(editor, "界x\r")
        self.assertEqual([action for action, _ in overflow], ["warning", "warning"])
        self.assertEqual(editor.text, original)
        self.assertEqual(feed(editor, LEFT + RIGHT + "\r"), overflow[-1:])
        self.assertEqual(feed(editor, "\x7f!\r"), [("submit", original[:-1] + "!")])

    def test_unicode_cursor_delete_home_end_and_eof(self):
        editor = LineEditor()
        feed(editor, "é界🙂\x1bOH" + RIGHT + "\x04")
        self.assertEqual((editor.text, editor.cursor), ("é🙂", 1))
        feed(editor, "\x1b[4~" + "\x04")
        self.assertEqual(editor.cursor, 2)
        feed(editor, "\x01" + "\x1b[3~" + "\x05")
        self.assertEqual((editor.text, editor.cursor), ("🙂", 1))
        self.assertEqual(feed(editor, "\x15\x04"), [("eof", None)])

    def test_unhandled_terminal_controls_do_not_change_draft_or_submit(self):
        editor = LineEditor()
        feed(editor, "draft" + LEFT * 2)
        inert = (
            "\x1b[12;65R", "\x9b1;2R", "\x1b[?29;4c", "\x1b(0",
            "\x1b[Mx\ny", "\x1b]label\nend\x07", "\x9dlabel\rend\x9c",
            "\x1bPfoo\r\x07bar\x1b\\", "\x90x\n\x9c", "\x1b_payload\n\x1b\\",
            "\x1b[" + "1" * 10_000 + "\rR", "\x1b[\nD",
        )
        for notation in inert:
            with self.subTest(notation=notation[:30]):
                self.assertEqual(feed(editor, notation), [])
                self.assertEqual((editor.text, editor.cursor), ("draft", 3))
        self.assertEqual(feed(editor, "\r"), [("submit", "draft")])

    def test_fragmented_tty_sequences_and_transactional_bracketed_paste(self):
        editor = LineEditor()
        feed(editor, "AB")
        for part in ("\x1b", "[", "D"):
            self.assertEqual(feed(editor, part), [])
        self.assertEqual(editor.cursor, 1)
        for part in ("\x1b[20", "0~", " cafés 東京 ", "\x1b[", "201~"):
            self.assertEqual(feed(editor, part), [])
        self.assertEqual(editor.text, "A cafés 東京 B")
        feed(editor, "\x9b200~ok\x9b201~")
        self.assertEqual(editor.text, "A cafés 東京 okB")

    def test_invalid_or_oversized_pastes_preserve_active_draft(self):
        editor = LineEditor()
        feed(editor, "draft" + LEFT * 3)
        for content in (
            "a\nb\r", "\ud800encoded sentinel", "x\x1b[31my", "🌱" * MAX_LINE_BYTES,
        ):
            with self.subTest(content=content[:20]):
                actions = feed(editor, PASTE_START + content + PASTE_END)
                self.assertEqual([action for action, _ in actions], ["warning"])
                self.assertEqual((editor.text, editor.cursor), ("draft", 2))
        self.assertEqual(feed(editor, "\r"), [("submit", "draft")])

    def test_random_editing_matches_list_reference(self):
        keys = {
            "left": LEFT, "right": RIGHT, "home": "\x1b[H", "end": "\x1b[F",
            "back": "\x7f", "del": "\x1b[3~", "clear": "\x15", "enter": "\r",
            "up": UP, "down": DOWN,
        }
        # The reference works on a list plus a signed history distance, without
        # sharing production cursor or escape-processing code.
        for seed in range(12):
            chooser = random.Random(seed)
            editor = LineEditor()
            line, history, saved = [], [], ([], 0)
            position, distance = 0, 0
            for index in range(350):
                choice = chooser.choice([*keys, "é", "界", "🙂", "x", " "])
                expected = []
                if choice == "left" and position:
                    position -= 1
                elif choice == "right" and position < len(line):
                    position += 1
                elif choice == "home":
                    position = 0
                elif choice == "end":
                    position = len(line)
                elif choice == "back" and position:
                    position -= 1
                    del line[position]
                elif choice == "del" and position < len(line):
                    del line[position]
                elif choice == "clear":
                    line, position = [], 0
                elif choice == "enter":
                    command = "".join(line)
                    expected = [("submit", command)]
                    if command.strip():
                        history = ([command] + history)[:MAX_HISTORY_ENTRIES]
                    line, position, distance = [], 0, 0
                elif choice == "up" and distance < len(history):
                    if not distance:
                        saved = line.copy(), position
                    line = list(history[distance])
                    position = len(line)
                    distance += 1
                elif choice == "down" and distance:
                    distance -= 1
                    if distance:
                        line = list(history[distance - 1])
                        position = len(line)
                    else:
                        line, position = saved
                elif choice not in keys:
                    line.insert(position, choice)
                    position += 1
                with self.subTest(seed=seed, index=index, choice=choice):
                    self.assertEqual(feed(editor, keys.get(choice, choice)), expected)
                    self.assertEqual((editor.text, editor.cursor), ("".join(line), position))

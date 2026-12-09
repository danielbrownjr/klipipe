import asyncio
import unittest

from .test_terminal import HELP_FLAGS, communicate_terminal, plain, terminal


WIDTHS = (12, 16, 20, 24, 28, 32, 40, 80, 120)
FLAGS = (*HELP_FLAGS, b"--snapshot", b"--compare")


class NarrowHelpTests(unittest.IsolatedAsyncioTestCase):
    async def render(self, width, *args, env=None, redirected=False):
        stdout = asyncio.subprocess.PIPE if redirected else "tty"
        async with terminal(*args, width=width, stdout=stdout, stderr=asyncio.subprocess.PIPE,
                            env=env) as (process, tty):
            out, err, display = await communicate_terminal(process, tty)
        self.assertEqual((process.returncode, err), (0, b""))
        if redirected:
            self.assertEqual(display, b"")
        rendered = out if redirected else display
        self.assertNotIn(b"\x1b", rendered)
        self.assertNotIn(b"--mobile", rendered)
        return plain(rendered)

    async def test_width_matrix_preserves_full_flags_and_arguments(self):
        for width in WIDTHS:
            with self.subTest(width=width):
                # The actual stdout PTY width wins over shell column hints.
                rendered = await self.render(width, "--help", env={"COLUMNS": "120"})
                for flag in FLAGS:
                    self.assertIn(flag, rendered)
                for word in (b"PRESET", b"BEFORE", b"AFTER", b"[OPTIONS]", b"[GCODE]"):
                    self.assertIn(word, rendered)
                self.assertEqual(b"Keys:" in rendered, width <= 40)
                for line in rendered.splitlines():
                    if len(line) > width:
                        # An option spelling longer than the screen is the
                        # only deliberate overflow. All its parts stay intact.
                        self.assertIn(line, FLAGS)
                        self.assertGreater(len(line), width)

    async def test_accepted_unlisted_prefixes_select_the_same_layout_in_both_orders(self):
        desktop = await self.render(80, "--help")
        compact = await self.render(80, "--mobile", "--help")
        self.assertNotEqual(compact, desktop)
        self.assertIn(b"Keys:", compact)
        for prefix in ("--m", "--mo", "--mob", "--mobi", "--mobil"):
            with self.subTest(prefix=prefix):
                self.assertEqual(await self.render(80, prefix, "--help"), compact)
                self.assertEqual(await self.render(80, "--help", prefix), compact)

        # An option-like value after the end-of-options marker, or attached
        # to another option, does not select presentation.
        self.assertEqual(await self.render(80, "--help", "--", "--m"), desktop)
        self.assertEqual(await self.render(80, "--help", "--url=--m"), desktop)

    async def test_plain_terminal_profiles_render_narrow_help_identically(self):
        default = await self.render(16, "--help")
        profiles = (
            {"TERM": "dumb"},
            {"TERM": "unavailable-terminfo-entry", "PYTHON_COLORS": "1"},
            {"NO_COLOR": "1", "PYTHON_COLORS": "1"},
        )
        for env in profiles:
            with self.subTest(env=env):
                self.assertEqual(await self.render(16, "--help", env=env), default)

    async def test_redirected_help_keeps_desktop_profile_and_ignores_prefixes(self):
        baseline = await self.render(120, "--help", redirected=True)
        self.assertIn(b"Examples:", baseline)
        self.assertNotIn(b"Keys:", baseline)
        for arguments in (("--help",), ("--m", "--help"), ("--help", "--m")):
            with self.subTest(arguments=arguments):
                self.assertEqual(await self.render(12, *arguments, redirected=True), baseline)

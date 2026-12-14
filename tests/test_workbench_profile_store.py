"""Bounded persistence, conflict handling and failure recovery."""

import errno
import fcntl
import json
import os
from pathlib import Path
import stat
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from klipipe.workbench._profile_store import MAX_DOCUMENT_BYTES, PreferenceError, ProfileStore
from klipipe.workbench.ui.deck_layout import Grid, LayoutPreferences


class ProfileStoreTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name) / "config"
        self.directory = self.base / "klipipe" / "phaseglass"
        self.record = self.directory / "named-printer.json"
        self.lock = self.record.with_suffix(".lock")
        self.store = ProfileStore("named-printer", base=self.base)
        self.default = LayoutPreferences()
        self.initial = LayoutPreferences(Grid(2, 2), ("extruder", "heater_bed"),
                                         ("heater_bed",), ("temperature_sensor missing",))

    def seed(self):
        revision = self.store.save(self.initial, None)
        return revision, self.record.read_bytes()

    def replace_contents(self, raw):
        self.record.write_bytes(raw)
        self.record.chmod(0o600)

    def test_first_load_is_read_only_and_independent_profiles_round_trip(self):
        self.assertEqual(self.store.load(), (self.default, None))
        self.assertFalse(self.base.exists())
        revision, data = self.seed()
        self.assertEqual(self.store.load(), (self.initial, revision))
        self.assertEqual(stat.S_IMODE(self.directory.stat().st_mode), 0o700)
        for path in (self.record, self.lock):
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(json.loads(data), {"version": 1, "profile": "named-printer", "grid": [2, 2],
                                            "order": ["extruder", "heater_bed"], "pinned": ["heater_bed"],
                                            "hidden": ["temperature_sensor missing"]})
        other = ProfileStore("local", base=self.base)
        other.save(LayoutPreferences(Grid(1, 1)), None)
        self.assertEqual(other.load()[0], LayoutPreferences(Grid(1, 1)))
        self.assertEqual(self.record.read_bytes(), data)

    def test_all_supported_grids_with_identifier_limit_auto_and_full_reset(self):
        revision = None
        full = tuple(f"heater_generic missing_{index:02d}_" + "x" * 65 for index in range(32))
        for grid in (None, *(Grid(cols, rows) for cols in range(1, 4) for rows in range(1, 3))):
            preferences = LayoutPreferences(grid, full, tuple(reversed(full)), full)
            revision = self.store.save(preferences, revision)
            self.assertEqual(self.store.load(), (preferences, revision))
        auto = LayoutPreferences(None, full, tuple(reversed(full)), full)
        revision = self.store.save(auto, revision)
        self.assertEqual(self.store.load(), (auto, revision))
        revision = self.store.save(self.default, revision)
        self.assertEqual(self.store.load(), (self.default, revision))

    def test_linux_xdg_and_darwin_config_paths_and_relative_xdg_fallback(self):
        home = self.base / "home"
        xdg = self.base / "xdg"
        for platform, config, location in (("linux", str(xdg), xdg),
                                           ("linux", "relative", home / ".config"),
                                           ("darwin", str(xdg), home / "Library" / "Application Support")):
            with self.subTest(platform=platform, config=config):
                with (patch("klipipe.workbench._profile_store.sys.platform", platform),
                      patch("klipipe.workbench._profile_store.Path.home", return_value=home),
                      patch.dict(os.environ, {"XDG_CONFIG_HOME": config})):
                    store = ProfileStore("endpoint-" + "0" * 64)
                    self.assertEqual(store.load(), (self.default, None))
                    store.save(self.initial, None)
                path = location / "klipipe" / "phaseglass" / ("endpoint-" + "0" * 64 + ".json")
                self.assertTrue(path.is_file())

    def test_invalid_records_are_preserved(self):
        _, data = self.seed()
        record = json.loads(data)
        for raw, diagnostic in (
            (b"not json", "Profile data invalid"),
            (b"\xff", "Profile data invalid"),
            (b'{"version":1,"version":1}', "Profile data invalid"),
            (b"[" * 1500, "Profile data invalid"),
            (b" " * (MAX_DOCUMENT_BYTES + 1), "Profile data too large"),
            (json.dumps(record | {"version": 2}).encode(), "Profile version unsupported"),
            (json.dumps(record | {"version": True}).encode(), "Profile data invalid"),
            (json.dumps(record | {"profile": "local"}).encode(), "Profile data invalid"),
            (json.dumps(record | {"focus": "extruder"}).encode(), "Profile data invalid"),
            (json.dumps(record | {"grid": [True, 1]}).encode(), "Profile data invalid"),
            (json.dumps(record | {"grid": {"columns": 1, "rows": 2}}).encode(), "Profile data invalid"),
            (json.dumps(record | {"order": "extruder"}).encode(), "Profile data invalid"),
            (json.dumps(record | {"pinned": ["../thermistor"]}).encode(), "Profile data invalid"),
            (json.dumps(record | {"hidden": ["extruder", "extruder"]}).encode(), "Profile data invalid"),
            (json.dumps(record | {"hidden": [f"heater_generic {n}" for n in range(32)]}).encode(),
             "Profile data invalid"),
        ):
            with self.subTest(raw=raw[:45]):
                self.replace_contents(raw)
                with self.assertRaisesRegex(PreferenceError, diagnostic):
                    self.store.load()
                with self.assertRaisesRegex(PreferenceError, diagnostic):
                    self.store.save(self.default, None)
                self.assertEqual(self.record.read_bytes(), raw)

    def test_configured_secret_cannot_be_stored_or_reloaded_as_an_identifier(self):
        secret = "canarySecret"
        original = LayoutPreferences(order=("heater_generic " + secret,))
        private_store = ProfileStore("named-printer", secret=secret, base=self.base)
        with self.assertRaisesRegex(PreferenceError, "^Profile contains private IDs$"):
            private_store.save(original, None)
        self.assertFalse(self.base.exists())
        self.store.save(original, None)
        old = self.record.read_bytes()
        with self.assertRaisesRegex(PreferenceError, "^Profile contains private IDs$"):
            private_store.load()
        with self.assertRaisesRegex(PreferenceError, "^Profile contains private IDs$"):
            private_store.save(self.default, None)
        self.assertEqual(self.record.read_bytes(), old)
        with self.assertRaisesRegex(PreferenceError, "^Invalid profile identity$"):
            ProfileStore("named-canarysecret", secret=secret, base=self.base)

    def test_profile_keys_and_group_readable_records_are_rejected(self):
        for key in ("../escape", "named-../escape", "named-Upper", "local.json", "endpoint-short"):
            with self.subTest(key=key), self.assertRaisesRegex(PreferenceError, "^Invalid profile identity$"):
                ProfileStore(key, base=self.base)
        revision, contents = self.seed()
        self.record.chmod(0o644)
        with self.assertRaisesRegex(PreferenceError, "^Profile permissions unsafe$"):
            self.store.load()
        with self.assertRaisesRegex(PreferenceError, "^Profile permissions unsafe$"):
            self.store.save(self.default, revision)
        self.assertEqual(self.record.read_bytes(), contents)
        self.record.chmod(0o600)
        self.directory.chmod(0o755)
        with self.assertRaisesRegex(PreferenceError, "^Profile permissions unsafe$"):
            self.store.load()

    def test_unwritable_profile_directory_preserves_saved_bytes(self):
        revision, data = self.seed()
        real_open = os.open

        def no_create(path, flags, *args, **kwargs):
            if flags & os.O_EXCL:
                raise OSError(errno.EACCES, "private fixture path")
            return real_open(path, flags, *args, **kwargs)

        with patch("klipipe.workbench._profile_store.os.open", side_effect=no_create):
            with self.assertRaisesRegex(PreferenceError, "^Profile save failed$"):
                self.store.save(self.default, revision)
        self.assertEqual(self.record.read_bytes(), data)

    def test_record_and_lock_symlinks_cannot_read_or_clobber_target(self):
        revision, before = self.seed()
        outside = self.base / "outside.json"
        outside.write_bytes(before)
        self.record.unlink()
        self.record.symlink_to(outside)
        with self.assertRaisesRegex(PreferenceError, "^Profile read failed$"):
            self.store.load()
        with self.assertRaisesRegex(PreferenceError, "^Profile save failed$"):
            self.store.save(self.default, revision)
        self.assertTrue(self.record.is_symlink())
        self.assertEqual(outside.read_bytes(), before)
        self.record.unlink()
        self.replace_contents(before)
        revision = self.store.load()[1]
        self.lock.unlink()
        self.lock.symlink_to(outside)
        with self.assertRaisesRegex(PreferenceError, "^Profile save failed$"):
            self.store.save(self.default, revision)
        self.assertEqual(self.record.read_bytes(), before)
        self.assertEqual(outside.read_bytes(), before)

    def test_profile_directory_symlink_and_fifo_are_rejected(self):
        _, before = self.seed()
        original = self.directory.with_name("saved")
        self.directory.rename(original)
        self.directory.symlink_to(original, target_is_directory=True)
        with self.assertRaises(PreferenceError):
            self.store.load()
        with self.assertRaises(PreferenceError):
            self.store.save(self.default, None)
        self.assertEqual((original / self.record.name).read_bytes(), before)
        self.directory.unlink()
        original.rename(self.directory)
        self.record.unlink()
        os.mkfifo(self.record, 0o600)
        with self.assertRaisesRegex(PreferenceError, "^Profile permissions unsafe$"):
            self.store.load()

    def test_stale_revisions_cannot_overwrite_and_equal_content_is_still_newer(self):
        stale = ProfileStore("named-printer", base=self.base)
        self.assertEqual(stale.load(), (self.default, None))
        first, before = self.seed()
        with self.assertRaisesRegex(PreferenceError, "^Profile changed elsewhere$"):
            stale.save(self.default, None)
        newer = self.store.save(LayoutPreferences(Grid(1, 1)), first)
        self.store.save(self.initial, newer)
        self.assertEqual(self.record.read_bytes(), before)
        with self.assertRaisesRegex(PreferenceError, "^Profile changed elsewhere$"):
            stale.save(self.default, first)
        self.assertEqual(self.store.load()[0], self.initial)

    def test_locked_profile_rejects_competing_writer_and_does_not_block_another_profile(self):
        revision, data = self.seed()
        with self.lock.open("r+b") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaisesRegex(PreferenceError, "^Profile is busy$"):
                ProfileStore("named-printer", base=self.base).save(self.default, revision)
            ProfileStore("named-other", base=self.base).save(self.initial, None)
            self.assertEqual(self.record.read_bytes(), data)
            self.assertEqual(self.store.load(), (self.initial, revision))
        self.store.save(self.default, revision)

    def test_replace_failure_and_interruption_leave_data_and_clean_temporary_file(self):
        revision, data = self.seed()
        for error_class, error, message in (
            (PreferenceError, OSError(errno.EIO, "internal fixture"), "^Profile save failed$"),
            (KeyboardInterrupt, KeyboardInterrupt(), ""),
        ):
            with self.subTest(error=error_class):
                with patch("klipipe.workbench._profile_store.os.replace", side_effect=error):
                    with self.assertRaisesRegex(error_class, message):
                        self.store.save(self.default, revision)
                self.assertEqual(self.record.read_bytes(), data)
                self.assertEqual(set(self.directory.iterdir()), {self.record, self.lock})

    def test_file_fsync_failure_preserves_previous_record(self):
        revision, data = self.seed()
        with patch("klipipe.workbench._profile_store.os.fsync", side_effect=OSError(errno.EIO, "fixture")):
            with self.assertRaisesRegex(PreferenceError, "^Profile save failed$"):
                self.store.save(self.default, revision)
        self.assertEqual(self.record.read_bytes(), data)
        self.assertEqual(set(self.directory.iterdir()), {self.record, self.lock})

    def test_directory_fsync_failure_reports_uncertain_durability_after_atomic_install(self):
        revision, _ = self.seed()
        real_sync = os.fsync

        def fail_directory(fd):
            if stat.S_ISDIR(os.fstat(fd).st_mode):
                raise OSError(errno.EIO, "fixture")
            return real_sync(fd)

        with patch("klipipe.workbench._profile_store.os.fsync", side_effect=fail_directory):
            with self.assertRaisesRegex(PreferenceError, "^Save durability unknown$"):
                self.store.save(self.default, revision)
        self.assertEqual(self.store.load()[0], self.default)
        with self.assertRaisesRegex(PreferenceError, "^Profile changed elsewhere$"):
            self.store.save(self.initial, revision)

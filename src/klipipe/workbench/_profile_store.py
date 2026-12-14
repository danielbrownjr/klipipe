"""Bounded local PHASEGLASS profile files. Call only off the terminal thread."""

from contextlib import contextmanager
import errno
import fcntl
import hashlib
import json
import os
from pathlib import Path
import secrets
import stat
import sys

from ._profile_identity import valid_profile_key
from .ui.deck_layout import Grid, LayoutPreferences


MAX_DOCUMENT_BYTES = 16 * 1024
_VERSION = 1
_FIELDS = {"version", "profile", "grid", "order", "pinned", "hidden"}
_DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_READ_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK


class PreferenceError(Exception):
    """A fixed-message failure safe to display to the operator."""


def _config_root():
    home = Path.home()
    if sys.platform == "darwin":
        return home / "Library" / "Application Support"
    xdg = Path(os.environ.get("XDG_CONFIG_HOME", ""))
    return xdg if xdg.is_absolute() else home / ".config"


def _check_owner(info, *, forbidden, file=False):
    if (info.st_uid != os.geteuid() or info.st_mode & forbidden
            or (file and (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1))):
        raise PreferenceError("Profile permissions unsafe")


def _open_child(parent, name, *, create, private=False):
    created = False
    if create:
        try:
            os.mkdir(name, 0o700, dir_fd=parent)
            created = True
        except FileExistsError:
            pass
    child = os.open(name, _DIRECTORY_FLAGS, dir_fd=parent)
    try:
        _check_owner(os.fstat(child), forbidden=0o077 if private else 0o022)
        if created:
            os.fsync(parent)
    except BaseException:
        os.close(child)
        raise
    return child


def _open_base(path, *, create):
    # Find an existing ancestor when the configuration root needs creation.
    # All new descendants are opened relative to the acquired directory.
    missing = []
    while True:
        try:
            directory = os.open(path, _DIRECTORY_FLAGS)
            break
        except FileNotFoundError:
            if not create or path.parent == path:
                raise
            missing.append(path.name)
            path = path.parent
    try:
        for name in reversed(missing):
            child = _open_child(directory, name, create=True)
            os.close(directory)
            directory = child
        _check_owner(os.fstat(directory), forbidden=0o022)
    except BaseException:
        os.close(directory)
        raise
    return directory


def _strict_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate field")
        result[key] = value
    return result


def _stat_identity(info):
    return info.st_dev, info.st_ino, info.st_ctime_ns, info.st_mtime_ns, info.st_size


def _revision(info, data):
    return _stat_identity(info), hashlib.sha256(data).digest()


class ProfileStore:
    """A single versioned profile with an optimistic save guarded by flock."""

    def __init__(self, key, *, secret="", base=None):
        if not valid_profile_key(key):
            raise PreferenceError("Invalid profile identity")
        if secret and key.startswith("named-") and secret.lower() in key[6:]:
            raise PreferenceError("Invalid profile identity")
        self.key = key
        self._secret = secret
        self._base = None if base is None else Path(base)

    @contextmanager
    def _directory(self, *, create):
        if self._base is None:
            self._base = _config_root()
        base = self._base
        if not base.is_absolute():
            raise PreferenceError("Profile path unavailable")
        root = _open_base(base, create=create)
        try:
            app = _open_child(root, "klipipe", create=create)
            try:
                directory = _open_child(app, "phaseglass", create=create, private=True)
                try:
                    yield directory
                finally:
                    os.close(directory)
            finally:
                os.close(app)
        finally:
            os.close(root)

    def _reject_secret(self, preferences):
        if self._secret and any(self._secret in value
                                for sequence in (preferences.order, preferences.pinned, preferences.hidden)
                                for value in sequence):
            raise PreferenceError("Profile contains private IDs")

    def _decode(self, data):
        try:
            record = json.loads(data.decode("utf-8"), object_pairs_hook=_strict_object)
            if not isinstance(record, dict) or type(record.get("version")) is not int:
                raise ValueError
            if record["version"] != _VERSION:
                raise PreferenceError("Profile version unsupported")
            if record.keys() != _FIELDS or record["profile"] != self.key:
                raise ValueError
            grid = record["grid"]
            if grid is not None and (not isinstance(grid, list) or len(grid) != 2):
                raise ValueError
            if not all(isinstance(record[field], list) for field in ("order", "pinned", "hidden")):
                raise ValueError
            preferences = LayoutPreferences(None if grid is None else Grid(*grid),
                                            record["order"], record["pinned"], record["hidden"])
        except (ValueError, TypeError, RecursionError):
            raise PreferenceError("Profile data invalid") from None
        self._reject_secret(preferences)
        return preferences

    def _read(self, directory):
        try:
            fd = os.open(self.key + ".json", _READ_FLAGS, dir_fd=directory)
        except FileNotFoundError:
            return LayoutPreferences(), None
        with os.fdopen(fd, "rb") as stream:
            before = os.fstat(stream.fileno())
            _check_owner(before, forbidden=0o077, file=True)
            if before.st_size > MAX_DOCUMENT_BYTES:
                raise PreferenceError("Profile data too large")
            data = stream.read(MAX_DOCUMENT_BYTES + 1)
            after = os.fstat(stream.fileno())
        if len(data) > MAX_DOCUMENT_BYTES:
            raise PreferenceError("Profile data too large")
        if len(data) != after.st_size or _stat_identity(before) != _stat_identity(after):
            raise PreferenceError("Profile changed elsewhere")
        return self._decode(data), _revision(after, data)

    def load(self):
        try:
            with self._directory(create=False) as directory:
                return self._read(directory)
        except FileNotFoundError:
            return LayoutPreferences(), None
        except (OSError, ValueError, RuntimeError):
            raise PreferenceError("Profile read failed") from None

    @contextmanager
    def _locked(self, directory):
        lock = os.open(self.key + ".lock", os.O_CREAT | os.O_RDWR | os.O_NONBLOCK | os.O_NOFOLLOW,
                       0o600, dir_fd=directory)
        try:
            _check_owner(os.fstat(lock), forbidden=0o077, file=True)
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK):
                    raise
                raise PreferenceError("Profile is busy") from None
            yield
        finally:
            os.close(lock)

    def _replace(self, directory, data):
        temporary = ".pending-" + secrets.token_hex(16)
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600,
                     dir_fd=directory)
        replaced = False
        try:
            pending = memoryview(data)
            while pending:
                count = os.write(fd, pending)
                if count == 0:
                    raise OSError("short profile write")
                pending = pending[count:]
            os.fsync(fd)
            os.replace(temporary, self.key + ".json", src_dir_fd=directory, dst_dir_fd=directory)
            replaced = True
            try:
                os.fsync(directory)
                return _revision(os.fstat(fd), data)
            except OSError:
                raise PreferenceError("Save durability unknown") from None
        finally:
            try:
                os.close(fd)
            finally:
                if not replaced:
                    try:
                        os.unlink(temporary, dir_fd=directory)
                    except FileNotFoundError:
                        pass

    def save(self, preferences, expected_revision):
        self._reject_secret(preferences)
        grid = preferences.grid
        record = {"version": _VERSION, "profile": self.key,
                  "grid": None if grid is None else [grid.columns, grid.rows],
                  "order": preferences.order, "pinned": preferences.pinned, "hidden": preferences.hidden}
        data = (json.dumps(record, separators=(",", ":")) + "\n").encode("utf-8")
        if len(data) > MAX_DOCUMENT_BYTES:
            raise PreferenceError("Profile data too large")
        try:
            with self._directory(create=True) as directory, self._locked(directory):
                _, current_revision = self._read(directory)
                if expected_revision != current_revision:
                    raise PreferenceError("Profile changed elsewhere")
                return self._replace(directory, data)
        except (OSError, ValueError, RuntimeError):
            raise PreferenceError("Profile save failed") from None

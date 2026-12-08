"""Compare a staged qualification wheel and its installation to archived Git source."""

import json
import sys
import tomllib
import zipfile
from importlib import metadata
from pathlib import Path


def package_files(package):
    return {
        path.relative_to(package.parent).as_posix(): path.read_bytes()
        for path in package.rglob("*") if path.is_file() and "__pycache__" not in path.parts
    }


def compare(actual, expected):
    if actual.keys() != expected.keys():
        missing = sorted(expected.keys() - actual.keys())
        extra = sorted(actual.keys() - expected.keys())
        raise SystemExit(f"Wheel package file set differs from Git source (missing {missing}, extra {extra})")
    for name, content in expected.items():
        if actual[name] != content:
            raise SystemExit(f"Wheel package content differs from Git source for {name}")


def verify_archive(artifact, expected):
    with zipfile.ZipFile(artifact) as wheel:
        names = wheel.namelist()
        if len(names) != len(set(names)):
            raise SystemExit("Duplicate paths in observation wheel")
        package = {}
        metadata_dirs = set()
        for name in names:
            parts = name.rstrip("/").split("/")
            if any(part in ("", ".", "..") or "\\" in part for part in parts):
                raise SystemExit("Invalid path in observation wheel")
            if parts[0] == "klipipe":
                if not name.endswith("/"):
                    if name not in expected:
                        raise SystemExit(f"Unexpected package file in observation wheel: {name}")
                    if wheel.getinfo(name).file_size != len(expected[name]):
                        raise SystemExit(f"Wheel package size differs from Git source for {name}")
                    package[name] = wheel.read(name)
            elif parts[0].endswith(".dist-info") and (len(parts) > 1 or name.endswith("/")):
                metadata_dirs.add(parts[0])
            else:
                raise SystemExit("Unexpected top-level path in observation wheel")
        if len(metadata_dirs) != 1:
            raise SystemExit("Expected one metadata directory in observation wheel")
    compare(package, expected)


def verify_installed(artifact, expected, source):
    dist = metadata.distribution("klipipe")
    version = tomllib.loads((source / "pyproject.toml").read_text())["project"]["version"]
    if dist.version != version:
        raise SystemExit("Installed wheel version differs from Git source")
    entry_points = dist.entry_points.select(group="console_scripts", name="klip")
    if [item.value for item in entry_points] != ["klipipe.cli:main"]:
        raise SystemExit("Installed wheel does not declare the expected klip entry point")
    origin = json.loads(dist.read_text("direct_url.json") or "{}")
    if origin.get("url") != artifact.as_uri():
        raise SystemExit("Installed wheel metadata does not reference the staged artifact")
    compare(package_files(dist.locate_file("klipipe")), expected)


def main():
    mode, artifact_path, source_path = sys.argv[1:]
    artifact = Path(artifact_path).resolve(strict=True)
    source = Path(source_path)
    expected = package_files(source / "src/klipipe")
    if not expected:
        raise SystemExit("No Klipipe package files found in archived Git source")
    if mode == "archive":
        try:
            verify_archive(artifact, expected)
        except zipfile.BadZipFile as exc:
            raise SystemExit(f"Invalid observation wheel: {exc}") from None
    elif mode == "installed":
        verify_installed(artifact, expected, source)
    else:
        raise SystemExit("Expected archive or installed wheel verification")
    print(f"Verified {len(expected)} {mode} package files match archived Git source")


if __name__ == "__main__":
    main()

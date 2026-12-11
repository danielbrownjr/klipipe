#!/usr/bin/env python3
"""Run exact-revision installed qualification and emit one portable evidence row."""

import argparse
import hashlib
import json
import os
import platform
import re
import resource
import signal
import struct
import subprocess
import sys
import sysconfig
import tempfile
import time
import unittest
from contextlib import nullcontext, redirect_stdout
from datetime import datetime, timezone
from importlib import metadata, util
from pathlib import Path
from urllib.parse import urlsplit

EXECUTION = {
    "physical-host": "native",
    "hosted-native": "native",
    "userspace-emulator": "emulated",
    "system-emulator": "emulated",
    "unspecified": "uncertain",
}
ARCHITECTURES = {"x86-64": 64, "arm64": 64, "armv7": 32}
REQUIRED_CHECKS = {"dependency_integrity", "installed_help", "installed_version", "unit_suite"}
SHA256 = re.compile(r"[0-9a-f]{64}")
SHA1 = re.compile(r"[0-9a-f]{40}")


def utc():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def architecture(machine):
    machine = machine.lower()
    if machine in ("x86_64", "amd64"):
        return "x86-64"
    if machine in ("arm64", "aarch64"):
        return "arm64"
    if machine in ("armv7", "armv7l", "armv7hl"):
        return "armv7"
    return "other"


def execution(provenance, target, machine, bits):
    claimed = EXECUTION[provenance]
    consistent = target == architecture(machine) and ARCHITECTURES.get(target) == bits
    confirmed = claimed != "native" or consistent
    return {
        "operator_provenance": provenance,
        "target_architecture": target,
        "classification": claimed if confirmed else "uncertain",
        "target_matches_machine_and_bitness": consistent,
    }


def qualification_locale():
    # CPython's UTF-8 mode does not set the native curses locale.
    return "en_US.UTF-8" if sys.platform == "darwin" else "C.UTF-8"


def environment():
    name = platform.system()
    distro = {}
    if name == "Linux":
        try:
            record = platform.freedesktop_os_release()
        except OSError:
            record = {}
        distro = {"distribution": record.get("ID"), "version": record.get("VERSION_ID")}
    elif name == "Darwin":
        distro = {"version": platform.mac_ver()[0]}
    return {
        "os": {"system": name, "kernel_release": platform.release(), **distro},
        "machine": platform.machine(),
        "userspace_bits": struct.calcsize("P") * 8,
        "qualification_locale": qualification_locale(),
        "python": {
            "implementation": platform.python_implementation(),
            "version": platform.python_version(),
            "build": list(platform.python_build()),
        },
    }


def git(repo, *args):
    return subprocess.check_output(
        ["git", "-C", str(repo), *args], stderr=subprocess.DEVNULL, timeout=30,
    ).decode("utf-8").strip()


def sha256(path):
    with path.open("rb") as stream:
        digest = hashlib.sha256()
        for chunk in iter(lambda: stream.read(128 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def artifact_record(args):
    if args.artifact is None:
        return None
    actual = sha256(args.artifact)
    return {
        "mode": args.mode,
        "sha256": actual,
        "expected_sha256": args.sha256,
        "bytes": args.artifact.stat().st_size,
        "matches_expected_sha256": actual == args.sha256,
    }


def package_matches_checkout(module, source, expected):
    if module is None or not expected:
        return False
    installed = {
        path.relative_to(module) for path in module.rglob("*")
        if path.is_file() and "__pycache__" not in path.relative_to(module).parts
    }
    return installed == expected and all(
        sha256(source / relative) == sha256(module / relative) for relative in expected
    )


def package_record(repo, artifact, requested_mode):
    try:
        package = metadata.distribution("klipipe")
    except metadata.PackageNotFoundError:
        return None

    dependencies = {}
    for requirement in package.requires or ():
        name = re.match(r"[A-Za-z0-9_.-]+", requirement)
        if name is not None:
            project = name[0].lower()
            try:
                dependencies[project] = metadata.version(project)
            except metadata.PackageNotFoundError:
                dependencies[project] = None

    origin = installed_origin(package.read_text("direct_url.json"))
    digest_matches = artifact is not None and origin[1] == artifact["sha256"]
    expected = {
        Path(name).relative_to("src/klipipe")
        for name in git(repo, "ls-files", "src/klipipe").splitlines()
    }
    spec = util.find_spec("klipipe")
    module = Path(spec.origin).parent if spec and spec.origin else None
    return {
        "name": package.metadata["Name"],
        "version": package.version,
        "license_expression": package.metadata.get("License-Expression"),
        "klip_entry_point": next(
            (entry.value for entry in package.entry_points
             if entry.name == "klip" and entry.group == "console_scripts"),
            None,
        ),
        "dependencies": dependencies,
        "requested_mode": requested_mode,
        "installed_mode": origin[0],
        "installed_archive_matches_artifact": digest_matches if artifact else None,
        "package_files_match_git_checkout": package_matches_checkout(module, repo / "src/klipipe", expected),
    }


def installed_origin(raw):
    """Return only evidence fields. Never serialize the local path or artifact URL."""
    try:
        record = json.loads(raw) if raw else {}
        if not isinstance(record, dict):
            return "unknown", None
        directory = record.get("dir_info")
        if isinstance(directory, dict):
            return ("editable" if directory.get("editable") is True else "source"), None
        archive = record.get("archive_info")
        if not isinstance(archive, dict):
            return "unknown", None
        url = record.get("url")
        path = urlsplit(url).path if isinstance(url, str) else ""
        if path.lower().endswith(".whl"):
            mode = "wheel"
        elif path.lower().endswith((".tar.gz", ".zip")):
            mode = "sdist"
        else:
            return "unknown", None
        hashes = archive.get("hashes")
        digest = hashes.get("sha256") if isinstance(hashes, dict) else None
        if digest is None:
            old_hash = archive.get("hash")
            if isinstance(old_hash, str) and old_hash.startswith("sha256="):
                digest = old_hash[7:]
        return mode, digest if isinstance(digest, str) and SHA256.fullmatch(digest) else None
    except ValueError:
        return "unknown", None


def check_environment(home):
    # Tests need system commands such as Bash and OpenSSL. Only pass PATH and
    # fresh local configuration. The test fixtures choose their own loopback peers.
    return {
        "PATH": os.pathsep.join([sysconfig.get_path("scripts"), os.environ.get("PATH", os.defpath)]),
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(home),
        "LC_ALL": qualification_locale(),
        "TERM": "dumb",
        "PYTHONNOUSERSITE": "1",
        "PYTHONUTF8": "1",
        "PIP_NO_INDEX": "1",
        "PIP_CONFIG_FILE": os.devnull,
    }


def run_check(name, command, repo, env, timeout, *, log_file=None):
    started_at = utc()
    start = time.monotonic()
    diagnostics = log_file.open("wb") if log_file is not None else nullcontext(subprocess.DEVNULL)
    with tempfile.TemporaryFile() as output, diagnostics as stderr:
        try:
            with subprocess.Popen(
                command, cwd=repo, env=env, stdin=subprocess.DEVNULL,
                stdout=output, stderr=stderr, start_new_session=True,
            ) as peer:
                try:
                    code = peer.wait(timeout=timeout)
                    status = "pass" if code == 0 else "fail"
                except subprocess.TimeoutExpired:
                    stop_group(peer.pid)
                    code = peer.wait()
                    status = "timeout"
                except KeyboardInterrupt:
                    stop_group(peer.pid)
                    raise
        except OSError:
            code, status = None, "unavailable"
        output.seek(0)
        stdout = output.read(32 * 1024)
    if log_file is not None and name != "unit_suite":
        log_file.with_suffix(".stdout").write_bytes(stdout)
    return {
        "name": name, "status": status, "exit_code": code, "started_at": started_at,
        "finished_at": utc(), "seconds": round(time.monotonic() - start, 6),
    }, stdout


def stop_group(pid):
    try:
        os.killpg(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def suite_child():
    with redirect_stdout(sys.stderr):
        loader = unittest.TestLoader()
        result = unittest.TextTestRunner(stream=sys.stderr, verbosity=2).run(loader.discover("."))
    print(json.dumps({
        "ran": result.testsRun,
        "failures": [test.id() for test, _ in result.failures],
        "errors": [test.id() for test, _ in result.errors],
        "expected_failures": [test.id() for test, _ in result.expectedFailures],
        "unexpected_successes": [test.id() for test in result.unexpectedSuccesses],
        "skipped": [{"test": str(test.id()), "reason": reason} for test, reason in result.skipped],
    }))
    return 0 if result.testsRun and result.wasSuccessful() else 1


def run_checks(repo, package, artifact, args):
    if args.skip is not None:
        return [{"name": "installed_qualification", "status": "skipped", "reason": args.skip}]
    if package is None:
        return [{"name": "installed_qualification", "status": "unavailable", "reason": "Klipipe not installed"}]
    if (
        not package["package_files_match_git_checkout"]
        or package["installed_mode"] != args.mode
        or package["license_expression"] != "AGPL-3.0-only"
        or package["klip_entry_point"] != "klipipe.cli:main"
        or (artifact is not None and not (
            artifact["matches_expected_sha256"] and package["installed_archive_matches_artifact"]
        ))
    ):
        return [{"name": "installed_qualification", "status": "fail", "reason": "package provenance mismatch"}]

    checks = []
    with tempfile.TemporaryDirectory(prefix="klipipe-qualification-") as home:
        env = check_environment(home)
        evidence = args.evidence_dir
        if evidence is not None:
            evidence.mkdir(parents=True, exist_ok=True)
            env.update(
                KLIP_WORKBENCH_SHELL_EVIDENCE=str(evidence / "workbench-pty"),
                KLIP_WORKBENCH_EVIDENCE=str(evidence / "workbench-transport"),
                KLIPIPE_COMPLETION_PTY_EVIDENCE=str(evidence / "completion-pty"),
                KLIP_COMPLETION_EVIDENCE=str(evidence / "completion-protocol"),
            )
        klip = str(Path(sysconfig.get_path("scripts")) / "klip")
        commands = (
            ("dependency_integrity", [sys.executable, "-m", "pip", "check"]),
            ("installed_help", [klip, "--help"]),
            ("installed_version", [klip, "--version"]),
            ("unit_suite", [sys.executable, "-m", "tests.integration.qualification_recorder", "--suite-child"]),
        )
        for name, command in commands:
            log_file = evidence / (name + ".log") if evidence is not None else None
            result, output = run_check(name, command, repo, env, args.timeout_seconds, log_file=log_file)
            if name == "installed_version" and result["status"] == "pass":
                if output != f"klip {package['version']}\n".encode("utf-8"):
                    result.update(status="fail", reason="installed version disagrees with package metadata")
            if name == "unit_suite" and result["status"] in ("pass", "fail"):
                try:
                    result["tests"] = json.loads(output)
                except ValueError:
                    result.update(status="fail", reason="no structured test result")
            checks.append(result)
    return checks


def is_qualified(runtime, checks):
    if (
        runtime["classification"] != "native"
        or not REQUIRED_CHECKS <= {check["name"] for check in checks}
        or any(check["status"] != "pass" for check in checks)
    ):
        return False
    tests = next((check.get("tests") for check in checks if check["name"] == "unit_suite"), None)
    return (
        isinstance(tests, dict) and type(tests.get("ran")) is int and tests["ran"] > 0
        and all(tests.get(key) == [] for key in (
            "failures", "errors", "expected_failures", "unexpected_successes", "skipped",
        ))
    )


def parse_args(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd(), help="clean checkout at the exact tested revision")
    parser.add_argument("--revision", required=True, help="exact full Git commit")
    parser.add_argument("--release", required=True, help="release or candidate label, for example v0.3.0-candidate")
    parser.add_argument("--mode", required=True, choices=("wheel", "sdist", "source", "editable"))
    parser.add_argument("--artifact", type=Path, help="path to the tested wheel or sdist")
    parser.add_argument("--sha256", help="expected SHA-256 from the build record")
    parser.add_argument("--target-architecture", choices=(*ARCHITECTURES, "other"))
    parser.add_argument("--provenance", choices=EXECUTION, default="unspecified")
    parser.add_argument("--timeout-seconds", type=int, default=600, help="per-check timeout")
    parser.add_argument("--skip", help="reason an unavailable row was not executed")
    parser.add_argument("--evidence-dir", type=Path, help="retain detailed check logs and synthetic receipts")
    args = parser.parse_args(argv)
    if args.evidence_dir is not None:
        args.evidence_dir = args.evidence_dir.resolve()
    if not SHA1.fullmatch(args.revision):
        parser.error("--revision must be a full lowercase Git commit")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,79}", args.release):
        parser.error("--release must be a short public version or candidate label")
    if args.sha256 and not SHA256.fullmatch(args.sha256):
        parser.error("--sha256 must be a lowercase SHA-256")
    if (args.artifact is None) != (args.sha256 is None):
        parser.error("--artifact and --sha256 must be supplied together")
    if args.mode in ("wheel", "sdist"):
        if args.artifact is None and args.skip is None:
            parser.error("artifact evidence is required for a wheel or sdist check")
    elif args.artifact is not None:
        parser.error("artifact evidence applies only to wheels and sdists")
    if EXECUTION[args.provenance] != "uncertain" and args.target_architecture is None:
        parser.error("--target-architecture is required for explicit execution provenance")
    if args.skip is not None and not (1 <= len(args.skip) <= 256 and args.skip.isprintable()):
        parser.error("--skip requires a printable public reason of at most 256 characters")
    if args.timeout_seconds < 1:
        parser.error("--timeout-seconds must be positive")
    return args


def main(argv=None):
    if (sys.argv[1:] if argv is None else argv) == ["--suite-child"]:
        return suite_child()
    args = parse_args(argv)
    started = utc()
    start = time.monotonic()
    try:
        repo = args.repo.resolve(strict=True)
        actual = git(repo, "rev-parse", "--verify", "HEAD")
        dirty = git(repo, "status", "--porcelain", "--untracked-files=normal")
        if actual != args.revision or dirty:
            print("qualification requires a clean checkout at the supplied revision", file=sys.stderr)
            return 2
        artifact = artifact_record(args)
        facts = environment()
        runtime = execution(args.provenance, args.target_architecture, facts["machine"], facts["userspace_bits"])
        package = package_record(repo, artifact, args.mode)
        before = resource.getrusage(resource.RUSAGE_CHILDREN)
        checks = run_checks(repo, package, artifact, args)
        after = resource.getrusage(resource.RUSAGE_CHILDREN)
    except (OSError, subprocess.SubprocessError, UnicodeError):
        print("qualification could not read the checkout, package metadata or artifact", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("qualification interrupted", file=sys.stderr)
        return 130

    peak = after.ru_maxrss
    if facts["os"]["system"] == "Darwin":
        peak /= 1024
    elif facts["os"]["system"] != "Linux":
        peak = None

    row = {
        "schema_version": 1, "revision": actual, "release": args.release,
        "qualified": is_qualified(runtime, checks),
        "started_at": started, "finished_at": utc(), "environment": facts,
        "elapsed_seconds": round(time.monotonic() - start, 6),
        "execution": runtime, "installation_mode": args.mode, "installed_package": package,
        "artifact": artifact, "checks": checks,
        "resources": {
            "child_user_cpu_seconds": round(after.ru_utime - before.ru_utime, 6),
            "child_system_cpu_seconds": round(after.ru_stime - before.ru_stime, 6),
            "largest_completed_child_max_rss_kib": peak if any("seconds" in check for check in checks) else None,
        },
    }
    print(json.dumps(row, sort_keys=True, indent=2))
    statuses = ", ".join(f"{check['name']}={check['status']}" for check in checks)
    print(f"{args.release} {actual[:12]} {runtime['classification']} {args.mode}: {statuses}", file=sys.stderr)
    return 0 if all(check["status"] in ("pass", "skipped") for check in checks) else 1


if __name__ == "__main__":
    sys.exit(main())

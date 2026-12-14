import io
import json
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from .integration import qualification_recorder as recorder

REVISION = "a" * 40
DIGEST = "b" * 64


class QualificationRecorderTests(unittest.TestCase):
    def test_architecture_needs_operator_provenance(self):
        states = (
            ("unspecified", "arm64", "aarch64", 64, "uncertain"),
            ("physical-host", "x86-64", "AMD64", 64, "native"),
            ("hosted-native", "arm64", "arm64", 64, "native"),
            ("physical-host", "armv7", "armv7l", 32, "native"),
            ("physical-host", "armv7", "aarch64", 32, "uncertain"),
            ("hosted-native", "arm64", "aarch64", 32, "uncertain"),
            ("userspace-emulator", "armv7", "armv7l", 32, "emulated"),
            ("system-emulator", "arm64", "aarch64", 64, "emulated"),
        )
        for provenance, target, machine, bits, expected in states:
            with self.subTest(provenance=provenance, machine=machine, bits=bits):
                result = recorder.execution(provenance, target, machine, bits)
                self.assertEqual(result["classification"], expected)

    def test_installed_archive_evidence_omits_private_origin(self):
        for suffix, mode in ((".whl", "wheel"), (".tar.gz", "sdist")):
            raw = json.dumps({
                "url": "https://example.invalid/private/file" + suffix,
                "archive_info": {"hashes": {"sha256": DIGEST}},
            })
            self.assertEqual(recorder.installed_origin(raw), (mode, DIGEST))
        self.assertEqual(recorder.installed_origin('{"dir_info":{"editable":true}}'), ("editable", None))
        self.assertEqual(recorder.installed_origin('{"dir_info":{}}'), ("source", None))
        self.assertEqual(recorder.installed_origin('{"archive_info":{}}'), ("unknown", None))
        self.assertEqual(recorder.installed_origin('null'), ("unknown", None))
        self.assertEqual(recorder.installed_origin('{'), ("unknown", None))

    def test_child_environment_excludes_credentials_and_pythonpath(self):
        with patch.dict("os.environ", {
            "MOONRAKER_API_KEY": "private", "MOONRAKER_ACCESS_TOKEN": "private",
            "PYTHONPATH": "/private", "HOSTNAME": "private", "BASH_ENV": "/private",
        }):
            env = recorder.check_environment("/disposable")
        self.assertEqual(env["HOME"], "/disposable")
        self.assertEqual(env["LC_ALL"], "en_US.UTF-8" if sys.platform == "darwin" else "C.UTF-8")
        self.assertTrue({"MOONRAKER_API_KEY", "MOONRAKER_ACCESS_TOKEN", "PYTHONPATH",
                         "HOSTNAME", "BASH_ENV"}.isdisjoint(env))

    def test_extra_installed_module_invalidates_package_provenance(self):
        with TemporaryDirectory() as directory:
            source, installed = Path(directory, "source"), Path(directory, "installed")
            source.mkdir()
            installed.mkdir()
            for package in (source, installed):
                (package / "__init__.py").write_text("# candidate\n")
            cache = installed / "__pycache__"
            cache.mkdir()
            (cache / "__init__.pyc").write_bytes(b"ignored generated cache")
            expected = {Path("__init__.py")}
            self.assertTrue(recorder.package_matches_checkout(installed, source, expected))
            (installed / "stale.py").write_text("# leftover\n")
            self.assertFalse(recorder.package_matches_checkout(installed, source, expected))

    def test_digest_mismatch_is_not_a_qualified_artifact(self):
        with TemporaryDirectory() as directory:
            artifact = Path(directory, "candidate.whl")
            artifact.write_bytes(b"candidate")
            args = recorder.parse_args(["--revision", REVISION, "--release", "candidate",
                                        "--mode", "wheel", "--artifact", str(artifact), "--sha256", DIGEST])
            evidence = recorder.artifact_record(args)
        self.assertEqual(evidence["bytes"], 9)
        self.assertFalse(evidence["matches_expected_sha256"])
        self.assertNotIn(str(artifact), json.dumps(evidence))
        package = {
            "package_files_match_git_checkout": True, "installed_mode": "wheel",
            "installed_archive_matches_artifact": True, "license_expression": "AGPL-3.0-only",
            "klip_entry_point": "klipipe.cli:main",
        }
        with patch.object(recorder, "run_check") as child:
            result = recorder.run_checks(Path.cwd(), package, evidence, args)
        child.assert_not_called()
        self.assertEqual(result[0]["status"], "fail")

    def test_unavailable_row_is_explicit_and_does_not_run_checks(self):
        with TemporaryDirectory() as directory:
            output, summary = io.StringIO(), io.StringIO()
            with patch.object(recorder, "git", side_effect=(REVISION, "")):
                with patch.object(recorder, "package_record", return_value=None):
                    with redirect_stdout(output), redirect_stderr(summary):
                        result = recorder.main([
                            "--repo", directory, "--revision", REVISION, "--release", "candidate",
                            "--mode", "wheel", "--skip", "No native ARM host available",
                        ])
        self.assertEqual(result, 0)
        row = json.loads(output.getvalue())
        self.assertEqual(row["schema_version"], 1)
        self.assertEqual(row["revision"], REVISION)
        self.assertFalse(row["qualified"])
        self.assertTrue(row["started_at"].endswith("Z"))
        self.assertTrue(row["finished_at"].endswith("Z"))
        self.assertEqual(row["checks"], [{
            "name": "installed_qualification", "status": "skipped", "reason": "No native ARM host available",
        }])
        self.assertIsNone(row["resources"]["largest_completed_child_max_rss_kib"])
        self.assertIn("installed_qualification=skipped", summary.getvalue())
        self.assertNotIn(directory, output.getvalue())

    def test_qualification_requires_native_provenance_and_a_complete_pass(self):
        tests = {"ran": 1, "failures": [], "errors": [], "expected_failures": [],
                 "unexpected_successes": [], "skipped": []}
        preflight = [{"name": name, "status": "pass"} for name in
                     ("dependency_integrity", "installed_help", "installed_version")]
        suite = {"name": "unit_suite", "status": "pass", "tests": tests}
        passing = [*preflight, suite]
        native = recorder.execution("hosted-native", "arm64", "aarch64", 64)
        self.assertTrue(recorder.is_qualified(native, passing))
        for provenance in ("userspace-emulator", "unspecified"):
            with self.subTest(provenance=provenance):
                runtime = recorder.execution(provenance, "arm64", "aarch64", 64)
                self.assertFalse(recorder.is_qualified(runtime, passing))
        mismatch = recorder.execution("hosted-native", "arm64", "armv7l", 32)
        self.assertFalse(recorder.is_qualified(mismatch, passing))
        self.assertFalse(recorder.is_qualified(native, preflight))
        self.assertFalse(recorder.is_qualified(native, [suite]))
        self.assertFalse(recorder.is_qualified(native, []))
        for status in ("skipped", "unavailable", "timeout", "fail"):
            self.assertFalse(recorder.is_qualified(native, [*passing, {"name": "x", "status": status}]))
        for gap in ("skipped", "expected_failures"):
            with self.subTest(gap=gap):
                incomplete = [*preflight, suite | {"tests": tests | {gap: ["test.x"]}}]
                self.assertFalse(recorder.is_qualified(native, incomplete))

    def test_fixed_check_runner_records_exit_and_suppresses_paths(self):
        with TemporaryDirectory() as directory:
            record, output = recorder.run_check(
                "test", [sys.executable, "-c", "raise SystemExit(7)"], Path(directory),
                recorder.check_environment(directory), 5,
            )
        self.assertEqual((record["status"], record["exit_code"], output), ("fail", 7, b""))
        self.assertNotIn(directory, json.dumps(record))

    def test_opt_in_evidence_retains_child_stdout_and_diagnostics(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            log = root / "check.log"
            result, output = recorder.run_check(
                "dependency_integrity",
                [sys.executable, "-c", "import sys; print('stdout'); print('stderr', file=sys.stderr)"],
                root, recorder.check_environment(root), 5, log_file=log,
            )
            self.assertEqual(result["status"], "pass")
            self.assertEqual(output, b"stdout\n")
            self.assertEqual(log.read_bytes(), b"stderr\n")
            self.assertEqual(log.with_suffix(".stdout").read_bytes(), b"stdout\n")

"""Profile selection from local launch parameters only."""

from contextlib import redirect_stderr
from io import StringIO
import os
import unittest
from unittest.mock import patch

from klipipe.cli import main as classic
from klipipe.config import endpoint
from klipipe.workbench._profile_identity import profile_key, valid_profile_key
from klipipe.workbench.launcher import main as phaseglass


class ProfileIdentityTests(unittest.TestCase):
    def test_default_and_stock_local_endpoints_share_one_profile(self):
        for url in (
            endpoint(None, None, None),
            "WS://LOCALHOST:7125/websocket",
            "ws://[0:0:0:0:0:0:0:1]:7125/websocket",
        ):
            with self.subTest(url=url):
                self.assertEqual(profile_key(url), "local")

    def test_effective_host_port_and_path_normalization_uses_no_dns(self):
        with patch("socket.getaddrinfo", side_effect=AssertionError("profile requested DNS")):
            self.assertEqual(profile_key("WSS://UPPER.INVALID:443"), profile_key("wss://upper.invalid/"))
            self.assertEqual(profile_key("ws://[2001:0DB8:0::1]:80/socket"),
                             profile_key("ws://[2001:db8::1]/socket"))
            self.assertEqual(profile_key("wss://bücher.invalid/café"),
                             profile_key("wss://xn--bcher-kva.invalid/caf%C3%A9"))
            key = profile_key(endpoint("SHOCKWAVE.local", None, None))
        self.assertEqual(key, profile_key("ws://shockwave.local:7125/websocket"))
        self.assertRegex(key, r"^endpoint-[a-f0-9]{64}$")
        self.assertNotIn("shockwave", key)

    def test_meaningful_effective_routes_stay_distinct(self):
        urls = (
            "ws://localhost:7125/websocket",
            "ws://localhost:9125/websocket",
            "wss://localhost:7125/websocket",
            "ws://localhost:7125/websocket/",
            "ws://127.0.0.2:7125/websocket",
            "ws://proxy.invalid:7125/Socket",
            "ws://proxy.invalid:7125/socket",
            "ws://proxy.invalid.:7125/socket",
            "ws://proxy.invalid:7125/websocket",
            "ws://proxy.invalid:7125/web%73ocket",
        )
        self.assertEqual(len({profile_key(url) for url in urls}), len(urls))

    def test_explicit_aliases_override_endpoint_in_a_distinct_namespace(self):
        a = "ws://localhost:7125/websocket"
        b = "wss://printer.invalid/another/path"
        self.assertEqual(profile_key(a, "Shockwave"), "named-shockwave")
        self.assertEqual(profile_key(a, "shockwave"), profile_key(b, "SHOCKWAVE"))
        self.assertNotEqual(profile_key(a, "shockwave"), profile_key(a, "vader"))
        self.assertEqual(profile_key(a, "local"), "named-local")
        self.assertNotEqual(profile_key(a, "local"), profile_key(a))
        for key in ("local", "named-valid_name-1", profile_key(b)):
            self.assertTrue(valid_profile_key(key))
        for key in ("../local", "named-INVALID", "named-foo.json", "endpoint-123", "named-\x00"):
            self.assertFalse(valid_profile_key(key))

    def test_profile_name_validation_uses_only_bounded_ascii_names(self):
        for name in ("", "../secrets", "/abs", "two words", ".profile", "-first", "café",
                     "foo.json", "x" * 49, "x\ny", "x\\y"):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "--profile requires"):
                profile_key(endpoint(None, None, None), name)
        for name in ("a", "A" * 48, "Some_Printer-1"):
            self.assertTrue(valid_profile_key(profile_key(endpoint(None, None, None), name)))

    def test_sensitive_components_and_overlong_addresses_get_session_fallback(self):
        for url, secret in (
            ("wss://user:password@printer.invalid", "password"),
            ("wss://printer.invalid/socket?token=private", "private"),
            ("wss://printer.invalid/socket#private", "private"),
            ("wss://printer.invalid/private", "private"),
            ("wss://printer.invalid/%70rivate", "private"),
            ("wss://printer.invalid/a%2Fb", "a%2Fb"),
            ("wss://SeCrEt.invalid/socket", "SeCrEt"),
            ("wss://printer.invalid/" + "x" * 4096, ""),
        ):
            with self.subTest(url=url[:90]):
                self.assertIsNone(profile_key(url, secret=secret))
        with self.assertRaises(ValueError) as diagnostic:
            profile_key(endpoint(None, None, None), "Secret", secret="SECRET")
        self.assertNotIn("SECRET", str(diagnostic.exception))
        self.assertNotIn("Secret", str(diagnostic.exception))


class ProfileLauncherTests(unittest.TestCase):
    def test_all_launch_paths_pass_alias_to_the_application(self):
        for entry in ("phaseglass", "-pg", "--pg"):
            for alias in ("shockwave", "vader"):
                options = ["--host", "localhost:7125", "--profile", alias]
                with (self.subTest(entry=entry, alias=alias),
                      patch.dict(os.environ, {}, clear=True),
                      patch("klipipe.workbench.app.run", return_value=0) as run):
                    if entry == "phaseglass":
                        result = phaseglass(options)
                    else:
                        with patch("sys.argv", ["klip", entry, *options]):
                            result = classic()
                    self.assertEqual(result, 0)
                    self.assertEqual(run.call_args.args, ("ws://localhost:7125/websocket",))
                    self.assertEqual(run.call_args.kwargs["profile_key"], f"named-{alias}")

    def test_default_and_bracketed_inline_ipv6_port(self):
        for options, url in (
            ([], "ws://127.0.0.1:7125/websocket"),
            (["--host", "[::1]:7125"], "ws://[::1]:7125/websocket"),
            (["--host", "::1", "--port", "7125"], "ws://[::1]:7125/websocket"),
        ):
            with (self.subTest(options=options),
                  patch.dict(os.environ, {}, clear=True),
                  patch("klipipe.workbench.app.run", return_value=0) as run):
                self.assertEqual(phaseglass(options), 0)
                self.assertEqual(run.call_args.args, (url,))
                self.assertEqual(run.call_args.kwargs["profile_key"], "local")

    def test_invalid_identity_or_transport_options_do_not_acquire_terminal(self):
        secret = "SYNTHETIC_CREDENTIAL"
        for options, diagnostic in (
            (["--host", "localhost:7125", "--port", "7125"], "cannot be combined"),
            (["--host", "localhost:0"], "must be between"),
            (["--profile", "../traversal"], "--profile requires"),
            (["--profile", secret], "--profile requires"),
            (["--url", f"wss://user:{secret}@printer.invalid"], "without credentials"),
            (["--url", f"wss://printer.invalid?token={secret}"], "without credentials"),
            (["--host", "printer.invalid:7125", "--profile", "valid"], "use wss://"),
        ):
            output = StringIO()
            with (self.subTest(diagnostic=diagnostic),
                  patch.dict(os.environ, {"MOONRAKER_API_KEY": secret}, clear=True),
                  patch("klipipe.workbench.app.run") as run, redirect_stderr(output),
                  self.assertRaises(SystemExit) as exited):
                phaseglass(options)
            self.assertEqual(exited.exception.code, 2)
            self.assertIn(diagnostic, output.getvalue())
            self.assertNotIn(secret, output.getvalue())
            run.assert_not_called()

    def test_session_fallback_preserves_credential_validation_and_effective_url(self):
        secret = "SYNTHETIC_CREDENTIAL"
        url = f"wss://proxy.invalid/{secret}"
        with (patch.dict(os.environ, {"MOONRAKER_ACCESS_TOKEN": secret}, clear=True),
              patch("klipipe.workbench.app.run", return_value=0) as run):
            self.assertEqual(phaseglass(["--url", url]), 0)
        self.assertEqual(run.call_args.args, (url,))
        self.assertIsNone(run.call_args.kwargs["profile_key"])
        self.assertEqual(run.call_args.kwargs["profile_secret"], secret)

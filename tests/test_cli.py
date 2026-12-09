import asyncio
import errno
import json
import os
import pty
import shutil
import signal
import ssl
import subprocess
import sys
import tempfile
import unittest
from contextlib import asynccontextmanager
from http import HTTPStatus
from importlib.metadata import version
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from klipipe.cli import InteractiveInput

from .mock_moonraker import moonraker, notify, receive, reject, respond


class CliTests(unittest.IsolatedAsyncioTestCase):
    @asynccontextmanager
    async def process(self, shell, *args, stdin=asyncio.subprocess.PIPE,
                      stdout=asyncio.subprocess.PIPE, env=None):
        environment = os.environ.copy()
        for key in ("MOONRAKER_API_KEY", "MOONRAKER_ACCESS_TOKEN", "BASH_ENV", "PYTHONPATH"):
            environment.pop(key, None)
        environment["PATH"] = f"{Path(sys.executable).parent}{os.pathsep}{environment['PATH']}"
        environment.update(env or {})
        process = await asyncio.create_subprocess_exec(
            "bash", "-c", shell, "klip-test", *args, stdin=stdin,
            stdout=stdout, stderr=asyncio.subprocess.PIPE, env=environment,
        )
        try:
            yield process
        finally:
            if process.returncode is None:
                process.kill()
                await process.communicate()

    async def invoke(self, *args, shell='exec klip "$@"', data=None, env=None,
                     stdout=asyncio.subprocess.PIPE):
        async with self.process(shell, *args, env=env, stdout=stdout) as process:
            out, err = await asyncio.wait_for(process.communicate(data), 5)
        return process.returncode, (out or b"").decode(), err.decode()

    async def test_installed_help_version_and_usage(self):
        code, out, err = await self.invoke("--help")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("--interactive", out)
        self.assertEqual(await self.invoke("--version"), (0, f"klip {version('klipipe')}\n", ""))
        for args in (
            (), ("--timeout", "inf", "STATUS"), ("--connect-timeout", "0", "STATUS"),
            ("--follow", "STATUS"), ("--interactive", "--follow"),
            ("--host", "127.0.0.1", "--url", "ws://127.0.0.1"),
            ("--url", "ws://user:hide-me@localhost/websocket", "STATUS"),
        ):
            with self.subTest(args=args):
                code, out, err = await self.invoke(*args, data=b"")
                self.assertEqual((code, out), (2, ""))
                self.assertIn("error:", err)
                self.assertNotIn("hide-me", err)

    async def test_multiple_positional_arguments_never_submit(self):
        connected = []

        async def handler(socket):
            connected.append(True)

        async with moonraker(handler) as url:
            code, out, err = await self.invoke("--url", url, "STATUS", "GET_POSITION")
        self.assertEqual((code, out, connected), (2, "", []))
        self.assertIn("quote one complete G-code script", err)

    async def test_closed_stdin_is_checked_before_opening_a_connection(self):
        seen = []

        async def handler(socket):
            request = await receive(socket)
            seen.append(request["method"])
            result = {"websocket_id": 1} if request["method"] == "server.websocket.id" else "ok"
            await respond(socket, request, result)

        shell = 'exec klip "$@" <&-'
        async with moonraker(handler) as url:
            for args in ([], ["--interactive"]):
                with self.subTest(args=args):
                    result = await self.invoke("--url", url, *args, shell=shell)
                    self.assertEqual(result, (1, "", "klip: stdin is closed\n"))
                    self.assertEqual(seen, [])
            self.assertEqual(await self.invoke("--url", url, "STATUS", shell=shell), (0, "", ""))
            code, _, err = await self.invoke("--url", url, "--follow", shell=shell)
        self.assertEqual(code, 3)
        self.assertIn("peer closed the WebSocket", err)
        self.assertEqual(seen, ["printer.gcode.script", "server.websocket.id"])

    async def test_interactive_null_input_when_selector_refuses_registration(self):
        refused = OSError(errno.EINVAL, os.strerror(errno.EINVAL))
        loop = asyncio.get_running_loop()
        for mode in ("rb", "wb"):
            with self.subTest(mode=mode), open(os.devnull, mode) as stdin:
                with patch("sys.stdin", stdin), patch.object(loop, "add_reader", side_effect=refused):
                    source = InteractiveInput()
                    if mode == "rb":
                        self.assertEqual(await source._read(None, None), b"")
                    else:
                        with self.assertRaises(OSError) as error:
                            await source._read(None, None)
                        self.assertEqual(error.exception.errno, errno.EBADF)

    async def test_interactive_selector_einval_for_pipe_propagates(self):
        refused = OSError(errno.EINVAL, os.strerror(errno.EINVAL))
        fd, writer = os.pipe()
        os.close(writer)
        with os.fdopen(fd, "rb") as stdin, patch("sys.stdin", stdin):
            source = InteractiveInput()
            loop = asyncio.get_running_loop()
            with patch.object(loop, "add_reader", side_effect=refused), self.assertRaises(OSError) as error:
                await source._read(None, None)
        self.assertIs(error.exception, refused)

    async def test_invalid_utf8_in_one_shot_input_is_rejected_before_connect(self):
        connected = []

        async def handler(socket):
            connected.append(True)
            await respond(socket, await receive(socket))

        async with moonraker(handler) as url:
            for args, data in (([], b"STATUS\nBAD \xff\n"), ([b"STATUS \xff"], None)):
                with self.subTest(args=args):
                    result = await self.invoke("--url", url, *args, data=data)
                    self.assertEqual(result, (1, "", "klip: G-code input is not valid UTF-8\n"))
        self.assertEqual(connected, [])

    async def test_interactive_stops_at_first_invalid_utf8_line(self):
        scripts = []

        async def handler(socket):
            await respond(socket, await receive(socket), {"websocket_id": 1})
            async for frame in socket:
                request = json.loads(frame)
                scripts.append(request["params"]["script"])
                await respond(socket, request)

        data = "RESPOND MSG=é\n".encode() + b"BAD \xff\nSTATUS\n"
        async with moonraker(handler) as url:
            result = await self.invoke("--url", url, "--interactive", data=data)
        self.assertEqual(result, (1, "", "klip: interactive input is not valid UTF-8\n"))
        self.assertEqual(scripts, ["RESPOND MSG=é"])

    async def test_argument_host_and_stdout_through_tee(self):
        seen = []

        async def handler(socket):
            request = await receive(socket)
            seen.append((socket.request.path, request["params"]["script"]))
            await notify(socket, "// position")
            await respond(socket, request)
            await notify(socket, "// outside the capture window")

        with tempfile.TemporaryDirectory() as directory:
            logfile = Path(directory, "position.log")
            async with moonraker(handler) as url:
                port = str(urlsplit(url).port)
                code, out, err = await self.invoke(
                    port, str(logfile),
                    shell='set -o pipefail; klip --host localhost --port "$1" "GET_POSITION" | tee "$2"',
                )
            self.assertEqual(logfile.read_text(), "// position\n")
        self.assertEqual((code, out, err), (0, "// position\n", ""))
        self.assertEqual(seen, [("/websocket", "GET_POSITION")])

    async def test_echo_pipe_and_multiline_file_redirection(self):
        seen = []

        async def handler(socket):
            request = await receive(socket)
            seen.append(request["params"]["script"])
            await respond(socket, request)

        script = "; sample diagnostics\nGET_POSITION\n\nQUERY_ENDSTOPS\n"
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory, "diagnostics.gcode")
            source.write_text(script)
            async with moonraker(handler) as url:
                self.assertEqual(await self.invoke(
                    url, shell='set -o pipefail; echo "QUERY_ENDSTOPS" | klip --url "$1"',
                ), (0, "", ""))
                self.assertEqual(await self.invoke(
                    url, str(source), shell='exec klip --url "$1" < "$2"',
                ), (0, "", ""))
        self.assertEqual(seen, ["QUERY_ENDSTOPS\n", script])

    async def test_json_keeps_all_broadcasts_independent_of_the_rpc(self):
        async def handler(socket):
            request = await receive(socket)
            await notify(socket, "!! error from another client")
            await respond(socket, {"id": 55}, result="ok")
            await notify(socket, "// output\nsecond line")
            await respond(socket, request)
            await notify(socket, "later output")

        async with moonraker(handler) as url:
            code, out, err = await self.invoke("--url", url, "--json", "GET_POSITION")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual([json.loads(line) for line in out.splitlines()], [
            {"type": "console", "scope": "broadcast", "text": "!! error from another client"},
            {"type": "console", "scope": "broadcast", "text": "// output\nsecond line"},
            {"type": "result", "request_id": 1, "outcome": "completed"},
        ])

    async def test_unrelated_frames_preserve_outstanding_request(self):
        async def handler(socket):
            request = await receive(socket)
            await socket.send('{"jsonrpc":"2.0","method":"notify_status_update","params":[NaN,Infinity,-Infinity]}')
            await socket.send(json.dumps({
                "jsonrpc": "2.0", "id": request["id"], "method": "agent.status",
            }))
            await socket.send('{"jsonrpc":"2.0","id":null,"error":{"code":-32700,"message":"Parse error"}}')
            await notify(socket, "// real broadcast")
            await respond(socket, request)

        async with moonraker(handler) as url:
            code, out, err = await self.invoke("--url", url, "--json", "STATUS")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual([json.loads(line) for line in out.splitlines()], [
            {"type": "console", "scope": "broadcast", "text": "// real broadcast"},
            {"type": "result", "request_id": 1, "outcome": "completed"},
        ])

    async def test_rpc_error_is_on_stderr_and_json_failure_is_correlated(self):
        async def handler(socket):
            request = await receive(socket)
            await notify(socket, "// console stays on stdout")
            await reject(socket, request, 400, "Must home axis first")

        async with moonraker(handler) as url:
            code, out, err = await self.invoke("--url", url, "STATUS")
            self.assertEqual((code, out), (5, "// console stays on stdout\n"))
            self.assertIn("400: Must home axis first", err)
            code, out, err = await self.invoke("--json", "--url", url, "STATUS")
        self.assertEqual(code, 5)
        self.assertIn("400: Must home axis first", err)
        self.assertEqual(json.loads(out.splitlines()[-1]), {
            "type": "result", "request_id": 1, "outcome": "failed",
            "rpc_code": 400, "message": "Must home axis first",
        })

    async def test_moonraker_to_klipper_failures_preserve_outcome(self):
        for message, expected in (
            ("Klippy Host not connected", (5, "failed")),
            ("Klippy Disconnected", (6, "unknown")),
            ("Klippy Write Request Error", (6, "unknown")),
        ):
            async def handler(socket):
                await reject(socket, await receive(socket), 503, message)

            with self.subTest(message=message):
                async with moonraker(handler) as url:
                    code, out, err = await self.invoke("--json", "--url", url, "STATUS")
                event = json.loads(out)
                self.assertEqual((code, event["outcome"]), expected)
                self.assertEqual(event["message"], message)
                self.assertEqual(event["rpc_code"], 503)
                self.assertEqual(event.get("dispatch"), "rejected" if code == 5 else None)
                self.assertIn(message, err)

    async def test_auth_headers_and_redaction(self):
        secret = "secret-for-mock-test"
        for env, header, value in (
            ({"MOONRAKER_API_KEY": secret}, "X-Api-Key", secret),
            ({"MOONRAKER_ACCESS_TOKEN": secret}, "Authorization", f"Bearer {secret}"),
        ):
            seen = []

            async def handler(socket):
                seen.append(socket.request.headers.get(header))
                request = await receive(socket)
                await notify(socket, f"echo {secret}")
                await reject(socket, request, 400, f"error {secret}")

            with self.subTest(header=header):
                async with moonraker(handler) as url:
                    code, out, err = await self.invoke("--json", "--url", url, "STATUS", env=env)
                self.assertEqual((code, seen), (5, [value]))
                self.assertNotIn(secret, out + err)
                self.assertEqual(json.loads(out.splitlines()[0]), {
                    "type": "console", "scope": "broadcast", "text": "echo [redacted]",
                    "redacted": True,
                })
                self.assertIn("[redacted]", err)

    async def test_plain_output_discloses_masked_console_text_once(self):
        async def handler(socket):
            request = await receive(socket)
            await notify(socket, "untouched")
            await notify(socket, "STATE ready")
            await notify(socket, "STATE active")
            await respond(socket, request)

        async with moonraker(handler) as url:
            code, out, err = await self.invoke(
                "--url", url, "STATUS", env={"MOONRAKER_API_KEY": "STATE"},
            )
        self.assertEqual((code, out), (0, "untouched\n[redacted] ready\n[redacted] active\n"))
        self.assertEqual(err.count("console text matched"), 1)
        self.assertNotIn("STATE", err)

    async def test_remote_cleartext_credentials_require_explicit_opt_in(self):
        seen = []

        async def handler(socket):
            seen.append(socket.request.headers.get("X-Api-Key"))
            await respond(socket, await receive(socket))

        async with moonraker(handler) as url:
            # A hostname is conservatively treated as remote, even when it resolves locally.
            url = url.replace("127.0.0.1", "localhost")
            env = {"MOONRAKER_API_KEY": "mock-key"}
            code, out, err = await self.invoke("--url", url, "STATUS", env=env)
            self.assertEqual((code, out, seen), (2, "", []))
            self.assertIn("use wss:// for credentials", err)
            code, out, err = await self.invoke("--url", url, "--allow-insecure-auth", "STATUS", env=env)
        self.assertEqual((code, out, seen), (0, "", ["mock-key"]))
        self.assertIn("sending Moonraker credentials over an unencrypted connection", err)
        self.assertNotIn("mock-key", err)

    async def test_unencodable_console_text_preserves_rpc_completion(self):
        async def handler(socket):
            request = await receive(socket)
            await notify(socket, "temperature 20°")
            await notify(socket, "unpaired surrogate: \ud800")
            await respond(socket, request)

        async with moonraker(handler) as url:
            env = {"PYTHONIOENCODING": "ascii"}
            code, out, err = await self.invoke("--url", url, "STATUS", env=env)
            self.assertEqual((code, out, err), (0, "temperature 20\\xb0\nunpaired surrogate: \\ud800\n", ""))
            code, out, err = await self.invoke("--url", url, "--json", "STATUS", env=env)
        self.assertEqual((code, err), (0, ""))
        events = [json.loads(line) for line in out.splitlines()]
        self.assertEqual(events[0]["text"], "temperature 20°")
        self.assertEqual(events[1]["text"], "unpaired surrogate: \ud800")
        self.assertEqual(events[2]["outcome"], "completed")

    async def test_http_auth_failure(self):
        async def handler(socket):
            self.fail("unauthorized handshake reached the WebSocket")

        def process_request(connection, request):
            return connection.respond(HTTPStatus.UNAUTHORIZED, "secret-detail-from-upgrade")

        async with moonraker(handler, process_request=process_request) as url:
            code, out, err = await self.invoke("--url", url, "STATUS")
        self.assertEqual((code, out), (4, ""))
        self.assertIn("HTTP 401", err)
        self.assertNotIn("secret-detail", err)

    async def test_auth_rejection_after_successful_upgrade(self):
        methods = []

        async def handler(socket):
            request = await receive(socket)
            methods.append(request["method"])
            await reject(socket, request, -32602, "Unauthorized")

        async with moonraker(handler) as url:
            for mode in ("--follow", "--interactive", "STATUS"):
                with self.subTest(mode=mode):
                    code, out, err = await self.invoke("--url", url, mode)
                    self.assertEqual((code, out), (4, ""))
                    self.assertIn("Unauthorized", err)
        self.assertEqual(methods, ["server.websocket.id", "server.websocket.id", "printer.gcode.script"])

    async def test_upgrade_redirect_cannot_forward_auth_or_gcode(self):
        attempts = []

        async def target(socket):
            attempts.append(socket.request)

        def redirect(connection, request):
            attempts.append(request.path)
            response = connection.respond(HTTPStatus.FOUND, "redirect")
            response.headers["Location"] = destination
            return response

        async with moonraker(target) as destination:
            async with moonraker(target, process_request=redirect) as url:
                code, out, err = await self.invoke(
                    "--url", url, "STATUS", env={"MOONRAKER_API_KEY": "mock-secret"},
                )
        self.assertEqual((code, out, attempts), (3, "", ["/websocket"]))
        self.assertIn("HTTP 302", err)

    async def test_connection_failure_and_handshake_timeout(self):
        async def stall(reader, writer):
            try:
                await reader.read()
            finally:
                writer.close()
                await writer.wait_closed()

        server = await asyncio.start_server(stall, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        async with server:
            code, out, err = await self.invoke("--port", str(port), "--connect-timeout", ".25", "STATUS")
        self.assertEqual((code, out), (3, ""))
        self.assertIn("connection timed out", err)
        async def close_before_upgrade(reader, writer):
            try:
                await reader.readuntil(b"\r\n\r\n")
            finally:
                writer.close()
                await writer.wait_closed()

        server = await asyncio.start_server(close_before_upgrade, "127.0.0.1", 0)
        async with server:
            port = server.sockets[0].getsockname()[1]
            code, out, err = await self.invoke("--port", str(port), "STATUS")
        self.assertEqual((code, out), (3, ""))
        self.assertIn("could not open", err)

    @unittest.skipUnless(shutil.which("openssl"), "OpenSSL CLI required for the local TLS fixture")
    async def test_wss_trust_and_custom_path(self):
        seen = []

        async def handler(socket):
            request = await receive(socket)
            seen.append((socket.request.path, request["params"]["script"]))
            await respond(socket, request)

        with tempfile.TemporaryDirectory() as directory:
            cert = Path(directory, "cert.pem")
            key = Path(directory, "key.pem")
            config = Path(directory, "openssl.cnf")
            config.write_text(
                "[req]\nprompt=no\ndistinguished_name=dn\nx509_extensions=extensions\n"
                "[dn]\nCN=127.0.0.1\n[extensions]\nsubjectAltName=IP:127.0.0.1\n"
            )
            await asyncio.to_thread(
                subprocess.run,
                ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                 "-config", str(config), "-keyout", str(key), "-out", str(cert)],
                check=True, capture_output=True, timeout=10,
            )
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(cert, key)
            async with moonraker(handler, ssl=context) as url:
                url = url.replace("ws:", "wss:", 1).replace("/websocket", "/printer/websocket")
                # Avoid asyncio's debug traceback for the deliberately rejected handshake.
                loop = asyncio.get_running_loop()
                debug = loop.get_debug()
                loop.set_debug(False)
                try:
                    code, out, err = await self.invoke("--url", url, "STATUS")
                finally:
                    loop.set_debug(debug)
                self.assertEqual((code, out), (3, ""))
                self.assertIn("could not open", err)
                self.assertEqual(await self.invoke(
                    "--url", url, "STATUS", env={"SSL_CERT_FILE": str(cert)},
                ), (0, "", ""))
        self.assertEqual(seen, [("/printer/websocket", "STATUS")])

    async def test_timeout_and_disconnect_during_execution_are_unknown_without_replay(self):
        for disconnect in (False, True):
            seen = []

            async def handler(socket):
                request = await receive(socket)
                seen.append(request["params"]["script"])
                if disconnect:
                    await socket.close()
                else:
                    await socket.wait_closed()

            with self.subTest(disconnect=disconnect):
                async with moonraker(handler) as url:
                    code, out, err = await self.invoke(
                        "--url", url, "--json", "--timeout", ".25", "GET_POSITION",
                    )
                self.assertEqual((code, seen), (6, ["GET_POSITION"]))
                self.assertEqual(json.loads(out)["outcome"], "unknown")
                self.assertIn("execution outcome unknown", err)
                self.assertIn("closed the WebSocket" if disconnect else "timed out", err)

    async def test_malformed_messages_after_send_are_unknown(self):
        for payload in (
            "bad json",
            b'{"jsonrpc":"2.0","id":1,"result":"ok"}',
            '{"jsonrpc":"2.0","id":true,"result":"ok"}',
            '{"jsonrpc":"2.0","id":1,"id":2,"result":"ok"}',
            '{"jsonrpc":"2.0","id":1,"error":{"code":400},"result":"ok"}',
            '{"jsonrpc":"2.0","id":1,"result":"unexpected"}',
            '{"jsonrpc":"2.0","method":"notify_gcode_response","params":[1]}',
        ):
            async def handler(socket):
                await receive(socket)
                await socket.send(payload)

            with self.subTest(payload=payload):
                async with moonraker(handler) as url:
                    code, out, err = await self.invoke("--url", url, "STATUS")
                self.assertEqual((code, out), (6, ""))
                self.assertIn("execution outcome unknown", err)
                self.assertNotIn("Traceback", err)

    async def test_oversized_incoming_message_reports_local_limit(self):
        async def handler(socket):
            await receive(socket)
            await notify(socket, "x" * (2**20 + 1))
            await socket.wait_closed()

        async with moonraker(handler) as url:
            code, out, err = await self.invoke("--url", url, "--json", "STATUS")
        self.assertEqual(code, 6)
        self.assertEqual(json.loads(out)["outcome"], "unknown")
        self.assertIn("incoming Moonraker WebSocket message exceeded 1048576 bytes", err)

    async def test_peer_close_1009_is_not_the_local_receive_limit(self):
        async def handler(socket):
            await receive(socket)
            await socket.close(1009, "untrusted close reason")

        async with moonraker(handler) as url:
            code, out, err = await self.invoke("--url", url, "STATUS")
        self.assertEqual((code, out), (6, ""))
        self.assertIn("closed the WebSocket", err)
        self.assertNotIn("untrusted close reason", err)

    async def test_follow_receives_broadcast_and_sigint_closes_socket(self):
        seen = []

        async def handler(socket):
            request = await receive(socket)
            seen.append(request["method"])
            await respond(socket, request, {"websocket_id": 1})
            await notify(socket, "// live")
            await socket.wait_closed()
            seen.append(socket.close_code)

        async with moonraker(handler) as url:
            async with self.process('exec klip "$@"', "--url", url, "--follow") as process:
                self.assertEqual(await asyncio.wait_for(process.stdout.readline(), 5), b"// live\n")
                process.send_signal(signal.SIGINT)
                out, err = await asyncio.wait_for(process.communicate(), 5)
        self.assertEqual((process.returncode, out, err), (130, b"", b""))
        self.assertEqual(seen, ["server.websocket.id", 1000])

    async def test_follow_reports_disconnect(self):
        async def handler(socket):
            await respond(socket, await receive(socket), {"websocket_id": 1})

        async with moonraker(handler) as url:
            code, out, err = await self.invoke("--url", url, "--follow")
        self.assertEqual((code, out), (3, ""))
        self.assertIn("closed the WebSocket", err)

    async def test_signals_during_execution_close_without_replay(self):
        for signum in (signal.SIGINT, signal.SIGTERM):
            arrived = asyncio.Event()
            seen = []

            async def handler(socket):
                seen.append((await receive(socket))["params"]["script"])
                arrived.set()
                await socket.wait_closed()
                seen.append(socket.close_code)

            with self.subTest(signal=signum):
                async with moonraker(handler) as url:
                    async with self.process('exec klip "$@"', "--url", url, "--json", "STATUS") as process:
                        await asyncio.wait_for(arrived.wait(), 5)
                        process.send_signal(signum)
                        out, err = await asyncio.wait_for(process.communicate(), 5)
                self.assertEqual((process.returncode, seen), (128 + signum, ["STATUS", 1000]))
                self.assertEqual(json.loads(out)["outcome"], "unknown")
                self.assertIn(b"execution outcome unknown", err)

    async def test_interactive_pipe_stops_after_confirmed_error(self):
        seen = []

        async def handler(socket):
            await respond(socket, await receive(socket), {"websocket_id": 1})
            request = await receive(socket)
            seen.append(request["params"]["script"])
            await reject(socket, request, 400, "command failed")
            async for message in socket:
                seen.append(json.loads(message)["params"]["script"])

        async with moonraker(handler) as url:
            code, out, err = await self.invoke(
                "--url", url, "--interactive", data=b"STATUS\r\n\nGET_POSITION",
            )
        self.assertEqual((code, out, seen), (5, "", ["STATUS"]))
        self.assertIn("command failed", err)

    async def test_interactive_pipe_serializes_successful_lines(self):
        seen = []

        async def handler(socket):
            await respond(socket, await receive(socket), {"websocket_id": 1})
            for _ in range(2):
                request = await receive(socket)
                seen.append(request["params"]["script"])
                await respond(socket, request)
            await socket.wait_closed()

        async with moonraker(handler) as url:
            result = await self.invoke(
                "--url", url, "--interactive", data=b"STATUS\r\n\nGET_POSITION",
            )
        self.assertEqual(result, (0, "", ""))
        self.assertEqual(seen, ["STATUS", "GET_POSITION"])

    async def test_interactive_stops_on_unknown_with_more_input_buffered(self):
        seen = []

        async def handler(socket):
            await respond(socket, await receive(socket), {"websocket_id": 1})
            seen.append((await receive(socket))["params"]["script"])
            await socket.close()

        async with moonraker(handler) as url:
            code, _, err = await self.invoke(
                "--url", url, "--interactive", data=b"STATUS\nGET_POSITION\n",
            )
        self.assertEqual((code, seen), (6, ["STATUS"]))
        self.assertIn("execution outcome unknown", err)

    async def test_interactive_tty_with_redirects_keeps_streams_plain_and_recovers(self):
        seen = []

        async def handler(socket):
            await respond(socket, await receive(socket), {"websocket_id": 1})
            await notify(socket, "// idle output")
            request = await receive(socket)
            seen.append(request["params"]["script"])
            await reject(socket, request, 400, "command failed")
            request = await receive(socket)
            seen.append(request["params"]["script"])
            await notify(socket, "// position")
            await respond(socket, request)
            await socket.wait_closed()

        master, slave = pty.openpty()
        try:
            async with moonraker(handler) as url:
                async with self.process('exec klip "$@"', "--url", url, "--interactive", stdin=slave) as process:
                    self.assertEqual(await asyncio.wait_for(process.stdout.readline(), 5), b"// idle output\n")
                    os.write(master, b"STATUS\n")
                    self.assertIn(b"command failed", await asyncio.wait_for(process.stderr.readline(), 5))
                    os.write(master, b"GET_POSITION\n")
                    self.assertEqual(await asyncio.wait_for(process.stdout.readline(), 5), b"// position\n")
                    os.write(master, b"\x04")
                    out, err = await asyncio.wait_for(process.communicate(), 5)
        finally:
            os.close(master)
            os.close(slave)
        self.assertEqual((process.returncode, out, err, seen), (5, b"", b"", ["STATUS", "GET_POSITION"]))

    async def test_idle_interactive_disconnect_terminates_with_stdin_open(self):
        async def handler(socket):
            await respond(socket, await receive(socket), {"websocket_id": 1})

        async with moonraker(handler) as url:
            async with self.process('exec klip "$@"', "--url", url, "--interactive") as process:
                await asyncio.wait_for(process.wait(), 5)
                err = await asyncio.wait_for(process.stderr.read(), 5)
        self.assertEqual(process.returncode, 3)
        self.assertIn(b"closed the WebSocket", err)

    @staticmethod
    @asynccontextmanager
    async def closed_stdout():
        read_fd, write_fd = os.pipe()
        os.close(read_fd)
        try:
            yield write_fd
        finally:
            os.close(write_fd)

    async def test_closed_stdout_keeps_inflight_rpc_outcome(self):
        for outcome, expected, diagnostic in (
            ("completed", 1, "execution completed, but stdout closed"),
            ("failed", 5, "Moonraker RPC 400: definitive error"),
            ("unknown", 6, "execution outcome unknown: Moonraker RPC timed out"),
            ("result only", 1, "execution completed, but stdout closed"),
        ):
            seen = []

            async def handler(socket):
                request = await receive(socket)
                seen.append(request["params"]["script"])
                if outcome != "result only":
                    await notify(socket, "// position")
                if outcome in ("completed", "result only"):
                    await respond(socket, request)
                elif outcome == "failed":
                    await reject(socket, request, 400, "definitive error")
                async for message in socket:
                    seen.append(json.loads(message)["params"]["script"])

            args = ["--timeout", ".4"] if outcome == "unknown" else []
            with self.subTest(outcome=outcome):
                async with self.closed_stdout() as stdout, moonraker(handler) as url:
                    code, out, err = await self.invoke(
                        "--url", url, "--json", *args, "GET_POSITION", stdout=stdout,
                    )
                self.assertEqual((code, out, seen), (expected, "", ["GET_POSITION"]))
                self.assertIn(diagnostic, err)
                self.assertIn("stdout closed", err)
                self.assertNotIn("Traceback", err)

    async def test_follow_exits_on_closed_stdout_without_waiting_for_disconnect(self):
        async def handler(socket):
            await respond(socket, await receive(socket), {"websocket_id": 1})
            await notify(socket, "// position")
            await socket.wait_closed()

        async with self.closed_stdout() as stdout, moonraker(handler) as url:
            result = await self.invoke("--url", url, "--follow", stdout=stdout)
        self.assertEqual(result, (1, "", "klip: stdout closed; output may be incomplete\n"))

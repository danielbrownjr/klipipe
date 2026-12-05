# Klipipe 0.1.0 prototype qualification

**Result.** The installed prototype passed software qualification against a loopback Moonraker mock. The implementation and test source is commit `41c2183`. Qualification ran on Linux x86-64 with Bash 5.3.9, websockets 16.0, and OpenSSL CLI 3.5.5 for the temporary certificate fixture.

## Results

| Evidence | Target and configuration | Result |
| --- | --- | --- |
| Host tests and simulation | CPython 3.10.22, installed wheel | PASS · 26 of 26 |
| Host tests and simulation | CPython 3.11.18, installed wheel | PASS · 26 of 26 |
| Host tests and simulation | CPython 3.12.16, installed wheel | PASS · 26 of 26 |
| Host tests and simulation | CPython 3.13.18, installed wheel | PASS · 26 of 26 |
| Host tests and simulation | CPython 3.14.4, installed wheel | PASS · 26 of 26 |
| Host tests and simulation | CPython 3.14.4, websockets built without its C extension | PASS · 26 of 26 |
| Packaging and host tests | Git archive of `41c2183`, sdist built and installed in a fresh CPython 3.14.4 venv | PASS · 26 of 26, `pip check`, Bash help and version |
| Artifact inspection | `klipipe-0.1.0-py3-none-any.whl` | PASS · Python floor, AGPL expression and text, and `klip` entry point checked |

The suite exercised Bash arguments, echo and stdin redirection, multiline preservation, tee, endpoint selection, help/version, follow, and a pseudo-terminal interactive session. It checked RPC ID matching and separate interleaved broadcasts, HTTP and RPC authentication failures, API key and bearer headers, credential redaction, TLS verification, and redirect rejection. Failure injection also covered upgrade timeout, closed sockets before and during execution, RPC deadline, malformed messages, Moonraker-to-Klipper errors, broken stdout pipelines, SIGINT and SIGTERM, and absence of automatic replay in the exercised failure cases. Exit statuses and stdout/stderr behavior were checked through installed subprocesses.

## Reproduce the host suite

From a clean checkout with the desired Python on `PATH`:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install 'setuptools==82.0.1' 'wheel==0.46.3' 'build==1.3.0'
python -m pip install 'websockets==16.0'
python -m build --no-isolation
python -m pip install --no-deps dist/klipipe-0.1.0-py3-none-any.whl
python -m pip check
klip --version
python -m unittest discover -v
```

Bash and loopback TCP are required. The OpenSSL CLI is required for the TLS fixture. To reproduce the pure Python dependency variant, build a fresh websockets 16.0 source wheel with `BUILD_EXTENSION=no`, install that wheel into a fresh environment, and verify that `importlib.util.find_spec("websockets.speedups")` returns `None` before repeating the suite.

## Remaining qualification

| Target | State |
| --- | --- |
| Linux ARMv7, Linux ARM64, macOS | SKIPPED · No target runners used |
| Real Moonraker and Klipper process interoperability | SKIPPED · Upstream source inspected. The running peer in verification was the mock |
| Physical printer | SKIPPED · Outside prototype scope |

Recommend an isolated integration run with pinned Moonraker and Klipper versions and a simulated printer. Check real notification timing, the authentication paths, and Klipper-link failure handling there. Run the same installed suite on the ARM and macOS targets to verify packaging and terminal behavior. The [architecture notes](ARCHITECTURE.md) describe the protocol limits that remain even with a live server.

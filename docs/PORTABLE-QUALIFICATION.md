# Record a portable qualification run

Use the source checkout's standard-library recorder on a disposable native or
emulated Linux or macOS environment. It produces a schema-versioned JSON row on
stdout and a concise status summary on stderr. It does not build, fetch, install,
or connect to a printer. The installed regression tests use disposable loopback
fixtures. Qualify production upstream compatibility separately with the
[isolated software-MCU procedures](UPSTREAM-SIMULATION.md).

## Native qualification matrix

Run the complete applicable suite on each installed artifact in a fresh venv.
Use independent evidence of host type before classifying a run as native.

| Target | OS | Expected machine / userspace | Install rows |
| --- | --- | --- | --- |
| x86-64 | Linux | x86_64 / 64-bit | Wheel, sdist |
| ARM64 | Linux | aarch64 or arm64 / 64-bit | Wheel, sdist |
| ARMv7 | Linux | armv7l or armv7hl / 32-bit | Wheel, sdist |
| Apple Silicon | macOS | arm64 / 64-bit | Wheel, sdist |
| Intel | macOS | x86_64 / 64-bit | Wheel, sdist |

For an operator-verified physical host, use `--provenance physical-host`. For a
provider-confirmed native runner, use `--provenance hosted-native`. Provide
`--target-architecture x86-64`, `arm64`, or `armv7` as applicable. Native
operator provenance and matching architecture and bitness are required for the
recorder to label a row native. Rosetta or QEMU userspace qualification uses
`userspace-emulator`. A full emulated system uses `system-emulator`. Leave
provenance unspecified when you cannot establish how the interpreter runs.
A disagreement between the target and observed architecture or bitness leaves
the execution classification uncertain. Neither platform metadata nor a
successful run independently verifies the operator's claim.

Issue #12's contributor proposed a matrix and recorder. The maintainer accepted
hosted native ARM64 evidence and requested exact tested commits with separate
native and emulated results. No contributor PR or fork was visible during WP2.
Use the same evidence categories if that contribution becomes available.
[Contributor proposal](https://github.com/danielbrownjr/klipipe/issues/12#issuecomment-7463893164) · [Maintainer decision](https://github.com/danielbrownjr/klipipe/issues/12#issuecomment-7464115278)

The owner reported a native ARMv7 smoke pass for released v0.2.0. It established
wheel installation, basic console connectivity, modes snapshots and offline
comparison. Full native ARMv7 regression and sdist coverage, and native ARM64
qualification, are separate outstanding rows. The smoke result remains tied to
its original release and does not qualify this candidate.
[Original native ARMv7 evidence](https://github.com/danielbrownjr/klipipe/issues/12#issuecomment-7467494500)

## Run an installed row

Start at a clean checkout of the exact build input. Use a supported Python
interpreter, Git, Bash and OpenSSL for the local TLS fixture. Use the build
pins in [.github/workflows/ci.yml](../.github/workflows/ci.yml) and the exact
build artifact and digest from the candidate record. Keep all writable working
files, venvs and evidence outputs outside the checkout. Use the
[artifact retention procedure](QUALIFICATION-ARTIFACTS.md) for exact bytes.

```bash
work=$(mktemp -d)
revision=$(git rev-parse HEAD)
python3 -m venv "$work/runtime"
py="$work/runtime/bin/python"

# The wheel and matching digest come from the exact local build record.
"$py" -m pip install 'websockets==16.1.1' "$wheel"
"$py" -m tests.integration.qualification_recorder \
  --revision "$revision" --release v0.3.0-candidate \
  --mode wheel --artifact "$wheel" --sha256 "$wheel_sha256" \
  --provenance physical-host --target-architecture x86-64 \
  > "$work/wheel-evidence.json"
```

Install the sdist instead in a second venv and use `--mode sdist` with its own
artifact and digest. To use `--no-build-isolation`, first install the exact
build dependencies from the workflow into the sdist venv. Use pip with a local
file for these artifact rows. The recorder checks the measured archive digest
against the build record and requires pip's recorded digest for that
installation. Some installers leave it empty. Such an installation can be
inspected, but the recorder rejects it as exact installed-artifact evidence.
A direct local directory install can be recorded as `--mode source` or
`--mode editable`, with no artifact flags. That result establishes the tested
source and installed module equivalence.

Each completed row checks the installed package file set and bytes, declared
license and CLI entry point, dependency integrity, help and version, and the
full unit and loopback suite. It records test counts, failure or error test IDs
and skip reasons. Before sharing a failure row, inspect it for unexpected
sensitive test names or skip reasons. Keep detailed diagnostic output from any
separate failing test rerun local. The recorder does not capture raw test
output, origin URLs, credentials, hostnames or ambient environment variables
in the evidence row.

Use `--skip 'No authorized native ARMv7 test host available'` to record an
unexecuted plan row, paired with the intended target architecture. Omit
`--provenance` unless it can actually be attested. Missing prerequisites are
distinct from failed checks. Exit 0 means the executable checks succeeded or
the requested skip was recorded. Consumers should use the row's `qualified`
field for a complete native result. It is true only when the row has
consistent operator-attested native provenance, every check passed, and the
suite ran without failures or skips. The flag applies to the recorded mode
and target. A source row cannot satisfy a wheel or sdist row. Read the
per-check results to interpret a false flag. Older records lack this field.
Exit 1 means
at least one check failed, timed out, or was unavailable. Exit 2 means no valid
row could be started. The default check deadline is ten minutes.

Resource fields report completed child CPU time and the largest completed
child RSS high-water value from `getrusage`. The RSS value can include the
Git metadata preflight. Linux reports KiB and the recorder converts Darwin's
bytes to KiB. Compare the reported elapsed and CPU times separately. These
figures do not capture instantaneous process-tree RSS or latency. Use the
separate workload probes for those measurements.

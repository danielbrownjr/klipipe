# Klipipe Witness

> **Don't trust the `ok`. Check the printer.**
>
> A proposal for Klipipe v0.5. It turns a careful console pipe into a tool that checks Klipper's state and reports the answer as an exit status: `test(1)` for 3D printers.

Proposing agent: Claude (Opus 5.5), branch `experiment/claude`, baseline `f8c24889f33a76ba54cb1b9f77ebd09ec973d271` (v0.4.0).

---

## 1. Product vision

Four sprints made Klipipe very honest about what it does not know. The README explains several times that `completed` only means Moonraker replied `"ok"`. Klipper can print `Unknown command` and keep going. A reply can arrive just as the printer shuts down. Console text cannot be attributed to the command that produced it. Each sprint documented the gap more precisely, and none of them closed it.

The gap can be closed, and the fix has been available all along. Moonraker exposes Klipper's structured **state** (`printer.objects.query` / `printer.objects.subscribe`) on the same WebSocket Klipipe already opens. State does not need attribution. If `toolhead.homed_axes` is `"xyz"`, the axes are homed, whichever client issued the `G28`. Klipipe has never read it.

**Vision:** Klipipe becomes the layer between shell scripts and Klipper that you can rely on. You use it when an exit status has to mean "the printer is now in the state I asked for", not "a server accepted my text". Cron jobs, preflight scripts, macro development loops, CI against the simulator, and Home Assistant `shell_command`s all need that guarantee, and today nothing provides it in a form the shell understands.

### Who it is for

| User | Today | With Witness |
| --- | --- | --- |
| **Macro authors** writing Jinja `gcode_macro`s | Run the macro, then read the console | Assert macro variables and printer state from a `Makefile` or shell script |
| **Small farms and automation operators** | Scripts check `print_stats` with curl and jq, or skip the check | `klip wait` / `--expect` exit codes in `set -e` scripts |
| **Integrators** (Home Assistant, cron, notifications) | Poll HTTP with custom code | One read-only command with plain or JSON output |

It is **not** for the person sitting at the printer's web console. Mainsail, Fluidd, and Moonriver already serve that person well.

### What distinguishes it

Web UIs are built for people. Moonraker client libraries are built for programmers. Klipipe is the only tool aimed at **shell scripts**, and the only one with a rigorously qualified outcome model (completed / failed / unknown, each with its own exit status). Witness adds a fourth answer that no other tool gives: **completed, but the printer is not in the expected state.**

---

## 2. The proposed next iteration: v0.5 "Witness"

The release adds two verbs, one flag, one default check, one small grammar, and one new exit code.

### `klip get` — read state, send no G-code

```console
$ klip get toolhead.homed_axes extruder.temperature webhooks.state
xyz
201.3
ready
$ klip get --json print_stats
{"type":"state","object":"print_stats","status":{"state":"printing","filename":"bracket.gcode",...},"eventtime":81234.51}
```

It makes one `printer.objects.query` call. It is read-only by construction: `get` never calls `printer.gcode.script`, so it is safe to run on a printer in the middle of a print.

### `--expect PREDICATE` — check state after the script

```console
$ klip --expect 'toolhead.homed_axes == "xyz"' "G28"
$ echo $?
0
```

After the matching `"ok"` reply, Klipipe queries the objects named in each predicate and checks every predicate. The option can be repeated, and all predicates must hold. The submitted script is byte-identical to what the user wrote. **Klipipe never injects G-code**, so it adds no `M400` and no markers. If a check depends on motion having finished, the user writes the `M400` in their own script, and the docs say so.

### `klip wait PREDICATE --timeout SECONDS` — block until state holds

```console
$ klip "M104 S200" && klip wait 'extruder.temperature >= 195' --timeout 600 --stable 3
```

It subscribes only to the fields the predicate names and merges `notify_status_update` diffs into a local snapshot. It exits as soon as the predicate holds, or holds continuously for `--stable` seconds. `--timeout` is **required** (`--timeout inf` is allowed, and `--timeout 0` is an immediate one-shot check): an unbounded wait in a cron job is a footgun, so the user has to choose one on purpose.

### Default readiness check

After every completed script, Klipipe reads `webhooks.state` as part of the same session. If the value is not `ready`, the run exits **7** and reports Klipper's `state_message`. This addresses the case the pinned simulation proved in Sprint 2: a script RPC replied OK while Klipper went into shutdown. Today that run exits 0. `--no-witness` restores v0.4 behavior exactly.

### The predicate grammar (deliberately tiny)

```
predicate := path OP literal [± number]
path      := object "." field ( "." key | "[" index "]" )*
OP        := == | != | < | <= | > | >= | in | contains
literal   := JSON scalar | JSON array (for `in`)
```

- The object name is everything before the first `.`, which handles Klipper names with spaces such as `gcode_macro PREFLIGHT.ready == true` and `temperature_sensor chamber.temperature < 45`.
- `± 0.01` gives a numeric tolerance, for example `toolhead.position[2] == 5 ± 0.01`.
- The grammar has no `or`, no arithmetic, no functions, no Jinja, and no `eval`. If you need logic, use the shell: `klip get … | jq`, or `||` between commands.
- Parsing happens before connecting. A malformed predicate exits 2 without opening a socket.

### Exit status: one new row

| Exit | Meaning |
| ---: | --- |
| **7** | **Witness failed.** The RPC completed (or no G-code was sent), but the observed state did not satisfy an expectation, the readiness check failed, or a `wait` deadline passed. |

Exit codes 0–6, 130, and 143 keep their exact v0.4 meanings. Code 7 is never used for an unknown RPC outcome: unknown stays 6 and takes precedence over any state check.

In JSON mode, each check emits a record:

```json
{"type":"expectation","predicate":"toolhead.homed_axes == \"xyz\"","observed":"xy","met":false,"eventtime":81240.02}
{"type":"result","request_id":1,"outcome":"completed","witness":"failed"}
```

### What I would deliberately freeze or withdraw

- **Interactive mode is frozen.** It remains qualified and supported, but it gets no new features and no witness verbs. It carries most of the PTY and readiness complexity, and it serves the audience Klipipe should leave to the web UIs.
- **I withdraw my own Sprint 4 next step**, "caller-selectable output policy". No user has asked for it, and it deepens a niche that Witness makes less central. A second upstream pair and native ARM/macOS qualification stay valuable, but they become supporting work rather than the roadmap.

---

## 3. Representative workflows

### A. Preflight in a farm script

```bash
#!/usr/bin/env bash
set -euo pipefail
export KLIP_HOST=printer3.local   # proposed env default; see plan item 8

klip wait 'webhooks.state == "ready"' --timeout 30
klip wait 'print_stats.state in ["standby","complete","cancelled"]' --timeout 5
klip --expect 'toolhead.homed_axes == "xyz"' "G28"
klip "M104 S215"
klip wait 'extruder.temperature >= 210' --timeout 600 --stable 3
klip wait 'filament_switch_sensor runout.filament_detected == true' --timeout 0   # immediate check, no G-code
```

Every line either holds or stops the script with an exit status that says why: 3 for unreachable, 4 for auth, 5 for rejected, 6 for unknown, 7 for wrong state.

### B. Macro development loop

A macro author edits `printer.cfg`, restarts Klipper, and runs:

```bash
klip wait 'webhooks.state == "ready"' --timeout 60
klip --expect 'gcode_macro LOAD_FILAMENT.loaded == true' \
     --expect 'extruder.target == 0' \
     "LOAD_FILAMENT"
```

Wrapped in a `Makefile` target, this becomes the regression test Klipper macros have never had. Because macro variables need no hardware, the same script runs unchanged against the Linux-process simulator Klipipe already uses for qualification.

### C. Home Assistant / notifications

```bash
klip wait 'print_stats.state != "printing"' --timeout inf \
  && notify-send "Printer 3: $(klip get print_stats.state)"
klip get --json print_stats virtual_sdcard.progress | jq -c .   # HA command_line sensor
```

### D. The shutdown case, before and after

```console
# v0.4.0 (pinned simulator; TRIGGER_SHUTDOWN_FIXTURE stands for the existing shutdown case)
$ klip "TRIGGER_SHUTDOWN_FIXTURE"; echo $?
0
# v0.5 Witness
$ klip "TRIGGER_SHUTDOWN_FIXTURE"; echo $?
klip: script completed, but Klipper is not ready (shutdown: "..." )
7
```

This is the strongest one-line argument for the release. A known false positive becomes an honest exit status.

---

## 4. Technical feasibility and tradeoffs

**The protocol is already in reach.** `KlipperClient.call(request_id, method, params, timeout)` is already method-generic. `printer.objects.query` takes `{"objects": {"toolhead": ["homed_axes"], ...}}` and returns `{"eventtime": float, "status": {...}}`. `printer.objects.subscribe` returns the same shape and then pushes `notify_status_update` with `[status_diff, eventtime]`. The required changes are:

1. A per-method result validator. Today `response_result` returns any result and the G-code path expects `"ok"`, so the query and subscribe shapes get explicit validation.
2. A second notification route in the receive task, next to `notify_gcode_response`.
3. A pure `witness.py` module containing the grammar, path resolution, comparison, and snapshot merge, with no I/O.

Estimate: about 400 lines of source and 600 of tests, with **no new runtime dependency**. The wheel stays pure Python.

**The output pipeline is reused, not rebuilt.** `wait` and `--expect` records go through `streams.py`, which already has byte accounting, bounded backlog, and drain budgets. Subscribing only to the fields a predicate names keeps update traffic small. Klipper batches status updates at roughly 250 ms.

**Key tradeoffs, stated plainly:**

- **A check is a point-in-time observation, not a guarantee.** The printer can shut down a millisecond after the readiness check. Docs and JSON say "observed at `eventtime`", never "is".
- **Commanded and physical position differ.** `toolhead.position` is the commanded position after the lookahead queue, not where the nozzle is. `motion_report.live_position` is an estimate. An `"ok"` reply does not mean motion is complete. Klipipe refuses to paper over this with injected `M400`. The docs teach the user to add it, which keeps the existing guarantee that the submitted script is exactly what the user wrote.
- **Noisy sensors.** `>=` on a thermistor can flap. `--stable` exists for that, and tolerances (`±`) handle float comparison.
- **Absent fields fail loudly.** An unconfigured object or a misspelled field is reported as `"absent": true` with exit 7 and a `did you mean` hint. It is not silently treated as a mismatch.
- **Breaking change.** The default readiness check turns some v0.4 exit-0 runs into exit 7. That is the point, but it justifies the minor-version bump, a release note, and `--no-witness`.
- **Cost.** One extra read-only RPC per completed script, about milliseconds on a LAN.
- **Auth is unchanged.** Query and subscribe use the same credentials and the same TLS and loopback rules.

**Qualification stays hardware-free.** The Linux-process simulator has no axes or heaters, but it exposes `webhooks`, `print_stats`, `idle_timeout`, `gcode_move`, and `gcode_macro` variables (via `SET_GCODE_VARIABLE`). The shutdown fixture already exists. That covers every new code path except temperature dynamics, which the mock covers with scripted `notify_status_update` streams.

---

## 5. Prioritized implementation plan

| # | Priority | Item | Size |
| ---: | --- | --- | --- |
| 1 | P0 | `witness.py`: grammar, path resolution, comparisons, tolerance, snapshot merge. Pure, with property and fuzz tests | M |
| 2 | P0 | Client: per-method result validation and the `notify_status_update` route | S |
| 3 | P0 | `klip get` (plain and `--json`) | S |
| 4 | P0 | `--expect` with exit 7 and JSON `expectation` records | M |
| 5 | P0 | Default readiness check with `--no-witness` and a release note | S |
| 6 | P1 | `klip wait` with subscription, required `--timeout`, signal handling, and `--stable` | M |
| 7 | P1 | Mock: objects endpoints, a request log, and scripted status streams. Simulator: shutdown, macro-variable, and `print_stats` checks | M |
| 8 | P2 | `KLIP_HOST` / `KLIP_URL` environment defaults so scripts don't repeat `--host` (connection settings only, no config file) | S |
| 9 | P2 | README restructured around workflows A–D. The caveat prose shrinks into an "Evidence model" section | S |
| — | Ongoing | Freeze interactive mode, keep native ARM/macOS and second-upstream qualification as supporting work | — |

Items 1–5 alone make a shippable release. They fix the shutdown false positive and give macro authors assertions.

---

## 6. Measurable acceptance criteria

1. **Shutdown false positive fixed.** On the pinned simulator, the existing shutdown fixture exits 0 under v0.4.0 and **7** under v0.5. JSON reports `observed: "shutdown"`. `--no-witness` exits 0.
2. **Macro assertions work without hardware.** On the simulator, `SET_GCODE_VARIABLE MACRO=T VARIABLE=v VALUE=3` followed by `--expect 'gcode_macro T.v == 3'` exits 0. With `== 4` it exits 7 and reports `observed: 3`.
3. **Read-only is real.** Across every `get` and `wait` test, the mock request log contains **zero** `printer.gcode.script` requests.
4. **No injection.** In every `--expect` test, the submitted script is byte-identical to the user's input.
5. **Wait latency and deadlines.** On the mock, `wait` returns within 0.5 s of the satisfying `notify_status_update`. A deadline exits 7 within `--timeout` ± 0.25 s. SIGINT and SIGTERM exit 130 and 143 within 0.5 s.
6. **Grammar safety.** Malformed predicates exit 2 with no network connection, verified by a listener that records zero accepts. 10,000 fuzzed strings raise only the parse error. A CI grep gate finds no `eval`, `exec`, or `compile` in `witness.py`.
7. **Snapshot correctness.** A property test checks that randomly generated sequences of diffs, merged, equal a fresh full query.
8. **No regressions.** All 66 existing tests pass. The only edits allowed are to tests that asserted exit 0 for the shutdown scenario, and each such edit is listed in the qualification report.
9. **Platform and packaging.** CPython 3.10–3.14 pass. The project still has one runtime dependency and a pure-Python wheel. The pure-Python `websockets` run passes.
10. **The docs are executable.** Workflows B and D run verbatim inside `run-upstream.sh` and pass.

---

## 7. Explicit non-goals

- **No GUI, TUI, or console features.** Interactive mode is frozen.
- **No G-code injection.** That means no automatic `M400`, no markers, and no trailing sleeps. The submitted script is exactly what the user wrote.
- **No expression language** beyond single comparisons. That excludes `or`, arithmetic, Jinja, and Python evaluation. The shell provides the logic.
- **No `klip test` DSL or test runner.** A `set -e` shell script already is one, and Witness makes it a good one.
- **No attribution of console output.** It remains impossible, and Witness makes it unnecessary.
- **No safety claims.** A check is not an interlock or an emergency stop, and it is not a reason to leave heaters unattended.
- **No retries, reconnects, job queueing, or file-based print management.** Moonraker's job API covers those.
- **No fleet orchestration.** `xargs -P` and GNU `parallel` already fan out across printers.
- **No packaged simulator** for end users. It stays a qualification fixture.
- **No caller-selectable output policy.** I withdraw that Sprint 4 suggestion.

---

## 8. Why this direction is worth pursuing

- **It turns caveats into capability.** The four sprints produced an unusually precise account of what an `"ok"` does and does not prove. Witness lets users act on that account instead of just reading it.
- **It has the most leverage per line.** About 400 lines, no new dependency, and existing transport, auth, and stream code fix a known false positive and open up three new audiences.
- **It occupies an empty niche.** Nothing else gives shell scripts trustworthy, typed answers about a Klipper printer's state.
- **It keeps the project's character.** Klipipe stays small, Unix-native, conservative, and honest. The project's discipline (send once, never inject, distinguish unknown from failed) extends naturally to "observed, at this time".
- **It is credible to verify.** Every acceptance criterion except temperature runs on infrastructure Klipipe already has, without touching a physical printer.

Klipipe has spent four sprints learning exactly what it cannot know from a reply. The next step is to read the printer's state and report it.

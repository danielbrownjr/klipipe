# Klipipe Afterimage

**Catch the state a macro leaves behind.**

## The product

Make Klipipe the tool Klipper macro authors reach for before they call a change finished. A maintenance macro can appear to run normally while leaving relative positioning enabled or a flow override active. The evidence often shows up in the next print, far from the console session that would help explain it.

Afterimage answers one question: **did the settings I expected this macro to preserve survive the run?** Take a snapshot, run the macro through your usual interface, take another snapshot, and compare. The two files can travel with a bug report or become an offline regression fixture.

Klipipe already distinguishes a matching RPC reply from shared console traffic. The pinned Sprint 3 simulation even observed an unknown-command message followed by a later script marker and a successful RPC. Sprint 4 qualified much better console delivery. A complete transcript still leaves the operator to infer which settings the next command will inherit. Afterimage gives that operator a structured observation. [Sprint 3 qualification](docs/SPRINT-3-QUALIFICATION.md) · [Sprint 4 qualification](docs/SPRINT-4-QUALIFICATION.md)

## The next iteration

Add two explicit modes to `klip`, shown here as proposed syntax.

- `klip --snapshot modes` writes one versioned JSON document to stdout. The `modes` preset captures four `gcode_move` fields: absolute coordinate mode, whether absolute extrusion is permitted, and the speed and extrusion factor overrides. These values are small, stable in a controlled trial, and easy to interpret.
- `klip --compare before.json after.json` reads two local files and prints changed and unavailable fields in a fixed order. Exit **0** means all four fields were available and equal, **10** means all were available and at least one changed, and **11** means the evidence was incomplete. A known change still appears in an incomplete comparison. Invalid files and I/O failures use separate error exits.

The default audience is macro authors who already use a Klipper console. A maintainer receiving a bug report is the second audience. That maintainer can inspect the same evidence without access to the reporter's printer, configuration, or console history.

## How it would feel

**Find a leaked override.** On an isolated development instance, snapshot before and after exercising a maintenance macro expected to restore its caller's settings.

```sh
klip --snapshot modes > before.json
# Exercise the macro through your usual console, then take the second sample.
klip --snapshot modes > after.json
klip --compare before.json after.json
```

Illustrative output:

```text
gcode_move.speed_factor      0.95 -> 0.50
gcode_move.absolute_extrude  true -> false
2 changed, 2 equal, 0 unavailable
```

The non-default starting override is deliberate. It can catch a macro that resets settings to defaults when its contract is to restore the caller's values. If the macro intentionally changes a field, the same report records that change. The exit code describes the comparison.

**Review a macro fix without printer access.** Attach both snapshots from the failing run and both from the corrected run, with the macro revision and reproduction steps in the issue text. A reviewer runs the same comparison on each pair. The first shows the drift and the second shows whether the same four fields survived. A maintainer can keep that pair as a local example for future changes.

**Recover context after a lost reply.** If a one-shot invocation returns an unknown outcome, capture a new snapshot once the endpoint is reachable. It shows the values available at that moment. Keep the original RPC outcome as unknown and use the sample to inform the next operator decision. Sampling leaves retry decisions with the operator.

## Feasibility and tradeoffs

Moonraker already exposes a read-only `printer.objects.query` RPC that takes an explicit list of attributes. Requested fields can be absent even in a successful response. Klipper documents the four proposed fields and their meanings. Reuse the existing authenticated WebSocket and generic RPC call in [client.py](src/klipipe/client.py), with a finite snapshot deadline and console delivery disabled. Use a separate snapshot result validator. The current execution handler in [cli.py](src/klipipe/cli.py) expects the G-code reply to be `"ok"` and assigns outcomes appropriate to an action. Route comparison before endpoint or credential initialization. Explicit mode flags preserve positional G-code syntax. [Moonraker object query](https://moonraker.readthedocs.io/en/latest/external_api/printer/#query-printer-object-status) · [Klipper status reference](https://www.klipper3d.org/Status_Reference.html#gcode_move)

Keep the document small. Store the schema version, preset, UTC capture time and four allowlisted fields with availability. Store booleans as booleans and finite numbers as numbers. Mark omitted or ill-typed values unavailable. Reject malformed envelopes and invalid snapshot files. Compare numeric ratios exactly after decoding so small differences stay visible, and show timestamps as context without treating clocks as comparable. Emit only the projected values and local metadata. Console text, scripts, endpoint details, credentials and raw peer errors are excluded from the artifact. The operator supplies provenance separately. A failed query produces an error, and a truncated local file fails validation.

The manual bracket is a deliberate tradeoff. The action can happen through any existing console and the new code path has only one available RPC method. The samples describe two points in time. Another client, a scheduled callback, or an intervening restart can affect the difference, and an equal pair can miss a transient change. A convincing reproduction uses the same instance, a known starting state and a repeated controlled run. The artifact carries no claim of causality, complete printer state, or physical safety.

## Implementation order and acceptance gates

| Priority | Deliverable | Acceptance |
| --- | --- | --- |
| 1 | Offline snapshot schema and comparator with small checked-in fixtures | Equal, different, and incomplete pairs return 0, 10, and 11 respectively. Mixed change and missing data lists both. A truncated file or unsupported schema fails as invalid. Identical inputs produce identical output. All cases run with networking disabled and credentials unset. |
| 2 | Live capture of the one preset | An authenticated loopback fixture observes exactly one `printer.objects.query` with the four named attributes and zero script RPCs. It verifies omitted fields, boolean-versus-number validation, non-finite numbers, authorization rejection and timeout. Extra peer data and interleaved console text containing a sentinel secret stay absent from the snapshot. The existing one-shot, follow, interactive and JSON Lines tests retain their behavior. |
| 3 | Demonstrate a useful macro regression and test the workflow with readers | The pinned software MCU fixture reproduces a deliberately leaked override and a corrected run from the same non-default starting value. Comparison finds the exact simulated change and reports equality after restoration. Give three macro authors or maintainers the examples and a seeded case. At least two should identify the leaked field and produce an interpretable report within five minutes, unaided. Rework the output before adding presets if the exercise misses that bar. |

## Non-goals

- General object queries, arbitrary assertion expressions, and automatic selection of fields.
- Background telemetry, a dashboard, fleet views, or a hosted service.
- Dispatch, replay, rollback, or automatically retrying any G-code from these modes.
- Inferring per-line success, reconstructing intermediate state, or certifying a machine for operation.

## Why this direction

A shell script can query Moonraker and pipe the result through `jq`. The product opportunity is to make macro-state evidence consistent across issue authors and reviewers: one field set, one interpretation of missing data, one artifact a second person can use offline. The four-field constraint gives the first iteration a fair test. If it makes a leaked setting easier to reproduce and explain, Klipipe earns a recurring place in macro development with two small modes and no new service.

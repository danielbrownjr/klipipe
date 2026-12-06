# Afterimage for macro authors

Use Afterimage when a macro is expected to preserve its caller's settings. The two captures describe state at the instant of each query. Run the macro through your usual interface on a controlled development instance.

```bash
klip --snapshot modes > before.json
# Run the macro through the normal console and wait for the chosen sampling point.
klip --snapshot modes > after.json
klip --compare before.json after.json
```

## Worked comparisons

These files were recorded on the pinned Moonraker/Klipper software-MCU bench. Both runs began in relative coordinate and extrusion modes with speed factor 0.85 and extrusion factor 0.97. The first macro left the speed factor at 0.5. The corrected macro saved and restored the caller's state with movement disabled.

From the repo or examples archive root, run:

```bash
cd docs/examples/afterimage
klip --compare leaked-before.json leaked-after.json
klip --compare restored-before.json restored-after.json
klip --compare leaked-before.json mixed-after.json
```

The leaking pair returns 10 and the restored pair returns 0. The third comparison uses a synthetic copy of the leaking snapshot with the after extrusion factor explicitly unavailable. It returns 11 and still shows the speed change. Each `*-compare.txt` contains the expected stdout.

```text
gcode_move.speed_factor: 0.85 -> 0.5
gcode_move.extrude_factor: unavailable in after
1 changed, 2 equal, 1 unavailable
```

A missing observation is a reason to investigate sampling or upstream availability. It does not cancel a separate observed change. When filing a macro report, attach the two snapshots and record the macro revision, expected settings, starting conditions, and the actions between samples. Repeat with the same non-default starting values after a fix. The comparisons alone cannot isolate other clients' actions or delayed work, detect changes that reverted between samples, or establish physical safety.

## Usability exercise

**Status:** Pending. No participants completed this exercise during the development sprint.

Recruit three people who write or maintain Klipper macros. In an offline session, give each person an installed candidate, the short command reference below, and the JSON files for the leaking and restored runs. Rename each pair to `A-before.json`, `A-after.json`, `B-before.json` and `B-after.json`; vary which pair is A. Keep the comparison transcripts and worked answers above out of the participant packet.

> A maintenance macro should leave its caller's G-code settings intact. You have two before/after pairs, one from each macro revision. Use `klip --compare BEFORE AFTER` and report which run changed a setting, the field and values, and whether the other pair shows a change. Explain what further information you would ask the reporter for before attributing the change to the macro.

Start the five-minute timer after confirming the participant can invoke `klip --version`. Provide no coaching during the measured attempt. Count a report as successful if the participant correctly identifies the leaking pair and speed factor 0.85 → 0.5, recognizes four equal values in the preserved run, and describes the two samples as observations. Target at least two successful unaided reports within five minutes. Record time, result, points of confusion and any assistance with anonymous participant IDs. If the target is missed, revise the presentation and repeat the exercise before expanding the preset. The synthetic incomplete pair is an optional follow-up after the timed task.

## Reproduce in the simulator

Run the pinned harness on a compatible Linux x86-64 development host. The harness checks its isolation, builds a software MCU, and uses only loopback. Keep the printed scratch directory if you need its sanitized snapshot outputs.

```bash
tests/integration/run-upstream.sh --afterimage HEAD
```

The probe verifies each capture independently against Moonraker, checks that the command store contains only the deliberate simulator scripts, then compares both pairs after taking the stack down. The same commands and fixture data exercise software behavior only. [Isolation and toolchain](UPSTREAM-SIMULATION.md)

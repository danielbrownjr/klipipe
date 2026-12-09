# Project Neon · PHASEGLASS qualification

**Disposition.** Qualified for local synthetic demonstration on Linux x86-64. The three runnable concepts are retained on their own experimental branches. Production integration, live Moonraker access and the choice of a future launch and installation interface require separate acceptance.

| Identity | Revision |
| --- | --- |
| Released main, v0.2.0 | `75aa51afe4e140df8cb73b9b92bb16635abaf67f` |
| Frozen WP4 experimental base, PR #20 | `153101d140ed3090def4546e5a5633973822d4e1` |
| Selected concept checkpoint | `3335061e78b1d6683f48f6d5e5c51a0bf9952c97` |
| Exact expanded application and source artifact | `a37516b567d4e754e881678c98e88b11c9ac2c97` |
| Exact application Git tree | `70fe120b273d6d456f0b469f22c842adeb8fa9a6` |

The branch retains subsequent report and measurement-tool updates. Product evidence below is tied to the application revision in the table. The experiment descends from WP4. It does not change classic source, package metadata, CI or release identity.

## Deliverable

Launch from the selected checkout in a terminal with Python 3.10 or newer and curses:

```sh
python3 experiments/neon/demo.py
python3 experiments/neon/demo.py --scenario tour --fps 10
NO_COLOR=1 python3 experiments/neon/demo.py --theme mono --ascii
```

The deck shows three rolling thermal channels and target markers, synthetic job phase and estimates, host indicators, connection and data age. Wide, compact, focus and reduced layouts adapt to space. Use `t` for Neon, Instrument and Monochrome, or `?` for keyboard help. Runtime uses terminfo indexed color and can present in ASCII and without color.

The console uses the WP4 editing model with session-only history, recall, editing, a scrollable response list and a preserved draft. `c` then `i` focuses the console. Ctrl-G explicitly sends one line to a bounded in-process mock and produces a distinctly simulated reply. Enter, paste, recall and palette selection do not send. The palette uses a bounded synthetic command catalog with literal prefix matching, positive mock macro labels, and unavailable and stale states. `p` then `i` edits the prefix, and Enter copies a selected name into the draft.

The timeline displays independent live, inferred history and first-retained observations, history gaps, terminal failure and connection boundaries. It begins metadata-only. `v` explicitly discloses synthetic content and `x` changes the source filter. Source labels avoid implying command-response correlation, submitting client, execution or complete capture. The Afterimage page uses shipped snapshot fixtures and exact comparison code, retains original decimals and UTC times, and shows unavailable fields alongside known changes. The floating-point example keeps `0.55` and `0.5500000000000002` distinct, with the rounding annotation. It does not establish macro causality or physical safety.

## Local evidence

| Check | Observed result |
| --- | --- |
| Neon deterministic unit suite | 14/14 on CPython 3.10.22 and 14/14 on 3.14.4 |
| Selected exact PTY matrix | 32/32 on CPython 3.10.22, including one terminal-capability guard |
| Earlier render matrix | 29/29 on 3.14.4 |
| Frozen, installed classic WP4 wheel | 203/203 rerun on CPython 3.10.22 in 94.623 seconds with core Klipipe and websockets 16.0 only |
| Classic interface boundary | Core `src/`, package metadata and CI unchanged from WP4 |
| Reproducible source bundle | Exact commit recovered from Git archive metadata, license present, extracted Afterimage smoke exited 0 and restored terminal |
| Shared concept benchmark | 42/42 valid trials across three applications, with additional sustained and pressure runs |

The exact matrix includes 160×48, 120×36, 100×30, 80×24, 60×24, 40×20 and 32×16. It also includes a reduced 28×14 view, a live resize, no-color, indexed 16-color, monochrome, missing/stale data, disconnect, both signals, explicit mock sends and paste paths, independent observations, stale catalog and two different Afterimage comparisons. The compact supported full-screen boundary is 31×15. An actual control sequence and ordinary text rendering are in the visual bundle. The original PHASEGLASS concept also ran through seven actual tmux pane dimensions. No native macOS, mobile, Blink, real SSH transport or ARM device was qualified.

One typed `STATUS` draft produced zero requests until Ctrl-G and then exactly one six-byte request. The unit suite independently checks UTF-8 bytes. Palette selection and pasted newline and Ctrl-G sequences produced zero requests in the relevant tests. Bounds cover incoming fixture messages, graph histories (240 values per thermal channel), host history (150), independent events (256), editor history, console, catalog and mock submission state. Mock storage remains in memory. Untrusted event text is clipped and escaped after configured literal secret masking. That masking does not detect arbitrary secrets. All present data are deliberately synthetic, and the launcher has no printer path or background recorder.

## Selected resources

A nine-second 120×36 burst at 5 Hz took 9.102 s, consumed 0.35 process CPU seconds, sampled a peak of 18,724 KiB, emitted 120,228 PTY bytes and reported 44 frame tags. A constrained single-CPU 80×24 tour at 10 Hz took 12.100 s, consumed 0.39 CPU seconds, sampled 18,488 KiB peak, emitted 37,167 bytes and reported 120 frame tags. It handled the injected resize in 7.907 ms. Both are single-run smokes on x86-64. Acquisition runs separately at 10 Hz, rendering is capped at the selected 2, 5 or 10 Hz for periodic work and at 2 Hz in idle/outage scenarios, input-triggered redraw may occur sooner, and late ticks coalesce.

For synthetic output pressure, the reader stopped draining the PTY for 1.5 s, starting 0.3 s after first visible output. SIGTERM was sent at 1.2 s. The initial recorder saw restored termios and exit 143 but missed the alternate-screen exit marker. Inspection found it could stop reading as soon as the process exited. A bounded final read in the recorder identified the teardown sequence on all three repeats against the unchanged archived application. Each restored termios and the screen with status 143 within 604–626 ms of the signal, after reading resumed. Synchronous curses writes can delay processing while the consumer is stalled. A permanently blocked PTY remains an open limitation. This experiment establishes recovery after a pause and ordinary signal restoration on the qualified setup.

## Visual evidence and packaging

The visual bundle contains actual PTY output as PNG and text, all three themes, observation privacy states, console and palette, exact and incomplete Afterimage, missing/stale sensors, disconnect, keyboard focus, resize and narrow panels. Its animated tour consists of 17 sampled frames from one live scripted run. Captures use a terminal emulator and glyph renderer over the received bytes, with synthetic labels retained throughout.

`klipipe-neon-prototype.tar.gz` is a local AGPL-3.0-only source package. It uses Git archive and gzip without timestamp or original filename, including the source needed for the synthetic demo and the fixture examples. Its runtime needs CPython with curses and system terminfo. The size is **64,499 bytes** and SHA-256 is `3a3749305feff25d3b1569155134f598bfc6e116048f73edaf16fa8df29a4e54`. The local `SHA256SUMS` digest is `018137ec06d51b27df4a2e6d38977a3f8665a718764434524e044d479191d294`. Extract it to a disposable directory, run the launcher in that directory, and remove the disposable directory when done. No install, services or external dependencies are needed for the selected launcher. Pyte, Pillow and wcwidth are capture-only tooling.

## Next design gates

Review exact-byte editor behavior, the curses display-width model for combining characters and wide glyphs, the documented output pressure boundary, and the separation between external observations and any future interactive send action. Qualify native macOS clients and real SSH behavior at limited bandwidth before making portability claims. Settle optional packaging and supported read-only upstream objects before implementing a Moonraker adapter. The current `klip` entry point remains separate. A future `klip --tui` or `klipipe[tui]` shape is a proposal. A human visual or usability acceptance session is pending.

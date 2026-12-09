# FIELDNOTES · Project Neon concept B

FIELDNOTES treats activity as evidence. The wide layout puts a navigation rail
beside a chronological source ledger and a contextual record inspector. The
synthetic print run and thermal traces live in the inspector as context for
reading events. At standard widths the source ledger stays primary and a
small thermal strip stays visible. Compact displays remove the rail and use
short tab labels. Below 24 × 12 the app offers a resize hint and retains Quit.

The plum-and-amber palette marks local activity and warnings separately from
cyan live responses and lavender retained command evidence. Text labels retain
those meanings in monochrome. Timestamps are synthetic fixture ticks. Command
and response records stay independent. Metadata is the default. Disclosed
bodies are synthetic and bounded, and control characters are escaped.

## Launch

From this concept's checkout, use a fresh disposable Python 3.10+ environment.

```sh
work=$(mktemp -d)
uv venv "$work/venv"
uv pip install --python "$work/venv/bin/python" -r experiments/neon/requirements-fieldnotes.txt
"$work/venv/bin/python" experiments/neon/demo.py --seed 42 --scenario ready --fps 5
```

Use **d** for the default ledger, **o** for observation, **c** for console,
**a** for Afterimage and **p** for the synthetic palette. The ledger's
**f** key pins the bounded evidence window while live telemetry keeps
advancing. Up and Down inspect records, **x** changes the source filter and
**v** explicitly enables or disables bodies. **t** cycles palettes. **q**
quits when navigating and **Ctrl-Q** also quits from an input field.

In Console, press **Enter** to focus the mock draft, then type and press
**Enter** again to send it to the in-process mock. **Esc** returns to
navigation and preserves the draft. A single Esc may take the underlying
editor's key-sequence timeout to resolve. Up and Down recall bounded prior
inputs while editing. In Palette, **Enter** focuses a literal prefix
search and accepting a result puts its name in the editable draft. That
selection leaves the mock count untouched. Afterimage uses the shipped
rounding and incomplete example snapshots, with **f** to switch cases.
It retains the exact decimal values and comparison disposition.

## Architecture, dependencies and evidence

The shared seeded fixture supplies a bounded sensor, sample and event model.
The toolkit owns the alternate screen, styled cell rendering, focus and the
input buffers. Its renderer sends changed terminal cells. An asyncio timer
requests updates at the selected refresh rate. The source epoch and inspector
remain separate from the widget state. A bounded evidence copy, local draft
history and in-memory mock sink have no file or network path.

The pinned package is prompt_toolkit 3.0.53, with a BSD license, Python ≥3.10
and wcwidth as its only mandatory dependency. wcwidth 0.9.6 is pinned, with
an MIT license and Python ≥3.9. The disposable Linux x86-64 CPython 3.14.4
install passed the dependency check. These requirements belong only to this
launcher and leave classic Klipipe's metadata alone. [Package metadata](https://pypi.org/project/prompt_toolkit/3.0.53/) · [wcwidth metadata](https://pypi.org/project/wcwidth/0.9.6/) · [Toolkit full-screen and asyncio design](https://python-prompt-toolkit.readthedocs.io/en/stable/pages/full_screen_apps.html)

Local PTY smoke checks captured 120 × 36, 80 × 24, 40 × 20, and 32 × 16.
All returned zero, exited the alternate screen and restored the tracked tty
attributes. A separate wide **f** trial showed PINNED about 19 ms after the
input. This is a single smoke measurement. Use the independently repeated
cross-concept matrix to compare latency and resource overhead. The captures
are synthetic evidence from Linux. Native macOS, mobile terminals and
low-powered hosts were outside these checks.

The architecture favors scoped diagnostic interaction and legible evidence
provenance. Its main costs are a Python screen layout/render loop, two
optional packages, uncertainty in unusual terminal escapes and an intentionally
less dense compact dashboard. It uses no persistent log or printer connection.

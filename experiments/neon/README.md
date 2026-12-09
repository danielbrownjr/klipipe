# PHASEGLASS · Project Neon experimental demonstration

A terminal instrument deck for the Klipipe experiment. All temperatures,
jobs, network statistics, history and replies are synthetic. This launcher
does not open connections. The local mock does not execute G-code.

## Run

Use CPython 3.10 or newer with the standard-library curses extension and a
terminal with terminfo. From this experimental checkout or the source bundle:

```sh
python3 experiments/neon/demo.py
python3 experiments/neon/demo.py --scenario stale --theme instrument
python3 experiments/neon/demo.py --scenario tour --fps 10
NO_COLOR=1 python3 experiments/neon/demo.py --theme mono --ascii
```

| Key | Action |
| --- | --- |
| d / f | Deck or enlarged channel scope |
| 1–3 / s / Space | Select channel, fixed/auto range, hold the display |
| c then i | Console then focus the editable draft |
| Ctrl-G / Tab | Send the exact draft to the local mock / leave edit focus |
| Up / Down | Recall an earlier command while editing or scroll the console |
| o / x / v | Observation, switch source filter, explicitly disclose synthetic message bodies |
| p / i / Enter | Index, edit prefix, copy the selected name into the draft |
| a / [ / ] | Afterimage record and previous/next shipped pair |
| t / ? / q | Cycle theme, help, exit |

The palette can copy a name. It never sends it. Enter never dispatches
from the console. Ctrl-G in a focused console sends one line only to the
local mock. Editable state and command history exist only in process memory.
Terminal paste framing is honored. Ordinary newlines in an unframed paste
do not submit. Exit guards and terminal restoration are verified on Linux.
Full-screen views fit 31 columns by 15 rows, with a reduced resize screen
below that. Curses uses indexed color, a basic terminal palette, or mono.
Truecolor rendering was explored in the other two concepts.

## Reproduce qualification and rendering

```sh
PYTHONPATH=experiments/neon python3 -m unittest discover -s experiments/neon -p 'test_*.py'
uv venv --python 3.14 /tmp/neon-capture-env
uv pip install --python /tmp/neon-capture-env/bin/python -r experiments/neon/requirements-capture.txt
/tmp/neon-capture-env/bin/python experiments/neon/qualify.py /tmp/neon-visuals --runtime "$(command -v python3)"
```

The capture utility uses an actual Linux PTY, Pyte screen cells and Pillow
with the system DejaVu Sans Mono font. The three capture dependencies are
developer tools. Runtime PHASEGLASS needs none of them. The existing
classic release entry point and its dependency metadata remain separate.

## Boundaries and proposed integration

A bounded source adapter owns samples, validation and event continuity. The
display consumes snapshots at a separate maximum refresh cadence. Curses
uses a diffed terminal screen, and the key loop batches pending input. The
prototype has no telemetry or background services. A future client may
connect from a different machine than the printer host. It should reuse
existing Moonraker endpoint, authentication and TLS handling, and expose
only explicitly authorized capabilities. Keep UI layout, data acquisition
and explicit command submission in separate modules.

Consider an optional extra or separate distribution only after owner
approval. Curses availability comes from the Python build and OS rather
than an installed extra. The Textual and prompt_toolkit designs preserve
other options. Owner review should decide which telemetry objects are
supported, whether any live commands belong in a full-screen mode, and
how low-bandwidth SSH and macOS terminals should be qualified.

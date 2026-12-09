# Project Neon visual evidence

These screenshots and text frames are from the running terminal prototypes.
A Linux PTY captured the application bytes. Pyte reconstructed the cells,
and Pillow rendered them with a fixed monospace font and explicit Braille
glyphs. The GIF samples one actual scripted PTY session. All printer,
command, host and connection content in this bundle is synthetic.

| Path | Evidence |
| --- | --- |
| `concepts/a-*` | PHASEGLASS, three-scope instrument deck, and enlarged scope |
| `concepts/b-*` | FIELDNOTES, evidence ledger, and record pinning |
| `concepts/c-*` | PARALLAX, thermal focus cockpit, and channel isolation |
| `concepts/compact-comparison.png` | Side-by-side 40×20 actual captures |
| `selected/dashboard-*` | Expanded PHASEGLASS at all seven requested terminal sizes |
| `selected/phaseglass-tour.gif` | Animated 17-frame actual session sampled as it ran |
| `selected/observation*` | Metadata default and explicit synthetic disclosure |
| `selected/palette*`, `selected/console.*` | Draft-only palette selection and explicit mock send |
| `selected/afterimage*` | Exact, narrow and incomplete state comparisons |
| `selected/instrument*`, `selected/monochrome*`, `selected/indexed*` | Alternate themes and lower-color capability |
| `selected/missing*`, `selected/stale*`, `selected/disconnect*` | Simulated invalidated or unavailable data |
| `measurements/` | Per-trial and diagnostic JSON, including the initial slow-reader recorder miss and corrected repeats |

Concept A at `3335061e78b1d6683f48f6d5e5c51a0bf9952c97` uses CPython curses.
B's measured product is `bf2ca974eb9c0c1c1885e3093b0752741a7fc7f7` and
preserved tip is `3624ca124e8c94a99563f0df88fe091294956492`. It uses its
committed prompt_toolkit requirements. C's measured product is
`351f405d71db66e2b3a3cf1930ff7b8095c5d0dc` and preserved tip is
`ec25826c699a83f2db37b9b4fdb28442801eb827`. It uses its committed Textual
requirements. The corresponding branch names are
`experiment/neon-concept-a`, `experiment/neon-concept-b` and
`experiment/neon-concept-c`. Instructions for each are in
`experiments/neon/` at its branch.

The expanded PHASEGLASS product is
`1929580dd8954a6616f26422e54c135ce3de5117` on
`experiment/neon-selected`. In the selected checkout run:

    python3 experiments/neon/demo.py --scenario tour --fps 10

Use `f` for focus, `c` for console, `o` for observation,
`p` for the palette, `a` for Afterimage, `t` for themes and
`q` to exit. In the focused mock console Ctrl-G is the explicit
submission key. Palette selection and paste do not submit.

Install the pinned `experiments/neon/requirements-capture.txt` in a
disposable capture environment. This example runs the selected application
under the Python found in your current shell, with a staged live tour:

    python3 experiments/neon/capture.py /usr/bin/python3 experiments/neon/demo.py \
      --size 120x36 --scenario tour --duration 4.2 \
      --step .75:66 --step 1.45:6f --step 2.2:70 --step 3:61 \
      --animation ./phaseglass-tour.gif

Invoke `experiments/neon/qualify.py` for the complete selected capture
matrix and `experiments/neon/compare.py --help` for equivalent concept
workloads. These are local Linux fixtures. No network or printer is used.

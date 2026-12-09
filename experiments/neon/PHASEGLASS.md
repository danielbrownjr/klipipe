# Phaseglass

Phaseglass gives each thermal channel its own calibrated scope. Cyan traces and violet focus markers share a dark indigo deck. Amber marks target readings and reference samples. Stale or unavailable measurements carry text labels. The visual hierarchy gives temperature and target the first row inside each instrument. Job timing, host counters and the observer rail occupy a separate, quieter band.

At 68 columns or more, all three scopes remain visible. Narrower terminals show one scope and the other channel values. A cover below 31 × 15 keeps the exit key visible. The broad and compact screens share the same information hierarchy and keyboard model.

## Run locally

```sh
python experiments/neon/demo.py --scenario ready
python experiments/neon/demo.py --scenario stale --theme instrument
NO_COLOR=1 python experiments/neon/demo.py --scenario tour --ascii --fps 2
```

- **f** opens the enlarged thermal scope. **1–3** or the arrow keys switch channels. **s** switches automatic and fixed temperature scales. **Space** freezes the display while the synthetic generator continues. **d** returns to the deck.
- **o** shows the observation rail. **c** selects independent live responses. **v** explicitly discloses synthetic sample messages. The initial view contains only event metadata. **Up** and **Down** scroll.
- **t** cycles Neon, Instrument and Monochrome. **?** opens the key reference. **q** exits.

Python's optional standard-library curses binding drives alternate-screen lifecycle and character-cell updates. This adds no third-party Python dependency. Curses translates redraws into terminal changes and clips rendering to the current dimensions. The operating system must provide a working curses build and terminfo. The launcher leaves the classic command and package metadata alone. Unicode mode uses braille traces. ASCII mode supplies alternate graph cells and borders. The palette uses indexed colors, with a basic-color fallback. Theme contrast on real mobile clients remains unqualified. [Python curses](https://docs.python.org/3/library/curses.html)

This study prioritizes simultaneous measurements and short keyboard paths. Its observation rail does not pair responses with command-history records. The response view is read-only in this concept. All values, progress, timings and connectivity are synthetic. This branch has no command path, device access or telemetry persistence. Host percentages illustrate the layout. They make no assertion about a configured printer or its safety.

# PARALLAX

PARALLAX places one selectable thermal field above three persistent sensor
bands, with a secondary flight strip for work progress, link health, and
events. The focused sensor has a bright border and a graph around its own
temperature range. Press F to expand the field, then Left or Right to switch
between hotend, bed, and chamber. At 40 columns the flight strip gives way to
a single thermal field and terse sensor bands. At 32 columns the bands also
yield. The status and quality labels stay meaningful without color.

The display is deliberately asymmetric. The chart and active sensor draw the
eye first. Progress and connection information occupy their own steady rail.
The separate signal log distinguishes live responses, history observations,
and connection events. X reveals synthetic texts in the signal or console
view. The local console can acknowledge a draft only after explicit Enter
while that input is focused. It has no socket or device implementation.

## Run

From this concept's checkout with Python 3.10 or later:

```sh
python3 -m venv /tmp/neon-parallax
/tmp/neon-parallax/bin/python -m pip install -r experiments/neon/requirements-c.txt
/tmp/neon-parallax/bin/python experiments/neon/demo.py --seed 42 --scenario ready --fps 5
```

D returns to the flight deck, C opens the console, O opens independent
signals, and ? lists keys. I focuses the console draft and Escape returns
keyboard control to the view. T cycles Neon, Instrument and Mono.
`--ascii --theme mono` is the explicit lower-capability profile. Q exits
when the draft does not have focus, while Ctrl-Q exits in either context.
The launcher rejects redirected execution and TERM=dumb before importing
the framework.

## Architecture and cost

Textual 8.2.8 runs alternate-screen input, resize, timers and the responsive
layout. Rich 15.0.0 styles text and graph cells. `Parallax.draw_dashboard()`
reads bounded synthetic telemetry without interpreting any terminal control
in the protocol data. The temperature plot rescales around available
samples and the target. The sensor bands retain gap-aware local trends.
The writable state is limited to the in-session mock draft and eight recent
local acknowledgements. The shared model owns sample and event bounds.

The frozen environment uses nine distributions with 9,531,790 installed
RECORD bytes before generated caches. Both primary libraries use MIT.
Pygments declares BSD-2-Clause and typing-extensions declares PSF-2.0.
The other pinned libraries declare MIT. Platformdirs 4.10.0 keeps the pin
compatible with Python 3.10. None of these enter the classic installation.
[Textual metadata](https://pypi.org/project/textual/8.2.8/) ·
[Rich metadata](https://pypi.org/project/rich/15.0.0/) ·
[Textual layout](https://textual.textualize.io/guide/layout/)

## Local checks

Textual Pilot passed at 120 × 36, 80 × 24, 40 × 20 and 32 × 16 on
CPython 3.10.22 and 3.14.4. The checks exercised focus and channel
selection, explicit synthetic acknowledgement, disclosure and the theme
cycle. Linux PTY smoke covered all four dimensions, resize at both of
the wider sizes, normal quit, Ctrl-C, SIGINT and SIGTERM. Each restored
the original termios state. Exits were 0, 130, 130 and 143 respectively.
First visible synthetic labeling took 282–298 ms across seven launches.
Key or signal-to-process exit was 304–311 ms. The common matrix supplies
comparative performance measurements.

This concept deliberately narrows the visual field. It trades constant
secondary information for readability below 58 columns. There is no
native client or physical interoperability evidence. The graph and link
indicators describe synthetic telemetry. There is no inference of printer
safety, command attribution or real execution.

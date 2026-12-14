# Klipipe v0.4.0 beta limitations

## Ghostty Unicode rendering on Apple Silicon

A post-release observation used native Apple Silicon macOS, CPython 3.15.3,
ncurses 6.0 patch 20150808, a UTF-8 locale and Ghostty with
`TERM=xterm-ghostty`. PHASEGLASS showed malformed Unicode glyphs, corrupted
progress indicators, misaligned headings and broken borders. Thermal scopes
showed similar glyph corruption.

| Terminal and mode | Observed rendering |
| --- | --- |
| Ghostty with `TERM=xterm-ghostty`, Unicode | Corruption observed |
| Ghostty with `--ascii` | Correct rendering |
| macOS Terminal, Unicode | Correct at 120 columns × 30 rows |
| Ghostty with `TERM=xterm-256color`, Unicode | Correct at the tested geometry |

The leading hypothesis is an interaction between the Ghostty terminfo
profile and curses rendering. The root cause is unconfirmed, and terminal
geometry has not been fully controlled across the comparisons. This
observation does not establish an upstream Ghostty defect.

Use a per-command `TERM` override or select ASCII rendering. Run one of
these from the shell where PHASEGLASS is installed, replacing the example
hostname with your Moonraker host.

```bash
TERM=xterm-256color phaseglass --host printer.example.local
phaseglass --ascii --host printer.example.local
```

The override applies only to the launched process. It requires no global
terminal configuration change. For a protected remote endpoint, use the
same workaround with your usual `--url wss://…` endpoint and authentication.
An optional shell alias applies the override whenever you launch through it.

```bash
alias neon='TERM=xterm-256color phaseglass'
```

If the issue persists, include the Klipipe version, terminal application and
version, `TERM`, locale, screen dimensions, Python and curses versions, and
which workarounds you tried in your report.

## Qualification and scope

The [release record](https://github.com/danielbrownjr/klipipe/releases/tag/v0.4.0)
describes the exercised Linux x86-64, native Linux ARM64 and Apple Silicon
configurations, including platform-specific Darwin skips and the retained
strict-recorder outcome. The earlier Ghostty acceptance applies to its
recorded session. Blink over SSH acceptance covers a terminal client
connected to a Unix host running Klipipe.

PHASEGLASS observes selected reported fields. It provides no emergency-stop
or thermal-control authority. Reported telemetry cannot independently
validate calibration, wiring, physical attachment or machine safety. The
workbench shows a bounded projection, and its console observations have
limited coverage and attribution. Deck personalization is future work.

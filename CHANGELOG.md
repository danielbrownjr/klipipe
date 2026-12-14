# Changelog

## v0.4.0 beta

- Ship PHASEGLASS, the read-only Neon Deck with thermal scopes, job and connection views, live observation, a command catalog and local Afterimage comparison.
- Include the cross-client observation mode from the unreleased v0.3.0 iteration below.

- Add bounded, session-only command recall and draft restoration on a shared interactive terminal.
- Offer read-only command completion on Tab, with explicit suffix insertion and a bounded lookup on the existing connection.
- Redraw the prompt when live responses arrive or the terminal resizes. Redirected input and machine-readable output keep their existing behavior.
- Escape control characters in peer-supplied terminal diagnostics and reflow narrow help.

## v0.3.0 beta (unreleased)

- Add the opt-in, read-only `--observe` session for inferred command-history records and separate live responses.
- Keep payloads private by default and offer bounded, escaped text through `--show-text`.
- Provide a distinct versioned JSON Lines schema and mark detectable history discontinuities.

## v0.2.0 beta

- Capture four Klipper G-code mode and override fields with the read-only Afterimage `modes` preset.
- Compare portable snapshots offline with distinct equal, changed, and incomplete outcomes.
- Include a simulator reproduction and exercise for diagnosing macro state leaks.

## v0.1.1 beta

- Show a compact KliPipe connection header and prompt on terminal stderr, with a single startup line and a three-column prompt in panes of 40 columns or fewer.
- Honor `NO_COLOR` and terminal capabilities for session and diagnostic styling. Help, JSON Lines and console output stay free of Klipipe color codes.
- Group help by session, connection and output, with short examples or a compact key reference. Apply terminal resizing at the next prompt and finish the prompt line cleanly on EOF or interruption.

## v0.1.0 beta

First official release candidate, based on accepted internal v0.4.0. The earlier v0.1.0 through v0.4.0 labels identify unpublished development iterations. Historical qualification records keep those labels.

- Install the `klip` console command from a Python wheel, source distribution, or checkout using pip or pipx.
- Send UTF-8 G-code via Moonraker with a quoted argument, redirected input, or interactive input. Follow the shared console without submitting G-code.
- Use JSON Lines to distinguish broadcasts from a matched result, including confirmed completion, definitive failure, and an unknown execution outcome.
- Use a deadline, authenticated WebSocket, or TLS as the workflow requires. A submitted script is never automatically replayed.
- Handle console output with byte-bounded buffering, batched writes, an incomplete-output marker, and a best-effort JSON result on stderr when stdout cannot deliver it.

See the [release notes](docs/releases/v0.1.0.md) for evidence and remaining limits.

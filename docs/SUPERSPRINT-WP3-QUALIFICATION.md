# Klipipe Supersprint WP3 · Terminal hardening

WP3 starts at `5eba2f64051d6730128031d337ac2c454cd717b0`, draft WP2 #18. The exact source and artifact input is `de3e3b5741f5e4a3f8f7a51c8d21f785505fffc9`, tree `8ec8f3cf3541d7ae22afd2253ab84b4c73958d47`. The stacked terminal branch preserves the frozen observation candidate at `b03c46084ef0f8fe8def960ceb5759c06712c62d`.

## Issue #11 · Terminal diagnostic boundary

Before the changes, a synthetic matched RPC rejection placed its supplied CR, LF and Unicode isolate directly on terminal stderr. The same rejected command still returned 5 with empty stdout. The revised terminal path masks configured credentials before rendering, keeps useful Unicode printable, escapes control and formatting characters, and bounds displayed code and message independently. Color selection remains separate. Redirected diagnostics keep their existing representation. The stdout console and structured events retain their accepted content and status meanings. Read-only snapshot and observation rejections keep their existing bounded representation.

Fixtures cover ANSI and OSC markers, C0 and C1 characters, CR and line separators, bidirectional controls, a lone surrogate, ordinary Unicode, oversized messages and code, masking across the clip, and authorization rejection. The terminal-versus-redirected comparison includes JSON mode. The console stdout stream and terminal capabilities retain their existing trust boundaries. [Issue #11](https://github.com/danielbrownjr/klipipe/issues/11)

## Issue #13 · Narrow help

Before the changes, 12-, 16- and 20-column samples had 35, 26 and 10 over-width records. The parser already accepted abbreviated switches when unique. The presentation now follows that behavior for the unlisted layout override, without publishing it in ordinary help. Below 24 columns, help reflows text while preserving whole option names. An individual switch longer than the display can wrap on the screen. Redirected help and usage errors retain their previous behavior.

| Columns | Over-width rows before | Over-width rows after | Longest candidate row |
| ---: | ---: | ---: | ---: |
| 12 | 35 | 4 | 21 |
| 16 | 26 | 2 | 21 |
| 20 | 10 | 1 | 21 |
| 24 | 0 | 0 | 24 |
| 28 | 0 | 0 | 27 |
| 32 | 0 | 0 | 31 |
| 40 | 0 | 0 | 39 |
| 80 | 0 | 0 | 79 |
| 120 | 0 | 0 | 87 |

Remaining over-width rows are intact option names longer than the viewport.

Missing terminfo and NO_COLOR left output plain. Local PTY tests also exercise active resize and compact mode. The harness drains output while waiting for the terminal process. Darwin’s controlling-terminal drain is an identified earlier portability distinction, with the upstream source and historical CI retained. There was no native macOS WP3 run. [Issue #13](https://github.com/danielbrownjr/klipipe/issues/13) · [argparse option abbreviations](https://docs.python.org/3/library/argparse.html#allow-abbrev) · [Darwin terminal drain path](https://github.com/apple-oss-distributions/xnu/blob/xnu-11417.140.69/bsd/kern/tty.c#L1762-L1792)

## Qualification

- Installed wheel, Linux x86-64 CPython 3.10.22, websockets 16.0. PASS, 183/183 in 91.170 s.
- Installed sdist, Linux x86-64 CPython 3.14.4, websockets 16.1.1. PASS, 183/183 in 99.787 s.
- Focused previews passed the narrow-help/terminal group (22/22), seven diagnostic PTY cases on 3.10, and 67/67 combined PTY/CLI checks on 3.14. The frozen runtime reproduced failures in both new suites. Redirected baseline controls passed.
- Both installed distributions passed help/version, dependency integrity, license, entry point, installed source comparison and digest checks.

| Artifact | Size (bytes) | SHA-256 |
| --- | ---: | --- |
| SHA256SUMS | 184 | `df0549bf1cfdd7ad07a19dc20f3e39b4335c3f96bb32593cf6a6dfcc4b03db4d` |
| klipipe-0.3.0-py3-none-any.whl | 40,709 | `3c75a76deb44c8f5296215536358b584d64734a89aa815c7e3ddc6a3a42846cf` |
| klipipe-0.3.0.tar.gz | 209,426 | `a87393ecf010f07324c0f8bfd6e445dd51af3f1e6fa318f1858d4b66f2e7d38f` |

The Git archive embeds the qualified commit and has SHA-256 `d99525939748ba1038f8efba2b45cae0bf571a5700357c343ebd102bb78c7507`.

Local evidence supports focused review of the diagnostic display boundary and parser/help separation. Hosted macOS and native ARM gates remain pending. No hardware, hosted CI, release, merge or issue closure occurred.

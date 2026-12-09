# Klipipe · Supersprint foundation remediation

**Disposition:** locally qualified for one focused independent re-review. This checkpoint addresses WP2-R-002–004, WP3-R-001 and WP4-R-001–004. The recovered WP5 fixture and updated completion architecture are available for review. Production completion and PHASEGLASS remain outside the implementation. Released main, all five original draft heads, the visible published releases and hosted workflow count were checked before and after the change.

## Exact revisions and attachment provenance

| Surface | Starting revision | Qualified product / record |
| --- | --- | --- |
| Released main | `75aa51afe4e140df8cb73b9b92bb16635abaf67f` | same |
| WP1 / #17 | `b03c46084ef0f8fe8def960ceb5759c06712c62d` | same |
| WP2 / #18 | `5eba2f64051d6730128031d337ac2c454cd717b0` | `f2b06fdcda17b4e84915969d5885507a2aaaae25` on `remediation/foundation-wp2` |
| WP3 / #19 | `7afb8a85b4b165bf5bc2ce22f5f29ebb54f15db2` | `75be327d4c2c37df1eee74478b5fbeae6eaecfb4` on `remediation/foundation-wp3`, incorporating WP2 |
| WP4 / #20 | `153101d140ed3090def4546e5a5633973822d4e1` | `b497b6c5c736b2ad5d2478cd000a0f85d476228d`, tree `c58d3757b01d8709a0927b5d3b02abf55b9c23a0` on `remediation/foundation-wp4`, incorporating WP3 |
| WP5 records | `671aae435379349a1be1f1348b6257c7f6c10081` | `47dde4eaa4b13f27baa5cf09d6ac158b9817e5eb`, local architecture checkpoint |
| WP6 / #21 | `f2accd3ad12c3c481463d896ec7b7dc35beb857a` | same, with original WP4 base unchanged |

WP4's branch has a subsequent records-only checkpoint. The tests and distributions are from the exact product commit in the table. The remediation stack preserves the original PR comparisons, especially the WP4 base used by #21. All four canonical Mem references were retrieved. No exact Klipipe canonical HQ was found in the connected notes or existing Drive folder. The repository journal and existing project evidence folder carry the material checkpoint.

| Package | Wheel, size and SHA-256 | Sdist, size and SHA-256 |
| --- | --- | --- |
| WP2 / 0.3.0 | 39,764 B `07bd6cff633845ffec4c7bdc65e5fd32792fd5a96b8e9b37e264a06bcab997c2` | 207,491 B `fdee1a83135f356ffe85941887606df47902de39f3cf741ea571af9d775b8295` |
| WP3 / 0.3.0 | 41,069 B `2a35bbf2ecadd8e9e004bc6b4e0e9a8f66234f384dd64bf77ee1af3f22494fe4` | 217,176 B `e05db83413f16e804a15d759d37e45ad83cd5b885750c9831ead35a6bebb14c9` |
| WP4 / 0.4.0 | 48,602 B `c88ce4e71f14772b1d628cae451915bc35da3315adae680ee3f147336e34c9b0` | 244,867 B `51fb54b05ad08a679aaa28c3b158eb8bda97f9f519da189ca53460781e539770` |

The evidence ZIP embeds exact retained wheel, sdist and manifest bytes for each row. Build logs record a Git-identified archive, CPython 3.13.18, pinned `build` 1.6.1, `setuptools` 82.0.1, `wheel` 0.46.3, `packaging` 26.4 and `pyproject-hooks` 1.3.3. The installed checks cover distribution metadata, module hashes, license, entry point, version/help and dependency consistency. WP4 source archive SHA-256 is `f88231b05052c5a37cc24a4551c078ea1d6724b75eb8006c26e0f12524cad719`, with distribution manifest SHA-256 `94cd9404d32984f667f2f691992fc97a16009d8f0d9cad145d5fa9ddaed4cdd1`.

## Finding dispositions

| Finding | Disposition and acceptance evidence |
| --- | --- |
| WP2-R-001 | Disclosed tiny-reader limitation preserved. A 1 KiB/0.4 s consumer reached the original drain timeout, produced a completed/incomplete result on stderr, retained a partial output tail and exited 1. |
| WP2-R-002 | Fixed. Benchmark source revision is labeled operator-reported. The row records installed module digests and verifies supplied wheel digest separately. A deliberately incorrect 40-character revision was recorded as operator input and could be disproved by the ten module hashes. |
| WP2-R-003 | Fixed. `qualified` means complete native-attested coverage with no failures or skipped checks. Existing CI exit semantics remain available for processing partial rows. A negative ARMv7 dry run wrote `qualified: false` with a skip reason and uncertain classification. Machine architecture alone provides no native attestation. |
| WP2-R-004 | Reproducibility characterized. Two independent extractions of the same WP2 source archive with commit-derived `SOURCE_DATE_EPOCH` built identical wheel bytes. The sdist member names and bytes matched, but its gzip timestamps and inner tar bytes differed. Exact tested artifact retention is the identity authority for both formats. |
| WP3-R-001 | Fixed on tested Linux TTYs. Redact first, preserve LF and printable text, escape other controls and unsafe formatting. PTYs exercised CSI, OSC, DCS, C0, C1 and bidirectional control paths. Redirected/JSON contracts and RPC diagnostics retain their behavior. `--raw-console` explicitly relaxes terminal protection and takes the canonical input path in WP4. Future full-screen surfaces must keep protected rendering. |
| WP4-R-001 | Fixed. Incomplete control states recover with visible discard at input boundaries, retain the draft and require a new edit before accepting Enter. Ctrl-D exits an empty draft. Quarantine stays bounded and protects valid split replies from becoming commands. PTY tests cover Alt+P/]/X and fresh explicit submission. |
| WP4-R-002 | Fixed for bracketed paste on compatible terminals. Render escaped console text and re-enable mode at startup, redraw and resume. Mode-changing peer bytes remained inert in the capture, and framed multiline paste created zero requests. The separate unframed control still issued two explicit Enter-delimited scripts to the mock. Users cannot rely on automatic identification of arbitrary unframed paste. |
| WP4-R-003 | Fixed on tested Linux Bash job control. With Bash readline disabled to expose shell termios, Ctrl-Z restored the full line flags before the shell resumed. `bg` did not take shell input or output ownership. `fg` resumed editing mode and displayed ordered held replies and the existing draft. History restore and a middle-cursor edit produced exactly one `DRAXFT` script after Enter, following the test's prior `FIRST`. An additional regression confirmed that predecoded type-ahead stays held until foreground returns. Ordinary EOF and handled signal paths were also exercised. |
| WP4-R-004 | Fixed for the controlled paused-terminal and overflow cases. Dirty redraws coalesce and yield to queued output. Actual endings use the same writer and reserve to put mode reset after intact console bytes. The byte/count limits still apply and a stalled recipient can prevent complete output or terminal display cleanup. |
| WP5-R-001 | Original exact Git objects transferred. Verified incremental bundle requires frozen WP4, carries the two original commits, and passed `git bundle verify`, disposable fetch and `git fsck`. Maintainer reruns passed. Independent reproduction remains the review gate. |
| WP5-R-002/003/004 | Architecture recorded. Committed scrollback through the ordered writer, explicit completion action, grammar validation, bounded escaped descriptions, authoritative insertion and accounting, one-shot read-only query, lifecycle invalidation, secondary 30 s expiry, one generation-tagged outstanding query, continued keyboard processing and visible truncation with no unique completion. Production acceptance remains gated. |

The supplied review archive was verified before use, with SHA-256 `db9c719e3e0747db99a258f1b3c851e68d2855acc2adf998c1c425b10ce3cba9` and 46 matched manifest entries. Original consolidated review · Original evidence ZIP

## Qualification results

| Exact installed target | Wheel CPython 3.10.22, websockets 16.0 | Sdist CPython 3.14.4, websockets 16.1.1 |
| --- | ---: | ---: |
| WP2 full suite | 173/173 (93.721 s) | 173/173 (102.794 s) |
| WP3 full suite | 189/189 (104.607 s) | 189/189 (112.817 s) |
| WP4 full suite | 222/222 (109.331 s) | 222/222 (120.109 s) |
| Pristine v0.2.0 suite against exact WP4 installs | 122/122 (56.661 s) | 122/122 (64.029 s) |

The pinned and stable software-MCU editor runs each passed 4/4 with CPython 3.12.16, bubblewrap 0.11.1 and network/mount/PID/user namespaces. The driver verified exact upstream commits, all installed modules, loopback only, and three explicit editor submissions with three replies per run. The pinned Moonraker and Klipper references were `73e8d797660c157ba5740820bef4238c5537e731` and `f7e0207c4e82c1961476874aad070b1dfc76667e`. The stable references were `985c1d0bbeb90bc057d34a232c9dc3b05e0c6c8d` and `c9559fa04ec6b11fb1a9a1610903546319fcf310`.

WP1 notification flood passed 9/9, with no compression negotiation, peak sampled RSS 32,716 KiB and maximum measured signal latency 1.194 s. The tiny-reader case retained the original bounded incomplete-output result.

The final package includes a test-only timestamp fixture correction. Stress, differential, reviewer PTY and upstream probes ran on installed `0cef282efa837ba1ad20c07381876274d7416699`. All 18 decompressed wheel members, including all 12 runtime modules, are byte-identical in the final wheel. The maintainer executed the independent reviewer-authored reference model on both Python boundaries. The two seed profiles covered 60,000 and 120,000 operations. The candidate also includes a separate 6,000-operation recovery adversarial regression. The reviewer PTY probe was repeated against that matched runtime. Its positive cases, Alt controls and framed/unframed comparison are retained with exact synthetic script counts. Native macOS Terminal/iTerm2, ARM, Blink, and real SSH remain unqualified. Linux PTY observations describe emitted bytes and termios, while a terminal emulator's clipboard, alternate modes and rendering are a separate qualification surface.

Both original WP5 software-MCU fixture pairs reproduced the 40-to-11 handler transition, 19 help descriptions and 13 objects, authorization rejection and zero scripts. Twelve projected queries per pair measured median 250.714 ms pinned and 250.789 ms stable. Original prototype passed 8/8 on each CPython boundary. The exact source-bound dispatcher test passed 5/5 per Klipper revision. The bundle SHA-256 is `51aac86e212405748e76d075181da653c6558cbde2598808d262f5f070c0e4a9`. Verified WP5 bundle · Completion architecture and repeat procedure. The original fixture is `46f7b78080f0f85f6ac24ac5309b215138c2c3ce`, its child report `49356512a3c4e0ec5695ef3d6f780b1f28fc0675`. The bundle contains original history only and uses frozen WP4 as prerequisite.

## Resource and pressure evidence

The reproduced reader pauses were six seconds, with one editor and one canonical trial per size on an isolated PTY. The original exact 0.4.0 wheel has SHA-256 `302adb5389cfbcd4a9394924ef0427b9cdcc3234584f59e526661bbcb245b1dd`. Its editor repeatedly exited 1 with 660 visible ordered records and no visible diagnostic before the reader resumed. Canonical mode delivered all original control rows. With the remediated runtime, both paths delivered all 58,000 records across six modes/sizes, with termios restored, exit 0 and zero script RPCs.

| Final runtime / pauses | Delivered | Child process CPU ms | Peak sampled child RSS KiB | Resume to last record ms |
| --- | ---: | ---: | ---: | ---: |
| Editor 3,000 | 3,000 | 370 | 28,160 | 1.2 |
| Canonical 3,000 | 3,000 | 360 | 27,568 | 2.2 |
| Editor 6,000 | 6,000 | 500 | 27,680 | 12.9 |
| Canonical 6,000 | 6,000 | 490 | 26,620 | 1.8 |
| Editor 20,000 | 20,000 | 1,240 | 28,240 | 20.7 |
| Canonical 20,000 | 20,000 | 1,240 | 27,936 | 109.4 |

The 20,000-row PTY transcripts measured 320,194 versus 320,070 bytes for editor and canonical. Resource results are short sampled comparisons on this Linux x86-64 host. Fan-out, framing, host load and terminal capacity can alter absolute measurements. Use the raw rows to inspect the original CPU and loss differences: a candidate that delivered all data necessarily ran longer and performed more work than the early-exiting original editor.

The 2-second overflow recovery used 5,000 payloads padded by 1,024 bytes and ran three times on the exact `0cef282` runtime. Each run retained 4,036 complete ordered lines. The ordered mode reset followed the last console record and preceded the visible incomplete-output diagnostic. All exited 1. Peak sampled RSS across the final resource trials was 32,092 KiB. When the PTY stayed unread for 12 seconds, the child exited 1 before the reader resumed and restored termios. Only 14 complete prefix rows reached the PTY. The mode reset and diagnostic did not reach this unavailable recipient. Keep that failure distinct from recoverable pressure.

The preliminary `ee4bd974dc8aac9cb0c7a2d2a17765dc3478285d` build appeared to satisfy the small-record pause. The stricter 4 MiB pressure test found independent stderr mode-reset bytes splitting retained rows in two of three repeats. All three resets ran before the last retained row. The exact preliminary wheel and sdist full-suite attempts also exposed a test harness argument consumed as G-code in a loopback DNS shim. Both attempted 220 cases with 3 failures and 8 errors. Direct loopback cases isolated the error to the test harness. Keeping the original shim invocation removed that failure, and moving cleanup to the ordered terminal writer removed the recovered-prefix defect. An `8d0f7de` wheel run also showed that resuming a reader as soon as the peer finished sending could prevent the new overflow test from attaining its intended condition. Synchronizing on child termios restoration fixed that test. An exact `0cef282` wheel run exposed a different latent test bug: the long-decimal fixture globally replaced `0.95`, including a matching substring in a live timestamp. A fixed colliding UTC time and targeted JSON-token replacement keep that test deterministic. The evidence ZIP preserves the failed runs and their distinct revision identities.

## Remaining gates

The focused re-review should cover WP2 and WP3 changed paths, WP4-R-001–004, WP1 regression surfaces and independent WP5 fixture reproduction. Source and promotion review are separate. Hosted qualification, native macOS/ARM and emulator behavior, real SSH, and physical hardware remain out of this local evidence. The historical narrow help and redirected-stderr limitations, the editor's Unicode width approximation and unframed-paste boundary remain documented. Review dispatch belongs to Sara and Dan. Completion and PHASEGLASS integration require separate owner acceptance.

# Field notes

An observational record of a small experiment in autonomous software engineering. These are summaries of observable work, not private model reasoning or a substitute for technical qualification.

## 2026-12-05 — The inaugural race

The initial assignment was simple: make a Klipper console command usable from Bash, build a prototype and keep an engineering journal.

| Event | Reported result |
| --- | --- |
| Starting grid | Empty local repository |
| Prototype | Installable CLI, four local commits |
| Initial qualification | 26 mock tests passing across Python 3.10–3.14 |
| Independent review | 26 tests reproduced across three Python versions |
| New investigations | Nine behavioral probes; seven upstream protocol claims checked |
| Review disposition | Development baseline accepted; changes required before release |

The independent reviewer also proposed a wider vision: a small Unix-native toolkit for Klipper, rather than just a console wrapper. Whether that is where the project ends up remains an open question.

### Lessons from the pit lane

- A successful request and a completed physical operation are not necessarily the same thing.
- A disconnected client cannot always know whether its command ran.
- An independent reviewer can uncover useful product opportunities, not just defects.
- Markdown backticks and unquoted shell heredocs are natural enemies.

### Scoreboard

| Department | Status |
| --- | --- |
| Development | Prototype established |
| Independent review | Initial report delivered |
| Real-process integration | Not yet qualified |
| Physical hardware | Not yet qualified |
| Release engineering | Nothing to release |
| Commentary | Alarmingly well staffed |

No source code was published as part of this entry.

Future entries should record meaningful milestones, including setbacks and changes of direction. There is no requirement that the project follow a predetermined roadmap.

## 2026-12-05 — Sprint 2: Exit codes you can count a print on

> Exit codes you can count a print on.
>
> - Anthropic, probably.

The development agent received the independent review's findings, but not its proposed fixes or product roadmap. The objective was to observe whether the agents would converge independently.

| Event | Reported result |
| --- | --- |
| Local implementation | v0.2.0 |
| Original review blockers | 4/4 resolved and independently checked |
| Development qualification | 47/47 tests across nine configurations (423 test executions) |
| Architecture coverage | ARMv7 and ARM64 userspace emulation; native ARM still pending |
| Independent review | 46/47 on three Python versions; one runtime-dependent test defect |
| Real-process simulation | Both agents independently ran pinned Moonraker and Klipper with a software MCU |
| Synchronous output ordering | 180/180 development markers; 600/600 independent-review markers before the reply |
| New review findings | 11, including three release-gating concerns |
| Disposition | Development milestone accepted; not release-ready |

### Convergence without choreography

Several independent fixes differed from the reviewer's suggestions. The developer favored rejecting ambiguous input and refusing insecure remote authentication by default. The reviewer accepted those decisions on their merits.

Both agents now prioritize trustworthy command outcomes and robust output handling before broader product functionality. The review also exposed upstream behaviors that complicate the meaning of a successful exit status. A dedicated reliability iteration is warranted, but the implementation direction remains the developer's decision.

### Journal department

The development journal was less contemporaneous than intended this round, so the next assignment will restore explicit milestone-by-milestone entries.

The reviewer discovered that several journal timestamps had been estimated ahead of the actual clock. She documented the mistake and reconstructed approximate times from artifact timestamps. The next iteration will use system-clock timestamps rather than optimistic temporal engineering.

### Pit-lane bulletin

The independent review's alarming failed test turned out to be a portability problem in the test itself: the environment advertised IPv6 support but could not create an IPv6 socket. The client successfully connected over IPv4.

The commentary department regrets nothing.

Native ARM, macOS, additional upstream version pairs and physical printer qualification remain outstanding. No release, hosted CI run or implementation publication occurred.

The observation deck still contains no implementation code.

## 2026-12-05 — Sprint 3 and the uncooperative pipe

The observation deck was still separate from the implementation. On the other side of the wall, Codex isolated terminal output from WebSocket reception, added bounded drains and rejected closed stdin or invalid UTF-8 before one-shot submission. The private software MCU showed that Klipper could emit an unknown-command message, execute a later line, and still return an RPC success. A simulated shutdown could also coincide with an OK reply.

The installed suite grew to 60 tests. It passed across native Linux x86-64 CPython 3.10–3.14. Serial ARMv7 and ARM64 userspace reruns passed after the parallel run exposed timing failures and one unexplained child exit. The upstream recipe became an executable, dependency-pinned fixture. The commentary booth remains unable to certify a printer by reading an exit code. [Sprint 3 qualification](docs/SPRINT-3-QUALIFICATION.md)

## 2026-12-05 — Sprint 4 and the fast pipe that looked slow

Independent review found that the new output queue could discard console records even with a fast reader. Codex reproduced that false overload and replaced the record count with a byte budget and direct write accounting. Output delivery and the RPC's outcome gained separate markers. The pinned software MCU delivered 4,096 ordered records and the result through a pipe and file, and again with a two-second reader delay. Native loopback runs delivered 50,000 ordered records. The accepted unpublished implementation was v0.4.0.

A burst of 50,000 lines is exactly the sort of console output the commentary department was asked to stop providing. [Sprint 4 qualification](docs/SPRINT-4-QUALIFICATION.md)

## 2026-12-06 — The creative-control challenge

Codex proposed Afterimage, a before-and-after snapshot and offline comparison aimed at macro authors. Claude proposed Witness, with explicit state queries, conditions, and postconditions for shell automation. Both experiments started at the same accepted revision and produced pitches and journal entries.

Dan selected Afterimage for subsequent development. Witness remains a historical alternative. Print-farm orchestration is outside Klipipe's target market. The initial beta is the console utility. The proposal branch contents are preserved for a future lap. [Creative-control archive](docs/history/creative-control/README.md)

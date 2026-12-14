# PHASEGLASS read-only transport

[domain contract](WORKBENCH-DOMAIN.md)

## Ownership

Create one `ObserverTransport(url, store)` for one worker event loop. Its
async `run()` owns the dedicated Moonraker socket, reader and single RPC
slot. The classic console uses its own connection. The worker publishes
immutable domain snapshots through `StateStore`; readers can call
`store.snapshot()` directly from another thread. No network call runs
inside a store lock.

`stop()` is thread-safe and idempotent. It cancels a pending connection,
read, idle wait or retry sleep, publishes disconnected state before
closing I/O, and clears any scheduled retry time. The worker owner awaits
`run()` before closing its event loop. A cooperative shutdown uses the
existing one-second WebSocket close timeout. This boundary does not cover
a blocked renderer or a stopped interpreter.

The existing endpoint validation, authentication source, authorization
probe, TLS verification, no-proxy policy, redirect refusal, and 1 MiB
incoming message limit apply. The timeout defaults are five seconds for
an open or a read. Protected connections require TLS unless the host is a literal loopback IP address. The PHASEGLASS
launcher has no cleartext override. Peer state is ignored until the matching authorization
reply contains an integer WebSocket ID.

## Read policy

| RPC | Exact parameters or construction rule |
| --- | --- |
| `server.websocket.id` | `{}`. Validates the authorization probe; the ID is not displayed. |
| `server.info` | `{}`. Consumes only the lifecycle state. |
| `printer.info` | `{}`. Consumes only software version, if supported. |
| `printer.objects.list` | `{}`. Once per applicable ready Klippy generation. |
| `printer.objects.query` | `{"objects":{"heaters":["available_heaters","available_sensors"]}}` when the heater registry was listed, or `{"objects":{"gcode":["commands"]}}` for the on-demand catalog. |
| `printer.objects.subscribe` | `{"objects": projection}` constructed by the generic provider from bounded, admitted capabilities. Only the single claimed subscription owner receives this operation. |
| `server.gcode_store` | `{"count":128}`. Exact numeric decoding is scoped to its matched successful reply. |

Ordinary read admission rejects subscribe and all unlisted RPCs or
parameter shapes, including actuation, configuration, macro variables,
file operations and service management. It exposes no arbitrary
endpoint method or command queue. The [catalog view](WORKBENCH-VIEWS.md#controls) uses the configured read projection. Afterimage comparison reads local files.

The driver gives a pending ready generation and its projection priority
over the one-second observation history poll. It skips elapsed poll
ticks instead of queueing catch-up work. There is one current call, one
coalesced projection selection and one wake signal. Each RPC gets a
finite absolute deadline at admission. The reader processes notifications
in receive order while a call is pending. Existing classic method-only
notification callbacks keep receiving the same delivery order and data.

## Subscription and lifecycle

After authorization, read the initial Klippy state. A ready generation
discovers stock objects and the supported heater registry and subscribes
to the generic projection. Klippy ready, shutdown and disconnect
notifications create generation transitions without reopening an
otherwise healthy Moonraker socket. Before a current, ordered
`webhooks.state` reports a different lifecycle, the old view is
invalidated and the mixed-state packet is dropped. Identity changes use
the masked software version. Link loss independently clears current
Klippy health and keeps previously reported values only as stale data.

The worker can call `select_objects(frozenset(...))` to narrow admitted
entities and status groups. Passing `None` selects all discovered
generic capabilities. The owner forms one bounded projection from the
selected capabilities and keeps `webhooks` when available. Unknown or
already-covered requests leave the wire projection unchanged.

The ordering fence is the matching successful subscribe reply in the
reader's receive turn. The owner clears the old active baseline before
subscribing, discards status deltas until the fence, and rejects an
obsolete (connection generation, Klippy generation, projection epoch)
callback. A delta already queued after the matching reply is processed
against the newly installed baseline. Regressive Klipper event times
and contradictory frames containing excluded discovered objects are
discarded. Ordinary unknown vendor fields are outside the generic
projection. The wire supplies status and eventtime, with no epoch or
correlation field for notifications. An overlapping packet deliberately
sent out of the pinned server's order with a current-looking eventtime
is indistinguishable on the wire. The implementation relies on the
pinned server's ordered delivery and makes no stronger attribution claim.

Moonraker's outgoing writer queues each socket's responses and
notifications. Its Klippy request handler removes the previous
per-connection projection, computes the union sent to Klippy, and
installs the replacement projection after pruning. The local ordering
test models that behavior. One-shot reads do not take subscription
ownership. See pinned Moonraker
`73e8d797660c157ba5740820bef4238c5537e731`,
`moonraker/common.py` and
`moonraker/components/klippy_connection.py`.

Authorization enables monotonic connection-activity timestamps for
valid received frames. Field timestamps change only on a corresponding
status update. Quiet unchanged fields stay current until the applicable
generation or link ends. The domain and view reserve `LINK_UNHEALTHY`.
The production transport does not emit it. In the final review's
frozen-peer test, the bounded history poll and its read deadline
detected link loss, producing a disconnected state and stale telemetry
approximately 5.5 seconds after the peer froze. WebSocket keepalive
provides a slower backstop. The observed detection interval depends
on the peer, link and timing of the poll. None of the states is a
claim about physical printer safety.

## Observation and reconnect

The observation feed shares classic Klipipe's 128-record,
occurrence-aware history reconciliation. It establishes an initial
baseline, preserves detectable gaps and exact time strings, and keeps
independent live responses separate from inferred commands. Workbench
events contain metadata by default; the internal
`show_observation_text=True` option permits bounded excerpts. The
configured literal credential is masked before escaping and clipping.
Each generation discards its old history comparison window and the
256-event domain ring retains the latest normalized records. Observation
is best effort and does not identify who submitted or executed a command.

A lost socket invalidates telemetry before transport cleanup. Retriable
failure starts a fresh connection attempt after exponential delay with
base intervals 1, 2, 4, 8, 16 and 30 seconds, positive jitter up to 25%,
and a hard 30-second maximum. The counter saturates and its scheduled
monotonic time is exposed in snapshots only while waiting. A session
authorized for at least 30 seconds resets the short-failure streak.
Fatal framing and protocol errors close that socket and use the same
delayed policy. Authorization and TLS verification failures terminate;
rejected remote cleartext policy stops before dial. Each successful
reconnect probes authorization, discovers independently and builds a
fresh baseline. Nothing is replayed.

The observer worker has no terminal ownership. The released
[workbench shell](WORKBENCH-TERMINAL.md) hosts it separately and consumes
immutable snapshots while terminal operations are delayed.

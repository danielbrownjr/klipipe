# PHASEGLASS domain core

The internal workbench accepts supplied discovery and projected status data. It
uses one generic provider and publishes immutable snapshots. The domain does
not open a printer connection or own the terminal. The original Neon
demonstration at `1929580dd8954a6616f26422e54c135ce3de5117` supplied the bounded
history and event-ring pattern. The demonstration and its launcher remain
experimental.

| Module | Responsibility |
| --- | --- |
| `_model.py` | Immutable generation, capability, entity specification, field and update values |
| `normalize.py` | Validation of supported fields and bounded, credential-masked peer text |
| `provider.py` | Generic object admission, projection and normalized baselines or deltas |
| `state.py` | Connection and Klippy lifecycles, freshness, histories and snapshot publication |
| `events.py` | Bounded generic event kinds and a count for unrecognized input |

## Discovery and values

The provider admits up to 32 distinct generic entities in discovery order.
Extruders, heaters, sensors and fans retain their discovered object identities
and kinds. Fixed status groups provide print and layer status, separately
sourced file and display progress, generic motion and the commanded extruder,
Klippy status messaging and idle state. Supplied heater and sensor registration
metadata can corroborate generic names that the object list contains.
Unsupported objects and fields stay outside the projection. Rejected or excess
supported identities set the capability's limited indicator. Labels and object
identities are separate fields. The provider excludes unsafe lookup names and
names containing the configured credential. Relations are empty on generic
entities and provide an internal seam for later providers.

Values preserve a source, receipt time and generation. Supported fields start
`UNKNOWN` until a baseline arrives. A field missing from a present baseline
object is `ABSENT`. An object missing from a baseline is still `UNKNOWN`.
After discovery, lookups outside the capability projection are `UNSUPPORTED`.
A present invalid value is `MALFORMED`. Valid values are `REPORTED`, and the
model can carry an explicitly computed `DERIVED` value with its own source.
Omission in a delta preserves the previous field, including the sibling layer
value in a partial `print_stats.info` update. Replacing the baseline replaces
the field states.

The normalization bounds are conservative representability limits, independent
of any printer's configuration.

| Fields | Accepted representation |
| --- | --- |
| Temperature and target | Finite numeric degrees Celsius, −273.15 to 2,000 |
| Fan speed, heater power and progress | Finite numeric fractions, 0 to 1 |
| Fan RPM | Finite numeric value, 0 to 1,000,000 |
| Print and total duration | Finite numeric seconds, 0 to 316,224,000 |
| Layer indices | Integers from 0 to 10,000,000 |
| Toolhead position | Four to sixteen numeric coordinates, each within ±100,000,000 |
| Homed axes | A unique lowercase subset of `xyz`, including the empty string |
| SD activity | A boolean |

Numeric fields reject booleans and values outside the bounds. Numeric values
are neither clamped nor defaulted. Optional null RPM, display messages and layer
indices are absent. The commanded extruder is a reported identity. Generic
state derives no conclusion about tool attachment, faults, slots or readiness
from its value or heater readings.

Peer display text is masked for the supplied configured credential, escaped by
the shared Klipipe policy, then bounded, including any clipping marker.
Filenames, identifiers, status messages and event text have explicit limits.
The source projection follows the pinned Klipper object definitions reviewed at
`f7e0207c4e82c1961476874aad070b1dfc76667e`. The synthetic U1-shaped fixture
uses fabricated values and names with the reported multiple-extruder shape,
including a warm non-commanded extruder. It provides no device qualification.

## Generations and freshness

A future observer supplies a monotonic receipt time at frame arrival and carries
the `Generation` token through discovery, normalization and publication.

1. `StateStore.begin_connection()` allocates a new connection generation.
   Later transport owns authorization and calls `set_connection` once the link
   is trusted.
2. Pass validated lifecycle changes to `set_klippy`. A change returns a new
   Klippy generation and invalidates current capabilities and the subscription
   baseline. A repeated state retains the current generation.
3. Derive capabilities with `GenericMoonrakerProvider.discover` and publish
   them with `set_capabilities`. Read the narrow `projection`. The future
   subscription owner supplies an initial normalized baseline via
   `provider.apply(..., baseline=True)` followed by `StateStore.apply`.
4. Normalize later deltas with the same generation. The store rejects an
   obsolete generation, a delta before a baseline, and backward receipt or
   Klipper ordering tokens within the current generation. Equal event times
   are allowed. Event time never supplies a wall-clock age.
5. Feed connection activity to `note_message`, including frames that do not
   change fields. Set link health explicitly based on transport evidence.
   An unhealthy link exposes last-known values as `STALE`. Recovery in the
   same generation can make unchanged fields current again. Connection loss
   clears current capabilities while retaining stale values until replacement.
   Link loss leaves current printer health unknown.

The latest field time and latest connection activity are separate. A healthy
connection can carry an unchanged field that was reported much earlier.
`Snapshot` has an immutable view; readers need no copy. The store protects
publication, timestamps and counters with one lock. Normalization and peer
text escaping take place before handing an update or event to the locked
publication path. There is no snapshot archive.

Each admitted thermal identity retains at most 240 samples. An unavailable or
malformed measurement gives a gap, and every sample records its originating
generation. Fans provide current state only. The 256-entry event ring accepts
console, history, lifecycle, connection and identity-change events. Unknown
kinds increment a bounded counter without storing their names or payloads.

## Stage 2 boundary

Keep network ownership on a dedicated observer connection. Stage 2 supplies
the validated lifecycle tokens, projected subscription baseline, receipt
timestamps and explicit link-health transitions. The transport should keep
old projection replies separate when replacing a baseline and route only
normalized updates through the store. The single subscription owner, RPC
method allowlist, reconnect and authentication policy, and real frame
limits belong to that stage. Stage 1 does not establish a renderer claim,
entry point, device or platform qualification.

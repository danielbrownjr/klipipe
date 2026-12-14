# WP6-U1 PHASEGLASS Deck Personalization

WP6-U1 gives the operator control over the thermal Deck in PHASEGLASS. The published v0.4.0 workbench already pages through admitted instruments and offers a focused scope. A large terminal can fit more instruments on the Deck, and operator ordering can make the most relevant instruments easier to find. The initiative preserves the workbench's read-only authority, themes, glyph handling and terminal lifecycle. [v0.4.0 Beta](https://github.com/danielbrownjr/klipipe/releases/tag/v0.4.0) · [Published workbench documentation](https://github.com/danielbrownjr/klipipe/wiki)

U1-A supplies the model and geometry resolver. U1-B integrates the responsive grid. U1-C adds in-session instrument settings in the development workbench. See the [Deck controls](WORKBENCH-VIEWS.md#controls).

## Requirements and delivery stages

| Requirement | Delivery |
| --- | --- |
| U1-001 Operator-selectable thermal grid columns and rows | U1-A validates an explicit grid. U1-B adds controls. |
| U1-002 Automatic three columns by two rows when the full Deck fits | U1-A resolves the target and fallback. U1-B integrates rendering. U1-E qualifies the default. |
| U1-003 User-defined ordering by stable entity identity | U1-A resolves ordering. U1-C adds editing. |
| U1-004 Pin thermal instruments toward the primary view | U1-A resolves pin priority. U1-C adds editing and communicates overflow. |
| U1-005 Hide and restore individual instruments | U1-A resolves visibility. U1-C adds editing and recovery. |
| U1-006 Persistent per-printer layout and instrument preferences | U1-D adds versioned local storage and printer profile selection. |
| U1-007 Compact and resize fallback with the preferred layout preserved | U1-A is pure. U1-B integrates runtime resize and focus. U1-E verifies actual clients. |
| U1-008 Existing acquisition, resource limits and observation authority | All stages keep the existing observer and transport contracts. |
| U1-009 Reset to automatic grid and default ordering | U1-A represents empty automatic preferences. U1-B adds grid reset. U1-C extends reset to all Deck preferences. |

## Current boundaries

- The observer owns its WebSocket and builds immutable [snapshots](../src/klipipe/workbench/state.py). The Deck uses admitted `Entity.object_id` values for histories and fields. The displayed label and upstream arrival order need not be stable.
- [Telemetry views](../src/klipipe/workbench/ui/telemetry.py) retain one compact scope plus a reading index and three wide scopes on the published baseline. The wide view reserves a separate band for job, link and activity panels. Focused scope and job details have independent drawing paths.
- [Workbench view state](../src/klipipe/workbench/ui/views.py) holds the current page, requested instrument identity, session grid, theme and disclosure controls. The view uses the layout resolver for navigation, its frame key and rendering. The frame key tracks the readings and histories visible in the resolved layout.
- The [terminal loop](../src/klipipe/workbench/app.py) supplies dimensions and owns refresh, foreground job control, suspend and restoration. The cover remains below 31 columns or 15 rows. The [screen](../src/klipipe/workbench/ui/screen.py) measures cells, caps the viewport and owns theme, ASCII substitution, escaping and clipping.

The personalization model belongs to the presentation layer. Its inputs are preferences, the current admitted entity identities and kinds, a requested focus and terminal dimensions. Theme, disclosure, connection status, event contents, filesystem storage and measurement values stay outside that calculation. The observer receives no layout commands.

## Preferred and effective layout

`klipipe.workbench.ui.deck_layout` keeps immutable `LayoutPreferences` separate from the effective result. A missing grid selects automatic layout. An explicit `Grid` permits one to three columns and one to two rows. Reject non-integer or out-of-range dimensions and invalid preference values. This caps geometry at six panes without growing the admitted-entity limit. The model bounds admitted entities and distinct preference identities to the existing limit of 32 each.

The preferred arrangement includes a canonical object-ID order, a pin list and hidden membership. Preferences may retain identities that are temporarily missing. Labels, old screen positions and connection generations are display data. They have no role in identifying an instrument. The model retains no snapshots, stores no values or histories, and performs no file or network operations. U1-D will validate persisted data before it constructs this model.

An effective layout reports the viewport strategy, actual pane rectangles, fallback reason, visible assignments and page information. It can be recomputed from identical input without side effects. Geometry uses actual display cells rather than the lengths of labels or the capabilities of the active theme.

### Responsive geometry

1. Clamp the viewport to the existing 512-column and 128-row presentation maxima. A viewport below 31 columns or 15 rows resolves to the existing cover, with no Deck rectangles. The terminal loop governs observer startup and the cover.
2. Below 68 columns or 20 rows, select the compact Deck with its single focused pane and separate reading index. Retain the preferred grid for later resolution.
3. In the wide Deck, reserve the first three rows for the header and the last two for the footer. Retain the existing lower band height of `max(7, min(14, (height - 4) // 3))` and separate the lower band from the pane grid. Fill the thermal region with one-cell row and column gutters. Assign remainder cells deterministically from the top and left.
4. A two-row grid needs at least eight rows per scope, allowing a border, measurement labels on separate lines, a plot and an age/scale footer. The full lower band needs at least 25 columns per potential slot so its three headings fit under the existing panel-title rule. Three such slots and two gutters require 77 columns. At 30 rows the thermal region has 17 rows available, which fits two eight-row scopes and their gutter. The first automatic 3×2 viewport is therefore 77×30.
5. If the preferred wide layout with two rows cannot fit, reduce its rows while preserving its column count. Automatic requests prefer 3×2 and fall back to a single wide row or the established compact strategy. The existing one-row wide tier remains available from 68×20. The resolver records the fallback reason and leaves the preference intact. A larger viewport restores the preferred grid on its next evaluation.

Keep the grid dimensions fixed as its page fills. Empty slots have no entity assignment. With a partial page, absent pinned entities and unused slots do not manufacture samples or extra panes. With an empty Deck, the renderer shows waiting or unavailable status within the available geometry. The capability registry determines lower-panel eligibility. Renderer qualification must verify cell clipping and heading placement at every threshold before the new default is released.

### Ordering, visibility and focus

1. Consider only the admitted entities in the shown snapshot. Apply the hidden set first. Hiding a pinned or ordered entity suppresses it while retaining the saved intent.
2. Put present pinned thermal instruments first, in saved pin order. Then use the explicit order for listed eligible identities, followed by the remaining instruments in default order. Default order is thermal before fan, with a lexical identity order within each group. Existing admitted fans remain reachable through Deck paging and focused scope.
3. Partition the ordered eligible identities into pages of the effective grid's capacity. Assignment is row-major and zero-based. A pin can occupy one position, even when it also appears in the explicit order. More pins than first-page capacity continue onto later pages. Compact mode shows one scope and keeps the bounded reading index.
4. A selected eligible identity anchors the page and focus even if its ordinal or page changes on resize. If that identity is missing or hidden, use the first eligible identity as the effective focus. If none is eligible, focus is empty. The resolver does not rewrite the requested anchor. The view controller can keep a missing identity so it regains focus on return, or replace it on an explicit navigation action.

If discovery order changes, identical admitted identities and kinds yield identical Deck order. A pinned instrument that disappears keeps its preference and rejoins the same priority group on return. A newly admitted identity is inserted by the default tie-breaker unless it already has a preference. Restoring a hidden instrument restores its saved priority. An instrument that remains in the snapshot with stale fields retains its position and uses the existing stale presentation. If it leaves the snapshot, it is treated as missing. Connection changes never reset stored intent.

## Implementation and acceptance

### U1-A · Layout model and geometry

Deliver validated preferences, deterministic ordering, grid geometry, cover and compact fallback, selected-ID paging and stable pane assignment. Share existing geometry bounds and primitives where they preserve qualified behavior. Keep model dependencies limited to the presentation contracts and admitted domain identities. Leave controls, persistence and activation of the new layout for later stages.

Verify valid and invalid grids, layout boundaries, finite budgets, repeated resize and recovery, pin/hide/order precedence, discovery reordering, disappearing and returning entities, empty and partial pages, deterministic paging and no preference mutation. Geometry tests work without a terminal, theme or printer. Run the applicable full Hephaestus Linux regression suite, including existing PTY lifecycle tests.

### U1-B · In-session grid controls and rendering

From Deck, press `l` to open settings, `1`–`3` for columns, `r` to toggle rows or `a` to select Auto. Enter applies the choice and Esc cancels it. The Deck shows both preferred and effective arrangements during fallback. Settings stay within the workbench session.

Use the same per-frame result to draw panes, derive frame-key inputs and interpret Deck navigation. Keep the established focused scope and job/link views. Preserve the existing cadence and redraw any visible pane that changed without expanding graph work to other pages. Exercise controls, compact fallback, live resize, focus retention, theme and ASCII rendering, the lower band, help and terminal restoration with the existing synthetic PTY peers. Keep pin, hide, reorder and persistent storage outside this stage.

### U1-C · Instrument preferences

The instrument editor stages pin, hide and reorder changes as immutable preferences. It shows full canonical object IDs and distinguishes hidden instruments from missing ones. Pin and ordinary groups each support earlier and later moves. Hidden instruments keep their saved order and pin, overflow pins remain accessible by paging, and the full reset clears the grid, order, pins and hidden set. Grid-only Auto remains available in the layout editor.

The editor uses the currently shown snapshot, including a held snapshot when applicable. Cancel leaves the committed preferences and requested focus intact. Applying an explicit hide transfers affected focus to the first eligible identity, with an empty focus when all are hidden. Restoring an instrument preserves an existing anchor. The Deck distinguishes hidden instruments from an empty discovery.

Verify precedence with an instrument both hidden and pinned, overflow pins, the final hide, restore of an absent identity, reconnect with reordered discovery, direct navigation and reset. Exercise both thermal and fan access, the existing cap and useful status in all themes. Leave storage for U1-D.

### U1-D · Local per-printer preferences

Add a bounded versioned record with validated grid and identities. Use a distinct local profile key, owner-only permissions, atomic replacement on the same filesystem and explicit handling of write failure or concurrent edits. Malformed, oversized or unsupported versions must fall back safely without destroying the existing file. Keep storage out of the observer thread and omit credentials, event data and printer acquisition metadata from preference records.

Verify round-trip and reset by profile, validation of unsupported or malformed files, isolation between printer profiles, atomic failure handling, noisy resize with no disk writes, and concurrent update behavior. Document the selected storage path, migration and backup semantics.

### U1-E · Integrated release acceptance

Verify production key discoverability, predictable focus, readable headings, stale and hidden states, useful fallback messages, ASCII and monochrome usability, and resize at real client sizes. Run full Linux regressions, qualify the applicable native architectures and exercise actual terminal clients after the exact candidate and platform access are approved. Keep actual-client and native qualification distinct from synthetic PTY evidence. Review the existing shutdown and restoration behavior, performance and observation authority before proposing promotion.

## Owner decisions for later stages

- **Per-printer identity.** Decide whether to require a local operator-chosen alias or support an approved default profile lookup. A hostname or port alone can collide when printers are reached through tunnels, and an endpoint can change without the physical printer changing. An alias avoids basing persistence on that assumption. Any additional identity lookup requires its own authority decision.
- **Default activation.** Confirm the candidate's automatic 3×2 thresholds against the integrated render and real-client evidence before promoting the new default. U1-A's thresholds are a reversible foundation and do not need a new owner decision to test.

Use the existing [domain](WORKBENCH-DOMAIN.md), [transport](WORKBENCH-TRANSPORT.md), [presentation](WORKBENCH-VIEWS.md) and [terminal](WORKBENCH-TERMINAL.md) contracts throughout. No acquisition expansion follows from a larger Deck. The existing entity and history caps, read-only observer operations and terminal shutdown/restoration safety remain part of the acceptance boundary.

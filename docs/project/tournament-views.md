# Tournament views

Load `tournament-views.css` and `tournament-views.js` before the host script.
The script exposes `TournamentViews` in browsers and the same API via CommonJS.
It does not fetch records or interpret a tournament's rules. Renderers replace
only the children of the supplied target element.

- `renderBracket(target, brackets, { protocolLink, renderSide?, labels })`: Each
  group is `{ name, note, rounds, edges? }`; each round is `{ name, series }`.
  A series supplies `ref`, `round`, optional `league`, two `sides` (arrays of
  display names), two `wins`, `complete`, optional `winner: { side }`, and ordered
  `legs: [{ ref, index, scores }]` already oriented to series sides. A group can
  supply confirmed advancement edges as `{ from, to, side }`, where `side` is the
  zero-based slot in the destination series. The renderer never matches winners
  by name or fills missing slots. It draws valid supplied edges from earlier
  rounds with a known winning side; no edges means a round-by-round list. An
  empty group array means bracket data is unavailable. Call the returned cleanup
  function before re-rendering a bracket or discarding its target.
  Labels: `tree`, `list`, `complete`, `partial`, `unavailable`, `aggregate(series)`.
- `renderCrosstable(target, { participants, games }, { protocolLink, labels })`:
  Participants are `{ id, label }`, with distinct string IDs and in display order.
  Games are `{ ref, sides: [idA, idB], scores: [scoreA, scoreB], marker? }` in source
  order. Both IDs must be in `participants`. Each meeting appears in both cells,
  with the row score first in either direction. Repeated meetings are retained.
  Empty data, unrecorded pairs, and the diagonal have separate states; no scores
  are inferred. Labels: `caption`, `rowHeader`, `diagonal`, `unrecorded`,
  `unavailable`, `protocol`.
- `protocolLink(ref, text, className)` returns a fresh link element or `null` to
  show plain score text. The host owns the protocol route. `renderSide(names)`
  optionally supplies a bracket participant node (or text).
- `crosstableIndex(games)` returns a lookup `(rowId, columnId)` whose result is
  `null` on the diagonal, `[]` for unrecorded pairs, or ordered oriented games.
  `bracketEdges(rounds, edges)` filters supplied edges without inferring any.

ACME uses original names and exact rosters for participant IDs, not aliases.
Its current carrier has playoff rounds and recorded legs, but no explicit
advancement slots. Older generated snapshots may have winner-matched `links`;
ACME intentionally ignores them. The tournament Tables tab keeps published
standings separate from the crosstable of recorded protocols.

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

ACME uses exact source rosters for crosstable IDs, not aliases. Published
standings remain separate from this index of recorded protocols. For brackets,
`portal/acme_archive.py` carries six reviewed semifinal-to-final edges across
Two Bunnies, One Cup and Team Seasons 4 and 5. Each edge names both archived
protocol locators and the final slot. The generator checks those rounds and
sides before emitting an edge; the Team 5 `Таёда`/`Taeda` spelling exception is
scoped to its reviewed protocol. These are reconstructions from protocols,
not published bracket graphics. Other series are shown without inferred edges.

## Building without writing PostgreSQL

- **Reproduce the checked-in ACME page offline:** run
  `python build_acme_basketball_page.py --aliases data/acme_basketball_snapshot_aliases.json`.
  The alias fixture is the public alias projection needed to preserve the
  usability baseline, not a replacement for the live player catalog.
- **Prepare a release with current archive edits:** in an isolated worktree,
  start with an up-to-date SQLite schema (a disposable copy or local build).
  Run `python db/sync.py pull --sqlite data/nst.db` with a read-only PostgreSQL
  credential, then `python build_all.py --from-store`. The pull uses a single
  repeatable-read, read-only PostgreSQL transaction and replaces the local
  SQLite snapshot. `--from-store` skips the store imports; later steps can still
  update derived local data. Do not use `push` or `init`. Keep the DB out of
  `deploy/` and Git. The configured Vercel build already does the read-only
  pull automatically when a database URL is configured; without it the build
  uses repository inputs, not live edits.
- ACME match and standings inputs are the versioned carrier/report under
  `data/`; the page builder reads live player aliases from the pulled SQLite
  store by default. It joins annotations from `data/acme_tournament_research.json`
  by stable tournament ID. Record the input Git revision and SQLite snapshot
  hash when building a release. Compare match refs, series, standings, alias
  identities, and cited outcomes before promoting the local `deploy/` bundle.

Edit the research JSON, not the generated HTML. `summary_sources`, placement
`sources`, and optional `coverage_sources` point to entries in that tournament's
`sources` map. Keep coverage gaps explicit. Citation targets must be absolute
HTTP(S) URLs; quotes and labels render as text.

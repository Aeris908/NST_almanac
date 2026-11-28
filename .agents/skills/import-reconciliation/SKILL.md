---
name: import-reconciliation
description: Reconcile tournament and match imports from VK, Sportcup, live feeds, and archive files before they enter the Almanakh database. Use when importing, recovering, or reviewing source data.
---

Read the importer and its source-specific rules before editing data. Identify the source, source fingerprint or `source_ref`, season, tournament container, and whether the input is historical, live, or a correction.

Run imports in a reviewable or dry-run mode when available. Compare candidate rows with existing matches using the project’s source and duplicate rules; preserve leg order, penalties, extra time, hidden rows, and archive boundaries. Do not infer identity from a score alone.

For VK reconciliation, inspect `collectors/vk_reconcile.py` and `collectors/vk_row_sources.py`; for stored tournament data, inspect `db/import_stores.py`; for live data, inspect `db/import_live.py`. Keep original URLs, text, source references, and unresolved rows attached to the review output.

Before persistence, produce a concise report of added, matched, changed, skipped, duplicate, and ambiguous rows. Run `python db/validate.py` and targeted importer tests after accepted changes. Never silently discard unmatched source rows or rewrite an existing result without an audit trail.

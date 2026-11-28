---
name: data-integrity
description: Audit and protect the Almanakh tournament database across SQLite, Neon Postgres, imports, and generated site data. Use when changing schemas, match records, ratings, archives, or synchronization.
---

Treat `data/nst.db` as the local source of truth and keep the SQLite/Postgres boundary explicit. Read the relevant schema, importer, and validator before proposing a write.

For audits, run `python db/validate.py` and inspect the affected invariants. Check duplicate matches, `source_ref` uniqueness, season/tournament/team/player relationships, hidden and duplicate chains, score semantics, and source provenance. For synchronization work, use `python db/sync.py status` before `push` or `pull`; never overwrite a database based only on row counts.

Separate facts observed in the database from inferred corrections. Prefer an idempotent migration or a review report over direct bulk edits. Preserve source fields and history. Do not delete or merge records when the evidence is ambiguous; mark the uncertainty and request a decision.

After changes, rerun the narrowest relevant tests plus the validator, and report exact commands, counts, failures, and any checks that could not run.

# ACME Basketball Local Build Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** Собрать из локальных VK/wiki/Sportcup-снимков нормализованный ACME-баскетбольный носитель и идемпотентно загрузить матчи и standings в SQLite.

**Architecture:** Stdlib-парсер VK/wiki создаёт `data/acme_basketball.json`; отдельный импортёр транзакционно обновляет только `source='acme_basketball'`, сохраняя ручные строки и конфликты. Standings хранятся в трёх связанных таблицах, схема остаётся общей для SQLite/Postgres.

**Tech Stack:** Python 3, stdlib `html.parser`/`json`/`re`/`sqlite3`, pytest, существующие `db/store.py` и `db/build_db.py`.

**Spec:** `docs/superpowers/specs/2026-11-29-acme-basketball-import-design.md`

## Global Constraints

- Git-коммиты и push в рамках этой задачи не выполняются.
- `data/nst.db` — источник истины; перед записью dry-run, после записи повторный импорт и `python db/validate.py`.
- Неизвестные ники не создают игроков и не связываются по похожести; спорные строки идут в отчёт/`incoming`.
- 3×3 хранится отдельно от 2×2; standings не порождают выдуманные матчи.
- Обычная сборка не обращается к сети; используется проверенный локальный дамп VK и сохранённые API-ответы.
- Футбольный Elo и существующий импорт не меняются.

---

### Task 1: Нормализованный сборщик

**Files:**
- Create: `collectors/acme_basketball.py`
- Create: `collectors/sync_acme_basketball.py`
- Create: `tests/test_acme_basketball_parser.py`

**Interfaces:**
- Produces: `parse_comment(text, topic_id, comment) -> list[dict]`, `parse_wiki(path, tournament) -> dict`, `build(root=ROOT) -> dict`.
- Носитель: `{"version":1,"matches":[...],"standings":[...],"report":[...]}`; матч содержит `ref`, `tournament`, `season`, `kind`, `format`, `stage`, `league`, `tour`, `sides` (по списку raw players), `scores`, `phase`, `technical`, `links`, `source_text`.

- [x] Написать failing-тесты для смешанной секции футбол/баскетбол, `100:30`, 2×2, OT/ТП, примера оформления, обратной ориентации и неоднозначной повторной пары.
- [x] Запустить `python -m pytest tests/test_acme_basketball_parser.py -q` и убедиться в FAIL из-за отсутствующего модуля.
- [x] Реализовать `collectors/acme_basketball.py`: явный реестр 16 тем, stdlib HTML table parser, детерминированный ref, пропуск неизвестных игроков в `report`, standings из wiki, Sportcup `sets`.
- [x] Добавить `sync_acme_basketball.py`, который читает локальный дамп и сохранённые Sportcup-ответы и пишет носитель/отчёт без сети.
- [x] Запустить тесты парсера и `python collectors/sync_acme_basketball.py`; проверить наличие матчей и standings.

### Task 2: Схема standings и импортёр

**Files:**
- Modify: `db/schema.sql`
- Modify: `db/sync.py`
- Create: `db/import_acme_basketball.py`
- Create: `tests/test_acme_basketball_import.py`

**Interfaces:**
- Consumes: носитель Task 1.
- Produces: `import_carrier(con, carrier, dry_run=False) -> dict`, `main(argv=None) -> int`.
- Создаёт `standings`, `standing_rows`, `standing_row_players` с ограничениями из спецификации.

- [x] Написать failing-тесты на свежей временной БД: 1×1/2×2 загрузка, standings, неизвестный ник, ручная строка, повторный импорт, конфликт.
- [x] Запустить `python -m pytest tests/test_acme_basketball_import.py -q` и зафиксировать FAIL.
- [x] Добавить таблицы standings в `db/schema.sql`, кортежи `TABLES_ORDER`/`IDENTITY_TABLES` в `db/sync.py`.
- [x] Реализовать lookup-only resolver игроков, транзакционную очистку ACME-строк, запись матчей/серий/ссылок/standings и `incoming` для неоднозначностей.
- [x] Запустить тесты импортёра, проверить отсутствие изменения БД при `--dry-run`.

### Task 3: Интеграция и полная проверка

**Files:**
- Modify: `build_all.py`
- Modify: `tests/test_pg.py` либо новый `tests/test_acme_basketball_schema.py`
- Create: `data/acme_basketball.json`
- Create: `data/acme_basketball_report.json`

- [x] Добавить отдельный шаг ACME-импорта перед валидацией; `--from-store` пропускает его вместе с остальными шагами изменения БД.
- [x] Добавить тест перевода standings DDL в PostgreSQL и наличия таблиц в `TABLES_ORDER`.
- [x] Запустить целевые ACME-тесты и тесты схемы/синхронизации.
- [x] Сделать резервную копию БД, выполнить dry-run, затем локальный `--apply`; повторить apply и сравнить counts.
- [x] Запустить `python db/validate.py` и проверить, что футбольные counts/Elo не изменились.
- [x] Сформировать итоговый отчёт: imported/partial/unavailable/manual_review, число матчей/standings, ссылки и нерешённые строки.

# 03. Карта репозитория

## Масштаб

На базовом коммите `1e616f0` отслеживалось **654 файла**, общим размером **35 962 132 байта** (примерно 34,3 MiB). Основные типы: 191 Python-файл, 356 JSON, 26 Markdown, 25 CSV, 17 JavaScript, 16 HTML и 11 CSS. Это исторический срез HEAD, а не текущий размер рабочего дерева.

В рабочем дереве на 2026-11-28 дополнительно находятся незакоммиченные изменения вики, `.vercelignore`, документация `docs/project/`, сохранённый архив `archive/wiki-pages-2026-11-28/`, исходники и production assets `wiki/`, новые wiki-тесты и генератор `build_wiki.py`. Ранее существующий untracked-каталог `.agents/` также сохраняется. Файл `.env` и `data/nst.db` игнорируются и не являются отслеживаемой частью репозитория.

## Корневые файлы

| Файл | Роль |
|---|---|
| `build_all.py` | Главный пайплайн сборки и копирования в `deploy/` |
| `build.bat` | Windows-обёртка над обычной сборкой; не пробрасывает аргументы |
| `build_master_table.py` | Точка генерации мастер-таблицы |
| `build_nekketsu_portal_v2.py` | Генерация `soccer.html` |
| `build_players_page.py` | Генерация `players.html` |
| `build_quotes_page.py` | Генерация `quotes.html` |
| `build_landing_page.py` | Генерация `index.html` |
| `build_queue_page.py` | Генерация `queue.html` и встроенного snapshot очереди |
| `build_wiki.py` | Генерация `wiki/index.html`, статей, search index, sitemap и ownership manifest |
| `scan_audio.py` | Сканирование аудио и обновление манифестов |
| `verify_db.py` | Дополнительная сверка носителей, порядка и мастер-таблицы |
| `requirements.txt` | `requests`, `psycopg[binary]`; lockfile отсутствует |
| `vercel.json` | Build, routes и настройки Python Function |
| `.vercelignore` | Исключение archive/docs/tests/admin sources из загружаемой Vercel-публикации |
| `.env.example` | Шаблон переменных окружения без реальных секретов |
| `pytest.ini` | `testpaths=tests`, strict markers, marker `live` |
| `.gitignore` | Исключения `.env`, SQLite, scratch, caches и служебных файлов |
| `README.md` | Стартовое руководство; содержит полезные текущие разделы и исторические числа |

## Каталоги

Численности ниже относятся к базовому HEAD; незакоммиченные wiki-файлы в них не включены.

| Каталог | Файлов в HEAD | Назначение |
|---|---:|---|
| `deploy/` | 180 | Готовая копия публикации: HTML, JS/CSS, аудио, JSON |
| `site-data/` | 160 | Ленивые content-addressed JSON-куски для фронтенда |
| `archive/` | 58 | Исторические реализации, Elo v1, старые материалы; не current truth |
| `tests/` | 44 | Pytest-проверки данных, импортов, UI, API, sync и Elo |
| `data/` | 33 | Локальные носители, snapshots и generated data; `nst.db` игнорируется |
| `portal/` | 29 | Канонические читатели, Elo v2, профили, генерация страницы футбола |
| `db/` | 29 | Схема, импорты, store/pg/sync, editor API, журнал, publish |
| `collectors/` | 25 | Получение и сверка VK/Sportcup/иных источников |
| `docs/` | 20 до этого раздела | Аудиты, release notes, спецификации, handover-темы |
| `templates/` | 5 | HTML-шаблоны страниц |
| `scratch/` | 0 | Игнорируемые одноразовые исследования; не тесты и не исходники |
| `wiki/` | новый | Публичные assets, TipTap admin sources/tests и compiled production assets |

### `db/`

| Файл | Ответственность |
|---|---|
| `schema.sql` | Каноническая SQLite DDL: 16 таблиц, 2 views, индексы |
| `store.py` | Выбор SQLite/Postgres, общий путь базы |
| `pg.py` | Адаптация SQLite DDL/SQL к psycopg/PostgreSQL, включая `instr` → `strpos` и NULL-safe whitespace-aware `fold()` |
| `sync.py` | Полная синхронизация 16 таблиц, schema preflight перед PostgreSQL `TRUNCATE` |
| `build_db.py` | Создание схемы, pool import, алиасы, duplicate-card folding |
| `import_stores.py` | Сезоны, спецтурниры, командный архив, исторический кубок |
| `import_live.py` | Импорт live/recovery JSON |
| `validate.py` | 23 match-инварианта + 7 wiki-инвариантов и проверки читателей/Elo-годов |
| `catalog.py` | Витринная фильтрация и порядок матчей |
| `pool.py` | Чтение pool |
| `rating_history.py` | Канонический отбор и порядок матчей для Elo v2 |
| `fields.py` | Единая логика `phase` ↔ OT/PK flags |
| `elo_review_queue.py` | Генерация задач проверки дат рейтинга |
| `edit.py` | Мутации, журнал, restore, undo, review decisions |
| `api.py` | State/search/doc/queue, preview/persist/delta и wiki transport helpers |
| `serve.py` | Локальный HTTP handler, token/CORS/body parsing, 9 wiki route patterns |
| `wiki.py` | Wiki CRUD, ревизии, publish/restore, optimistic locking, поиск |
| `wiki_import.py` | Идемпотентный dry-run/apply импорт сохранённых 749 статей |
| `wiki_render.py` | Безопасный рендер VK/HTML, media allowlists и issues |
| `publish.py` | Очередь запросов публикации; пока SQLite-specific |

### `portal/`

| Файл | Ответственность |
|---|---|
| `dataset.py` | Сборка набора матчей для страницы и аналитики |
| `master_table.py` | Расчёт мастер-таблицы и рейтинговой истории |
| `elo.py` | Division Elo v2: калибровка, expected score, K, MOV, replay |
| `player_profiles.py` | Профили игроков и их агрегаты |
| `build_soccer.py` | Генерация футбольной страницы и payload |
| `lazy_data.py` | Разбиение JSON и content-hash имена chunk |
| `names.py` | Канонические ники и alias cleaning |
| `file_publish.py` | Staging, backup и rollback managed-файлов; отказывает symlink/junction в source и target |

`archive/elo_v1.py`, `build_final_analytics.py`, `audit_elo.py` и `data/analytics_master_table.json` не следует использовать как источник текущего Elo.

### `collectors/`

Здесь находятся инструменты получения и повторной сверки данных:

- `vk_reconcile.py`, `vk_row_sources.py` — сверка archive/live-строк и источников;
- `sync_sportcup.py` и связанные Sportcup-модули — получение/нормализация snapshot;
- прочие source-specific парсеры и CLI.

Правила идентичности и конфликтов описаны также в `.agents/skills/import-reconciliation/SKILL.md`. Коллекторы нельзя запускать как безобидное чтение: они могут обращаться к сети и подготавливать данные к записи.

### `data/`

Ключевые группы:

- `nst.db` — локальная SQLite source of truth, игнорируется Git;
- `sportcup_games.json` — frozen snapshot на 2026-11-02;
- `vk_live_matches.json` — 476 строк live-носителя;
- `team_recovered_matches.json` — 542 строки восстановленного командного носителя;
- корневые `special_tournaments_data.json` и `team_tournaments_data.json` — 10 и 5 документов соответственно;
- сезонные JSON/CSV и generated analytics/payload.

Перед любым изменением носителя нужно проверить `source`, `source_ref`, сезон, tournament container и правило duplicate matching.

### `templates/` и JavaScript

| Файл | Роль |
|---|---|
| `templates/landing_page.html` | Каркас главной и карточек дисциплин |
| `templates/soccer_page.html` | Каркас футбольной страницы и editor API meta |
| `templates/players_page.html` | Каталог и встроенные данные |
| `templates/quotes_page.html` | Цитатник |
| `templates/queue_page.html` | Кабинет очереди и публичный snapshot |
| `templates/wiki_index.html` | Каталог статей и клиентский поиск |
| `templates/wiki_article.html` | Статья, canonical/OG, TOC и fingerprint |
| `wiki/assets/wiki.js` | Публичный поиск/сортировка/пагинация |
| `wiki/admin/src/*` | Vanilla TipTap WYSIWYG; production bundle находится в `assets/` |
| `soccer.js` | Табы, hash routing, сезоны, Elo, H2H, игроки, турниры, редактор |
| `players.js` | Каталог, URL/session state, досье |
| `quotes.js` | Поиск и фильтры цитат |
| `queue.js` | Очередь, drafts, preview, atomic decisions, undo |
| `editor.js` | Формы и транспорт редактора |
| `site-data.js` | Ленивая загрузка JSON |
| `audio-player.js` | Плеер и локальные настройки |

### `docs/`

Новый актуальный раздел — [`docs/project/`](README.md). Остальные документы следует читать с датой:

- `project-audit-2026-11-10.md` — исторический аудит;
- `elo-v2.md`, `elo-audit-2026-11-11.*` — описание и результаты Elo v2;
- `lore-review-editor.md`, `queue-save-ux.md` — контракт очереди;
- `site-design-document.md`, `design-system.md` — целевой дизайн и правила, не доказательство полной реализации;
- `release-2026-11-11.md` — процедура release/backup/rollback;
- `team-archive-recovery-2026-11-11.md`, `team-archive-fix-2026-11-11.md` — восстановление командного архива;
- `ux-*.md`, `video-for-editor.md` — датированные изменения UX.

### `archive/`

Исторические реализации и материалы. По правилам проекта мёртвый код не удаляется без необходимости, а переносится сюда. Наличие файла в архиве не означает, что его импортирует текущая сборка.

Отдельный подкаталог `archive/wiki-pages-2026-11-28/` — не legacy-реализация, а preservation-архив: Git bundle, исходные 60 файлов, экспорт 749 статей и SHA-256 manifest. Он является источником идемпотентного wiki-import, но не копируется в production как код.

## Источник или генерация

| Область | Что является источником | Что получается |
|---|---|---|
| Матчи | Носители + `manual` edits в `nst.db` | Страницы, rating history, профили |
| Elo | `db/rating_history.py`, `portal/elo.py` | `nekketsu_master_table.json`, рейтинг на странице |
| Frontend data | Readers базы + генераторы | HTML payload и `site-data/` chunks |
| Очередь | `incoming` и `edit_version` | `queue.html`, решения и corrections |
| Вики | Сохранённый JSONL + `wiki_articles`/`wiki_revisions` | `wiki/*.html`, search index, sitemap |
| Публикация | `build_all.py` | Корневые HTML/JSON и копия `deploy/` |
| Аудио | Файлы аудио + `scan_audio.py` | Манифесты плейлистов |
| Документация | Этот раздел + датированные отчёты | Ничего не генерируется автоматически |

`deploy/` и `site-data/` нельзя считать независимым источником: они должны быть воспроизводимы из базы и генераторов.

## Где менять код

- Изменение данных/импорта → `db/` + конкретный носитель, затем `validate`, importer tests.
- Изменение Elo → `db/rating_history.py`, `portal/elo.py`, `portal/master_table.py`, Elo tests.
- Изменение страницы → соответствующий generator/template/JS, затем UI regression tests и ручная проверка браузера.
- Изменение API → `db/api.py`, `db/edit.py`, `db/serve.py`, при необходимости `api/handler.py`, затем transport/edit/publish tests.
- Изменение вики → `db/wiki*.py`, `build_wiki.py`, `templates/wiki_*.html`, `wiki/`; затем wiki tests, validator и browser golden path.
- Изменение синхронизации → `db/sync.py`, `db/pg.py`, затем sync/pg tests и проверка на отдельной копии.
- Изменение деплоя → `vercel.json`, `.vercelignore`, `build_all.py`, environment docs, затем hosted build tests.

## Игнорируемое и неотслеживаемое

- `.env` — секреты; никогда не коммитить и не публиковать.
- `data/nst.db` — локальная база; резервные копии хранить отдельно с понятной датой и хешем.
- `scratch/` — одноразовые замеры; имя `test_*.py` там не делает файл частью официального набора.
- `.agents/` — локальные skills; в исследованном рабочем дереве каталог был untracked.
- `.vercelignore` — не Git-ignore, а список файлов, исключаемых из Vercel upload/static publication.
- `wiki/admin/node_modules/` — development dependencies; production использует compiled `assets/`.
- `__pycache__`, pytest cache, временные preview DB — производные файлы.

## Правила безопасной работы

1. Проверить `git status` перед любой операцией, способной перезаписать работу.
2. Не редактировать исходники и генерируемые страницы одновременно у разных агентов без явного разделения владения.
3. Не запускать полную сборку ради проверки Markdown: она меняет базу, очереди и страницы.
4. Не использовать row counts как доказательство эквивалентности SQLite/Postgres.
5. Не удалять спорные матчи и не объединять неоднозначные игроки без решения лороведа.
6. Не коммитить секреты, бинарные резервные копии или случайные generated diffs.

# 08. Сборка и развёртывание

> Актуальная инструкция для публичного сайта — [сборка и выкладка на VPS](13-vps-build-and-release.md). Разделы о Vercel ниже описывают прежнюю схему.
>
> **Текущая реализация проверена 2026-12-11:** `build_all.py` готовит страницы в
> изолированной рабочей копии и может сохранить `.deploy-ready-*` без изменения
> `deploy/`. Подробности и точные ключи — в разделе 13. Старая карта шагов ниже
> сохранена для исторического контекста и не описывает новый порядок сборки.

## Требования

- Python с `requests` и `psycopg[binary]` из `requirements.txt`;
- Git Bash/cmd для Windows-обёрток;
- согласованный SQLite-срез для генерации страниц; PG-preview редактора использует снимок PostgreSQL и не требует локальной SQLite;
- PostgreSQL URL для hosted editing/sync;
- Vercel project с environment variables;
- `uv` в Vercel build environment;
- Node.js/npm для пересборки WYSIWYG-админки в `wiki/admin`; публичной странице Node не нужен.

Lockfile и явная Python version в репозитории отсутствуют. Для воспроизводимости это остаётся риском.

## Команды

```bash
python -m pip install -r requirements.txt
python build_all.py
python build_all.py --from-store
python db/serve.py
python db/sync.py status
python db/sync.py init
python db/sync.py push
python db/sync.py pull
python db/publish.py list
```

Windows:

```bat
build.bat
```

`build.bat` вызывает обычную сборку и не пробрасывает `--from-store`. Для публикации готового среза использовать Python-команду напрямую.

Перед любой pull/push сделать отдельную резервную копию **того среза, который будет заменён**.

## Прежний пайплайн `build_all.py` (историческая карта)

| Шаг | Скрипт | Результат |
|---:|---|---|
| 1 | `scan_audio.py` | Аудиоманифесты |
| 2 | `db/build_db.py` | Схема, pool, aliases, duplicate folding |
| 3 | `db/import_stores.py` | Сезоны, special, team, historic cup |
| 4 | `db/import_live.py` | Live/recovery JSON |
| 5 | `db/sync.py pull` | Только hosted normal build при `VERCEL=1` и Postgres URL |
| 6 | `db/elo_review_queue.py` | Задачи проверки дат рейтинга |
| 7 | `db/validate.py` | 23 инварианта матчей и 7 инвариантов вики |
| 8 | `build_master_table.py` | `nekketsu_master_table.json` |
| 9 | `build_nekketsu_portal_v2.py` | `soccer.html` |
| 10 | `build_quotes_page.py` | `quotes.html` |
| 11 | `build_landing_page.py` | `index.html` |
| 12 | `build_players_page.py` | `players.html` |
| 13 | `build_queue_page.py` | `queue.html` |
| 14 | `build_wiki.py` | Публичная вики, search index, sitemap и manifest |
| 15 | `copy_to_deploy()` | Копия страниц/assets/audio/site-data/wiki/admin в `deploy/` |

Историческая таблица выше описывает ранний порядок. Текущий список генераторов
включает также ACME-архив и дополнительные страницы поиска, профилей игроков и
хронологии; выводы о корневых побочных эффектах и числе шагов сверяйте с
`build_all.py` и разделом 13.

## Публичная вики и manifest-aware deploy

`build_wiki.py` выбирает последнюю опубликованную ревизию каждой статьи и создаёт `wiki/index.html`, `wiki/<slug>.html`, лёгкий `wiki/catalog-index.json`, загружаемый при поиске `wiki/search-index.json`, `wiki/sitemap.xml` и `.nst-wiki-manifest.json`.

Генерация и deploy-копирование используют общий `portal/file_publish.py`:

- сначала собирается staging через `TemporaryDirectory`;
- проверяются все slug, включая drafts и корзину; `index` зарезервирован;
- output не может быть корнем проекта или его родителем;
- чужой HTML не перезаписывается и не удаляется;
- удаляются только stale-файлы из предыдущего manifest;
- manifest записывается последним;
- перед заменой сохраняется backup managed-файлов; ошибка замены, stale cleanup или manifest replace откатывает файлы, созданные каталоги и manifest к прежнему состоянию.

`copy_to_deploy()` использует `.nst-wiki-manifest.json` и `.nst-wiki-admin-manifest.json`: проверяет владение файлами, копирует через staging и очищает только собственные stale-файлы. Публичная вики получает HTML, catalog/search indexes, sitemap и ровно два production assets — `assets/wiki.js` и `assets/wiki.css`; оба входят в source set и итоговый manifest. Админка — только `index.html` и compiled `assets`, без `src`, тестов, `node_modules`, package files и Vite config.

## `--from-store`

Пропускает пересоздание таблиц из импортных носителей и работает на согласованном
снимке выбранной SQLite-базы. Текущая реализация готовит комплект в отдельной
рабочей копии; обычная команда может переключить целевой bundle, а
`--prepare-only` только сохраняет его. Всё ещё выполняются:

- audio scan;
- Elo review queue generation;
- validation;
- master table;
- все страницы и публичную вики;
- manifest-aware deploy copy.

Режим нужен, чтобы сохранить ручной срез лороведа. Генераторы работают в
изолированной копии, поэтому исходные SQLite и корневые generated-файлы не
перезаписываются; публикация целевого каталога остаётся отдельным действием.
Без выбранного SQLite-среза команда отказывается работать.

## Переменные окружения

| Переменная | Используется | Важность |
|---|---|---|
| `VK_API_TOKEN` | VK diagnostics/collectors | Необязателен для offline build; непустое значение разрешает сетевую проверку при импорте analytics |
| `NST_EDITOR_TOKEN` | `db/serve.py`, Vercel API | Обязателен для безопасной production-конфигурации |
| `NST_EDITOR_NAME` | Журнал | По умолчанию `Лоровед` |
| `NST_EDITOR_ORIGINS` | CORS | По умолчанию loopback 8000 |
| `NST_EDITOR_API` | Meta редактора при сборке | Локально default `127.0.0.1:8090`; hosted обычно `.` |
| `NST_POSTGRES_URL` | Store, API, sync | Neon/server DB |
| `DATABASE_URL` | Build и `sync.py` | **Не читается** `api/handler.py` |
| `NST_DB_PATH` | Vercel handler | Имеет приоритет над `NST_POSTGRES_URL` |
| `VERCEL` | Build pipeline | `1` включает hosted pull |
| `NST_RUN_LIVE_TESTS` | Тесты | Только `1` разрешает live Neon tests |
| `NST_PG_TEST_URL` | PG integration tests | Только локальный PostgreSQL; remote запрещён |
| `SPORTCUP_DECISIONS` | Sportcup import | Путь к decisions JSON |

`.env` не коммитить. `.env.example` не отражает все test-only переменные. Локальный сервер и hosted API требуют непустой `NST_EDITOR_TOKEN`; fallback-токена нет.

## Vercel

`vercel.json`:

```json
{
  "buildCommand": "uv run --no-project --with-requirements requirements.txt python build_all.py",
  "outputDirectory": ".",
  "functions": {
    "api/handler.py": {
      "maxDuration": 60,
      "excludeFiles": "{tests/**,archive/**,scratch/**,debug_*.html,**/__pycache__/**}"
    }
  },
  "routes": [
    { "src": "/api/(?<handle>.*)", "dest": "/api/handler" },
    { "handle": "filesystem" }
  ]
}
```

Особенности:

- `/api`, `/api/`, `/api/handler`, `/api/handler.py` обрабатываются handler paths;
- route group `handle` помогает восстановить исходный endpoint;
- Function использует тот же `serve.Handler`;
- `_guarded()` добавляет JSON 500 на необработанные исключения;
- maxDuration 60 секунд;
- build выполняется в изолированном uv-окружении;
- `functions.excludeFiles` влияет только на bundle Function, **не** исключает файлы из статической публикации;
- `.vercelignore` управляет файлами, загружаемыми и обслуживаемыми проектом: исключает `archive/`, `docs/`, `tests/`, `scratch/`, `deploy/`, `.env*`, SQLite, caches и admin sources/tests/package files/node_modules, но оставляет production admin assets, публичную вики, runtime/API и build data;
- outputDirectory — корень, поэтому production статикой могут стать файлы репозитория, а не только `deploy/`.

`api/handler.py` выбирает `NST_DB_PATH` → `NST_POSTGRES_URL` → локальный `api.DB_PATH`. `DATABASE_URL` игнорируется, хотя build/sync его принимают. Это расхождение конфигурации.

SQLite на Vercel доступен только на чтение по замыслу handler; постоянную persistence без внешнего тома нельзя предполагать. Для редактора использовать Neon/Postgres.

## SQLite ↔ PostgreSQL

`db/sync.py` переносит 19 таблиц в порядке схемы проекта, включая standings и
wiki-таблицы. Точный перечень см. в `db/schema.sql`:

```text
disciplines, tournaments, stages, series, tournament_docs,
players, player_aliases, matches, match_sides, side_players,
match_links, incoming, corrections, publish_requests,
wiki_articles, wiki_revisions, standings, standing_rows,
standing_row_players
```

Перед PostgreSQL `TRUNCATE` выполняется preflight полной локальной схемы относительно `db/schema.sql`; несовпадение таблицы, колонки или порядка колонок останавливает `push` до открытия PostgreSQL. На 2026-11-28 локальный wiki-срез в PostgreSQL не синхронизирован, Vercel не задеплоен, live PostgreSQL tests не запускались.

### `status`

Сравнивает версионированные содержательные SHA-256 таблиц, нормализуя значения
и порядок строк. Количества остаются справочными; расхождение содержимого
обнаруживается при равном числе строк. `push` и `pull` остаются полной заменой,
это не merge.

### `push`

- читает SQLite в одной транзакции;
- временно снимает self-FK `duplicate_of`/`hidden_by`;
- `TRUNCATE ... CASCADE` серверных таблиц;
- вставляет строки с явными ID;
- восстанавливает FK;
- обновляет identity sequences;
- коммитит.

Это полная замена серверного среза. Ошибка откатывает PostgreSQL-транзакцию, но локальная база не меняется.

### `pull`

- читает PostgreSQL в `REPEATABLE READ READ ONLY`;
- переносит серверные данные в локальную SQLite одной транзакцией;
- после вставки проверяет foreign keys;
- ошибка откатывает локальную замену.

Это полная замена локального среза. До команды нужна резервная копия.

## Безопасный runbook публикации правок

1. Зафиксировать текущий HEAD и `git status`.
2. Сделать копию `data/nst.db` с датой/временем и вычислить SHA-256.
3. Если правки жили в Neon: `python db/sync.py status`, затем `pull` после резервной копии.
4. Проверить `python db/validate.py` и узкие тесты.
5. Проверить, что выбран **нужный** срез: local → hosted использует `push`, hosted → local использует `pull`.
6. Собрать `python build_all.py --from-store`, чтобы не пересоздать ручные строки.
7. Проверить generated diff: страницы, master table, `site-data/`, `queue.html`, `wiki/` и manifests.
8. Проверить страницы и API до переключения релиза.
9. Выложить проверенную сборку по [инструкции для VPS](13-vps-build-and-release.md).
10. После успеха проверить live state/revision и закрыть publish request.

Не запускать `push` «на всякий случай»: он уничтожает серверный срез в пользу локального.

## Полная пересборка из носителей

Использовать только когда это действительно нужно:

```bash
python build_all.py
```

Она пересоздаёт pool/store/live slices. `manual` защищает отдельные строки, но не гарантирует сохранение всего отредактированного среза и стабильных IDs. Перед ней — резервная копия.

Hosted normal build при `VERCEL=1` сначала тянет Postgres перед `elo_review_queue.py`; ошибка pull останавливает публикацию, чтобы не выкатить устаревший архив.

## Очередь публикаций

`db/publish.py`:

- `request` — создать запрос, если есть live corrections;
- `list` — показать очередь;
- `apply` — взять старейший запрос и запустить сборку;
- `close` — закрыть очередь после ручной сборки.

Запрос не является deploy action и не откатывается undo. На PostgreSQL SQLite-specific `_has_table()`/`_db_path()` требуют исправления до использования.

## Откат и восстановление

Исторические инструкции:

- [docs/release-2026-11-11.md](../../docs/release-2026-11-11.md);
- [docs/team-archive-recovery-2026-11-11.md](../../docs/team-archive-recovery-2026-11-11.md);
- [docs/team-archive-fix-2026-11-11.md](../../docs/team-archive-fix-2026-11-11.md).

Общий порядок:

1. Остановить новые правки/sync.
2. Сохранить текущий проблемный срез и журнал для разбора.
3. Восстановить SQLite из проверенной резервной копии.
4. Проверить `integrity_check`, FK и `validate`.
5. Собрать `--from-store`.
6. При необходимости восстановить/опубликовать предыдущий Vercel deployment.
7. Сверить revision и данные; только затем возобновить работу.

Нельзя откатывать Neon по одним row counts или заменять backup без фиксации направления синхронизации.

## Известные пробелы deployment

- Нет dependency lockfile и явной Python version.
- Нет `.github/workflows` CI в исследованном коммите.
- Нет автоматической миграции/merge среза.
- Нет upgrade path для старой `wiki_articles` без `deleted_at`/`deleted_by`.
- `DATABASE_URL` обрабатывается несогласованно.
- `excludeFiles` не защищает статику от публикации лишних файлов.
- PostgreSQL publish/restore не полностью портированы.
- Production SQLite persistence не подтверждена.
- Ручная публикация после persist.

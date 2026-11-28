# 12. Вики: сохранение, редактирование и публикация

> Состояние на **2026-11-28**. Локальная SQLite-схема применена, импортированы 749 статей, сгенерирована локальная публичная вики и выполнены targeted/browser-структурные проверки. Свежий полный non-live Python suite запущен после последних review-исправлений.
> Исследованный HEAD — `1e616f022f52b778300d50dbc7c18886992ab0d6`; реализация вики и локальные артефакты находятся в рабочем дереве без отдельного коммита. PostgreSQL не синхронизирован, Vercel не задеплоен, production state не проверялся.

## Назначение и согласованные границы

Раздел `/wiki` сохраняет материалы бывшего standalone-проекта `wiki-pages` внутри NST Almanac.

Принятая модель:

- публичные статьи — статические HTML, сгенерированные Python;
- редактирование — браузерный WYSIWYG на TipTap;
- первая версия использует существующий общий `NST_EDITOR_TOKEN`; индивидуальные аккаунты и RBAC остаются отдельной будущей задачей;
- изображения и видео добавляются ссылками, без S3/Blob и загрузки файлов;
- исходная VK-разметка сохраняется отдельно и неизменно;
- сначала переносится архив, затем лоровед чистит и оформляет статьи через WYSIWYG;
- пустые статьи допустимы и не дополняются выдуманным текстом;
- код товарища не копируется: в исходном репозитории нет лицензии. Реализация NST независима; TipTap используется как отдельная MIT-библиотека.

Публикация состоит из двух разных шагов:

1. лоровед нажимает «Опубликовать» и меняет состояние в SQLite/PostgreSQL;
2. оператор собирает статику и публикует её на Vercel.

Первый шаг сам по себе не меняет публичный сайт.

## Текущее локальное состояние

- SQLite содержит 16 таблиц, включая `wiki_articles` и `wiki_revisions`.
- Импортированы все 749 статей: 748 VK и 1 HTML.
- 139 статей имеют пустой `legacy_source`; публичный генератор показывает 140 пустых `body_text`.
- Metadata-only history: 20 097 записей.
- Сейчас 749 статей и 867 ревизий; все 867 ревизий опубликованы. Это 749 ревизий 1 и 118 ревизий 2.
- У 118 статей ревизия 2 исправляет VK-упоминания `[[id...|Имя]]` на `https://vk.ru/id...` вместо пустого поиска `/wiki/index.html?q=id...`. Ревизия 1, `legacy_source`, `legacy_metadata` и provenance сохранены.
- Tombstone-статей нет; все 749 snapshots имеют `status='published'`.
- Backup перед исправлением: `data/backups/nst-before-wiki-mentions-20261128T084751Z.db`.

## Что сохранено

Полный архив находится в [`archive/wiki-pages-2026-11-28/`](../../archive/wiki-pages-2026-11-28/):

| Артефакт | Назначение |
|---|---|
| `wiki-pages-be73d32.bundle` | Полная Git-история исходного репозитория |
| `source/` | 60 файлов из `git archive HEAD` |
| `export/index.json` | Индекс публичных статей |
| `export/articles.jsonl` | 749 объектов `{article, history}` |
| `export/manifest.json` | Результат экспорта: 749/index, 749/exported, 0 failures |
| `archive-manifest.json` | Размеры и SHA-256 сохранённых файлов |

Provenance:

- исходный репозиторий: `https://gitlab.com/rukioruk/wiki-pages`;
- исходный commit: `be73d32cdf819dee03343d1f7b17afdbafe82d34`;
- публичные данные: `https://nekketsu.site/api`;
- экспорт: `2026-11-27T18:39:05.344060+00:00`;
- SHA-256 `articles.jsonl`: `707ea62172335806c5197d3b8fae72a55c60c0c4ac518baa35d0c2dd0f2a174f`;
- SHA-256 Git bundle: `5bd6310dd42732a49620462634a7983b593006c5e41a560f28e6e253a2e6aa80`;
- SHA-256 `export/manifest.json`: `4e65bd75460b3b228efd2d5c6c0b487d9044d5db5aae4d24f38c4026e0444a9e`.

В исходном репозитории нет `LICENSE`. Архив сохранён для консервации материалов, а не для присвоения лицензии исходному коду.

### Срез архива

| Показатель | Значение |
|---|---:|
| Статьи | 749 |
| Непустые / пустые | 610 / 139 |
| VK / HTML source | 748 / 1 |
| Metadata-only history records | 20 097 |
| Статьи с пустой историей | 136 |
| Максимальная длина исходника | 15 687 символов |

Особые случаи:

- HTML-статья: `legacy_id=1000000004`, title `тест`;
- 11 заголовков содержат HTML entities; импорт сохраняет исходный текст заголовка;
- title `M2` встречается дважды;
- у одной статьи `view_url=null`;
- исходная история хранит длину/дату/редактора, но не предыдущие версии текста.

### Известные проблемы разметки

Это результаты анализа архива, а не автоматически исправленные данные:

- 6 346 photo tokens; 5 126 допустимых URL; 1 220 неподдерживаемых tokens в 313 статьях;
- 441 video tokens; 7 с `player`; у всех допустимые embed URL;
- 1 770 внутренних ссылок `page-...`; 1 691 известна, 79 ведут на отсутствующие статьи;
- 1 231 таблица; в 70 статьях таблицы не закрыты;
- простой парсер видит 252 `{{Hider}}`, рекурсивный — 317 блоков.

Неподдерживаемые элементы не превращаются в исполняемый HTML. Рендер сохраняет исходник, добавляет безопасный fallback и записывает issue в отчёт импорта.

## Модель данных

Каноническая схема теперь содержит **16 таблиц**. Вики добавляет две:

| Таблица | Назначение |
|---|---|
| `wiki_articles` | Текущий редактируемый снимок, slug, неизменяемый `legacy_source`, `legacy_metadata`, статус и номер ревизии |
| `wiki_revisions` | Полные ревизии title/body/media/source_format с датой публикации и подписью редактора |

### `wiki_articles`

Важные поля:

- `legacy_id UNIQUE` — идентификатор статьи в архиве;
- `slug UNIQUE` — безопасный адрес `/wiki/<slug>.html`;
- `title` — текущий заголовок;
- `source_format` — `vk` или `html`;
- `legacy_source` — исходный текст, который save/publish/restore не меняют;
- `legacy_metadata` — JSON с исходными метаданными, photos/videos и metadata-only history;
- `body_html`, `body_text` — санитизированный редактируемый текст и search projection;
- `media_json` — разрешённые URL фото/видео;
- `status` — `draft` или `published`; значение `deleted` в schema отсутствует;
- `published_at` — время публикации текущей ревизии;
- `revision` — номер текущего снимка;
- `deleted_at`/`deleted_by` — парный tombstone с CHECK; корзина не является отдельным `status`.

`legacy_source` и `legacy_metadata` — доказательство происхождения. Их нельзя использовать как редактируемое тело и нельзя перезаписывать при косметической правке.

### `wiki_revisions`

Каждая ревизия содержит полный снимок:

- `article_id`, `revision`;
- `title`, `body_html`, `body_text`;
- `source_format`, `media_json`;
- `editor_name`, `created_at`, `published_at`, `note`.

Уникальность — `(article_id, revision)`. Физический `DELETE` статьи каскадно удалил бы ревизии, но wiki API использует мягкое удаление и не меняет контент/историю.

### Семантика публикации

Публичная статья — **последняя ревизия с `published_at IS NOT NULL`**, а не просто строка `wiki_articles` со `status='published'`.

Поэтому:

- сохранение опубликованной статьи создаёт следующую ревизию-черновик и переводит текущий снимок в `draft`;
- предыдущая опубликованная ревизия остаётся видимой до новой публикации;
- новая статья без опубликованной ревизии остаётся приватной;
- restore копирует старую ревизию в новую ревизию-черновик, а не перематывает историю назад;
- `has_published_revision` в API означает «есть хотя бы одна публично видимая ревизия», а не «текущий снимок опубликован».

### Мягкое удаление и восстановление

- `delete` выставляет парные `deleted_at`/`deleted_by` и обновляет audit-поля; контент, ревизии, source и metadata не меняются.
- Каталог `status=deleted` показывает корзину; `draft` и `published` исключают tombstone.
- `get`, просмотр source и история доступны для tombstone; save/publish/restore запрещены.
- `recover` очищает только tombstone. Он не принимает ревизию и не восстанавливает содержимое.
- `restore` — другая операция: создаёт новую ревизию-черновик из выбранной исторической ревизии.
- Публичный генератор исключает корзину, но проверяет slug всех статей, включая tombstone.

## Безопасный рендер VK и HTML

[`db/wiki_render.py`](../../db/wiki_render.py) — независимый рендер, а не перенос исходного Nuxt/Vue-кода.

Контракт:

- разрешены только конкретные текстовые теги, таблицы, ссылки, безопасные цвета/выравнивание и медиа;
- scripts, styles, SVG, forms, objects, inputs, embeds и другой активный контент удаляются;
- void-элементы из drop-list не попадают в skip-stack: удаление `input`/`embed` не скрывает последующий текст и корректно завершается при закрытии родительского `form`;
- VK-упоминания `id...` и `club...` ведут на профили VK, а не в пустой поиск вики;
- URL — только `http/https`, без credentials и whitespace;
- внутренние ссылки `/wiki/...` разрешены;
- iframe допускаются только для YouTube `/embed/`, VK `/video_ext.php`, Vimeo `/video/` и Rutube `/play/embed/`;
- iframe получают sandbox и ограниченные permissions;
- VK headings, lists, tables, links, photos, videos и вложенные `{{Hider}}` поддерживаются;
- hider рендерится как `<details class="hider">` с `<summary>` и отдельным телом;
- неизвестные фото/video tokens становятся безопасными ссылками и issue records;
- неоднозначная внутренняя ссылка по заголовку ведёт в поиск вики, а не угадывает статью.

Публичный генератор повторно прогоняет сохранённый HTML через тот же контракт. Это защита в глубину: WYSIWYG, API и публичная сборка не полагаются только на одну проверку.

## Импорт

[`db/wiki_import.py`](../../db/wiki_import.py) по умолчанию работает как dry-run. Он:

1. проверяет SHA-256 JSONL по `archive-manifest.json`;
2. валидирует `legacy_id`, title, source, `editorSystem`, photos/videos и history;
3. назначает детерминированный slug `p<legacy_id>`;
4. рендерит VK/HTML и собирает issues;
5. проверяет уже существующие `legacy_id`;
6. при `--apply` вставляет новые статьи одной транзакцией.

Повторный импорт сверяет immutable identity уже существующей статьи: `slug`, `source_format`, `legacy_source` и `legacy_metadata`. Редактируемые title/body намеренно не сравниваются, поэтому повторный `--apply` не затирает правки лороведа. Несовпадение provenance останавливает импорт. Пустой source остаётся пустой статьёй. Импорт создаёт revision 1 с `published_at` и note `импорт wiki-pages`.

### Выполненная локальная последовательность

Схема применена и импорт завершён. Команды фиксируют выполненные шаги; перед повторным `--apply` нужны backup, dry-run и проверка provenance:

```bash
python db/build_db.py
python db/wiki_import.py --db data/nst.db
python db/wiki_import.py --db data/nst.db --apply
python db/validate.py
python build_wiki.py --db data/nst.db --output wiki
```

Команда `build_db.py` не только достраивает схему, но и выполняет обычный pool import, поэтому её тоже запускают после backup. `--rebuild` запрещён, если в базе есть wiki-статьи или ревизии.

Перед `--apply` dry-run должен показать ожидаемые `new`, `existing`, `empty`, `problematic` и issues. Первичный перенос дал 749 новых статей; повторный dry-run должен показать 749 existing и 0 new.

### Отчёт импорта

JSON-отчёт содержит:

- `applied`, `total`, `new`, `existing`;
- `empty`, `problematic`, `issues`;
- построчный список `legacy_id`, slug, title, source_format, action и rendering issues.

Импорт не отправляет данные во внешние сервисы. Передача в Neon — отдельная операция `db/sync.py`, требующая backup и явного решения оператора.

## WYSIWYG-админка

Production-страница: [`wiki/admin/index.html`](../../wiki/admin/index.html).

Исходники:

- `wiki/admin/src/main.js` — состояние и действия;
- `src/api.js` — транспорт;
- `src/model.js` — payload/preview/URL rules;
- `src/extensions.js` — TipTap extensions;
- `src/style.css` — интерфейс;
- `test/*.test.js` — Node tests.

Сборка:

```bash
cd wiki/admin
npm install
npm run build
npm test
```

Готовые `index.html` и `assets/` являются production-артефактами. Node/Vite нужны только для разработки; браузер публичной страницы их не загружает.

Возможности:

- список, поиск, фильтр и пагинация;
- создание, сохранение черновика и публикация;
- мягкое удаление в корзину и recover без изменения ревизий;
- preview в sandboxed iframe с `script-src 'none'`;
- история и restore;
- просмотр неизменяемого VK/HTML source;
- ссылки, изображения и видео по URL;
- hiders и таблицы;
- мобильный возврат из редактора к списку;
- предупреждение о несохранённых изменениях;
- обработка конфликта после устаревшего `expect`.

Токен хранится только в `sessionStorage` под ключом `nstEditorToken`. Он не встраивается в HTML и не сохраняется в localStorage.

API base выбирается так:

1. `?api=` — только same-origin или loopback;
2. `<meta name="nst-editor-api">` — явно доверенная настройка сборки;
3. на локальном origin — `http://127.0.0.1:8090`;
4. иначе — относительный `/api`.

Произвольный удалённый `?api=` не получает токен. Мета-настройка может указывать удалённый адрес, поэтому она должна контролироваться оператором.

## HTTP API

Вики использует тот же `serve.Handler`, token, Origin-проверку и JSON-ошибки, что и редактор матчей. Всего 9 endpoint patterns:

| Метод и путь | Назначение |
|---|---|
| `GET /api/wiki/articles?q=&status=&limit=&offset=` | Список и поиск статей; `status=deleted` — корзина |
| `GET /api/wiki/articles/<id-or-slug>` | Текущий snapshot, `legacy_source` и `has_published_revision` |
| `GET /api/wiki/articles/<id-or-slug>/revisions` | История ревизий |
| `POST /api/wiki/articles` | Создать draft |
| `POST /api/wiki/articles/<id-or-slug>/save` | Сохранить следующую draft-ревизию |
| `POST /api/wiki/articles/<id-or-slug>/publish` | Опубликовать текущую ревизию |
| `POST /api/wiki/articles/<id-or-slug>/restore` | Создать draft из выбранной ревизии |
| `POST /api/wiki/articles/<id-or-slug>/delete` | Мягкое удаление в корзину |
| `POST /api/wiki/articles/<id-or-slug>/recover` | Очистить только tombstone |

Все live wiki GET/POST требуют editor token (`Bearer` или сырой токен). Лимит тела wiki — **1 MiB**; обычные edit-запросы остаются 64 KiB. Wiki GET имеет собственный JSON guard; отдельного `/source` endpoint нет — source входит в GET статьи.

Save/publish/restore/delete/recover требуют `expect` — номер текущей ревизии. `expect` принимает только целые `int` или integer strings; `bool`, `float` и другие строки отклоняются. Повторная публикация текущей опубликованной ревизии запрещена.

SQLite использует `BEGIN IMMEDIATE`; PostgreSQL блокирует `wiki_articles` и `wiki_revisions` в `SHARE ROW EXCLUSIVE MODE`. Это закрывает проверку номера ревизии и запись одной wiki-транзакцией.

Поиск использует буквальный `instr(fold(...))`; `%` и `_` не являются wildcards. Для PostgreSQL `instr` переводится в `strpos`, а `fold(x)` — в `lower(trim(regexp_replace(coalesce(x, ''), '[[:space:]]+', ' ', 'g')))`, поэтому `NULL` становится пустой строкой, а повторные пробелы и табуляции сворачиваются так же, как в SQLite. Перевод покрывает колонки, `?` и уже связанные параметры `%(pN)s`.

## Публичная генерация

[`build_wiki.py`](../../build_wiki.py) читает последнюю опубликованную ревизию каждой статьи и создаёт:

- `wiki/index.html` — каталог с поиском и сортировкой;
- `wiki/<slug>.html` — статьи;
- `wiki/search-index.json` — данные клиентского поиска;
- `wiki/sitemap.xml`;
- `.nst-wiki-manifest.json` — список файлов, которыми владеет генератор.

Защита сборки:

- проверяются все slug, включая неопубликованные drafts и корзину;
- `index` зарезервирован;
- output не может быть корнем проекта или его родителем;
- генератор отказывается перезаписывать или удалять HTML, которого нет в его manifest;
- новые файлы сначала пишутся во временный каталог;
- перед заменой managed-файлы сохраняются в backup; ошибка замены, stale cleanup или manifest replace откатывает всё дерево и manifest;
- удаляются только устаревшие файлы из предыдущего manifest;
- manifest записывается последним;
- `admin/` и `assets/` генератор не трогает.

У пустой опубликованной статьи показывается честная подпись «В этой статье пока нет текста». Заголовки получают anchors/TOC, включая headings с безопасными style-атрибутами.

### Клиентский поиск

`templates/wiki_index.html` действительно импортирует и вызывает `mountWikiSearch()` из `./assets/wiki.js`. Скрипт:

- загружает `search-index.json`;
- синхронизирует `q` через `history.replaceState`;
- фильтрует title/text после NFKC + lowercase через буквальный `includes`;
- сортирует результаты;
- показывает по 50, поддерживает reset и «Показать ещё»;
- фильтрует некорректные URL до пагинации;
- использует `textContent`, а не `innerHTML`;
- при ошибке оставляет server-rendered каталог, отключает controls и сообщает «Показана версия страницы».

`%` и `_` — обычные символы, не SQL/LIKE-wildcards.

## Синхронизация SQLite ↔ PostgreSQL

`TABLES_ORDER` и `IDENTITY_TABLES` включают `wiki_articles` и `wiki_revisions`; полный срез теперь содержит 16 таблиц.

Перед PostgreSQL `TRUNCATE` выполняется preflight полной локальной схемы относительно `db/schema.sql`. Если таблица/колонка/порядок колонок не совпадает, `push` останавливается до открытия PostgreSQL и до разрушительного SQL. Это предотвращает замену серверной вики пустой или устаревшей локальной схемой.

Sync по-прежнему является полной заменой, не merge. Равенство row counts не доказывает равенство содержимого. На 2026-11-28 локальный wiki-срез в PostgreSQL не синхронизирован; live PostgreSQL CRUD/import/search tests не запускались.

Известный пробел: нет upgrade path для старой `wiki_articles` без tombstone-колонок `deleted_at`/`deleted_by`.

## Сборка и Vercel

`build_all.py` содержит 15 шагов: 13 builders, условный hosted pull и финальный `copy_to_deploy()`. `build_wiki.py` — шаг 14, copy — шаг 15. `--from-store` сохраняет wiki-данные, потому что пропускает только пересоздание pool/store/live срезов.

`copy_to_deploy()` использует `.nst-wiki-manifest.json` и `.nst-wiki-admin-manifest.json`, staging, ownership checks и общий `portal/file_publish.py`:

- копирует сгенерированные wiki HTML, search index, sitemap и ровно `assets/wiki.js`/`assets/wiki.css`;
- включает оба публичных asset в итоговый manifest;
- удаляет только stale-файлы из предыдущего manifest в `deploy/wiki/`;
- обновляет `deploy/wiki/admin` через staging и копирует только `index.html` и compiled `assets`;
- при ошибке замены, stale cleanup или manifest replace откатывает managed-дерево и manifest;
- не публикует `src`, `test`, `node_modules`, package files и Vite config.

[`.vercelignore`](../../.vercelignore) дополнительно исключает из загрузки/публикации:

- `archive/`, `docs/`, `tests/`, `scratch/`, `deploy/`;
- `.env`, `.vercel/`, SQLite и caches;
- admin sources/tests/package files/node_modules.

Он намеренно оставляет:

- production `wiki/admin/index.html` и `wiki/admin/assets/`;
- сгенерированные публичные wiki pages/assets;
- Python runtime/API;
- данные, необходимые сборке.

`functions.excludeFiles` в `vercel.json` влияет только на bundle Function. Контроль статических файлов выполняет `.vercelignore`.

## Валидация и тесты

После появления wiki-таблиц валидатор добавляет семь проверок:

1. текущий снимок статьи совпадает с текущей ревизией;
2. опубликованная статья имеет опубликованную ревизию и совпадающий timestamp;
3. известен `source_format`;
4. известен `status`;
5. slug безопасен и не равен `index`;
6. `legacy_metadata` — JSON-объект;
7. `media_json` — JSON-объект.

До миграции отсутствие wiki-таблиц не считается ошибкой. После импорта `python db/validate.py` сообщил: `OK: инварианты матчей (23) и вики (7) выполнены`.

Тестовый fingerprint в `tests/conftest.py` включает `wiki_articles`/`wiki_revisions`; глобальный editor `revision()` и `publication_revision()` пока их не включают.

Основные тестовые модули:

- `tests/test_wiki_schema.py`;
- `tests/test_wiki_render.py`;
- `tests/test_wiki_crud.py`;
- `tests/test_wiki_import.py`;
- `tests/test_wiki_public.py`;
- `tests/test_wiki_admin.py`;
- `wiki/admin/test/*.test.js`.

Подтверждённые результаты на 2026-11-28:

```text
python db/validate.py: OK, 23 match + 7 wiki invariants
tests/test_wiki_public.py + tests/test_wiki_admin.py: 55 passed, 7 skipped
tests/test_pg.py + tests/test_wiki_render.py: 40 passed, 1 skipped
tests/test_transport.py: 43 passed
npm test: 26/26
npm run build: success, Vite v8.4.0, 63 modules; предупреждение о build.outDir
python build_all.py --from-store: success, «Вики: 749 статей, 140 пустых»
NST_RUN_LIVE_TESTS=0 python -m pytest -ra: 533 passed, 11 skipped
```

Skip-расшифровка полного набора: 1 live-перевод PG, 4 live-записи PG, 6 Windows-symlink-тестов без привилегии создания ссылок.

`tests/test_wiki_render.py` включает регрессии VK-упоминаний: `[[id...|Имя]]` и `[[club...|Имя]]` становятся профильными ссылками VK, а не `/wiki/index.html?q=...`; отдельные sanitizer-тесты требуют сохранять текст после удалённых `input`/`embed` и после вложенных void-элементов в удалённом `form`.

Полный non-live Python suite текущего дерева выполнен: **533 passed, 11 skipped** (`179.22s`). Предыдущий результат 496/5 относится к дереву до последних wiki-правок и устарел.

### Browser-структурные проверки

На локальном `http://127.0.0.1:4173`:

- «Сокол» — 2 результата; reset — 749 статей и 50 карточек; «Показать ещё» — 100;
- `%` — 33, `_` — 404, `%_` — 0;
- `S. NHL 94` открылась, canonical `https://nekketsu.site/wiki/p53279627.html`, content hash присутствует;
- console errors/warnings на публичной странице не обнаружены;
- admin login screen загрузился без console errors.

Pointer click, visual/mobile screenshot и authenticated admin golden path **не выполнены**: in-app browser viewport был `0x0`/hidden, а ввод токена автоматизацией запрещён. Визуальный успех не утверждается.

Представительные пути `.vercelignore` проверены локально: 25 исключены, 21 включён, 0 mismatches. Это не реальная Vercel-сборка.

## Что ещё не проверено

- обычный `build_all.py` без `--from-store` после импорта (полная `--from-store`-сборка выполнена);
- pointer click, visual/mobile screenshot и authenticated admin golden path;
- live PostgreSQL CRUD/import/search;
- реальное создание Windows symlink/junction в runtime публикаций (тесты покрывают отказы через mock; привилегии создания ссылок нет);
- поведение PG-коллаций для `lower()` и `[[:space:]]` в переводе `fold()`;
- реальный Vercel build/deploy и composition статических файлов;
- соответствие production Neon текущему локальному срезу;
- upgrade path для старой `wiki_articles` без tombstone-колонок.

Локальная SQLite уже содержит 749 статей, но до sync/deploy нельзя утверждать, что `/wiki` или все 749 статей опубликованы в production.

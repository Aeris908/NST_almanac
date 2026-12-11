# 02. Архитектура и потоки данных

## Общая картина

Проект состоит из трёх контуров:

1. **Offline/build-контур:** Python импортирует и нормализует источники, считает рейтинг, проверяет базу и генерирует статические страницы/JSON.
2. **Публичный read-контур:** браузер загружает HTML, встроенные payload и ленивые content-addressed JSON-куски.
3. **Editor/write-контур:** локальный Python HTTP-сервер или Vercel Python Function принимает изменения, работает с SQLite/Postgres, ведёт журнал и возвращает preview/delta.

Это не монолитный динамический сайт и не SPA. Большая часть публичной аналитики заранее вычисляется при сборке; сервер нужен прежде всего для редактора и синхронизации.

```mermaid
flowchart TB
    subgraph Sources[Источники и носители]
        VK[Архив ВКонтакте и live JSON]
        SC[Sportcup snapshot]
        Seasons[Сезонные JSON и CSV]
        Special[Специальные турниры]
        Teams[Командный архив и recovery]
        Quotes[Цитаты и аудиоманифесты]
        WikiArchive[Сохранённый экспорт wiki-pages: 749 статей]
    end

    subgraph Build[Python build pipeline]
        Import[build_db / import_stores / import_live]
        WikiImport[wiki_import / wiki_render]
        Queue[elo_review_queue]
        Validate[validate: matches + wiki]
        Elo[rating_history / master_table / elo]
        Pages[Генераторы HTML и JSON]
        WikiPages[build_wiki: index / articles / search / sitemap]
    end

    DB[(data/nst.db — SQLite)]
    PG[(Neon / PostgreSQL)]
    Static[index / soccer / players / quotes / queue / wiki + site-data]
    Browser[Браузер посетителя]
    Editor[Браузер лороведа]
    API[db/serve.py или api/handler.py]

    Sources --> Import --> DB
    WikiArchive --> WikiImport --> DB
    DB --> Queue --> DB
    DB --> Validate
    DB --> Elo --> Pages
    DB --> Pages
    DB --> WikiPages
    Quotes --> Pages
    Pages --> Static --> Browser
    WikiPages --> Static
    Static --> Browser
    Static --> Editor
    Editor -->|Bearer token, preview/persist| API
    API --> DB
    API --> PG
    API -->|delta / queue / journal| Editor
    DB <-->|полная замена среза| PG
```

## Архитектурные границы

### Источники → нормализованная база

Разные источники имеют разные правила идентичности:

- pool импортируется по `(source, source_ref)` и не перезаписывает уже существующие записи;
- сезонные/store-носители могут пересоздавать свой **неманипулируемый** срез;
- `manual=1` защищает отредактированные матчи от пересборки;
- `incoming.conflict` сохраняет спор вместо молчаливой замены;
- `duplicate_of` и `hidden_by` отдельно описывают дубль и сокрытие витрины;
- `void` — обратимое soft deletion, а не физическое удаление.

Стабильность содержимого не гарантирует стабильность внутренних ID после повторного store-import. Поэтому внешние связи и решения нельзя строить только на предположении, что ID вечны.

### База → аналитика

Нормализованные таблицы читаются двумя разными уровнями:

- SQL views `v_singles_pool` и `v_rating_pool` дают пул для SQL-аналитики;
- `db/rating_history.py` формирует **каноническую историю рейтинга**, которая шире SQL-пула и включает каталог/кубки по своим правилам.

Это разные области: 402 строки `v_rating_pool` и 2 584 результата canonical rating history — не противоречие сами по себе.

### Аналитика → страницы

`portal/master_table.py` и `portal/elo.py` создают мастер-таблицу; `portal/player_profiles.py` и `portal/build_soccer.py` собирают футбольную страницу. Отдельные генераторы создают каталог, цитатник, главную, очередь и статическую вики. `build_wiki.py` читает последнюю опубликованную ревизию каждой статьи, а не текущий draft-снимок.

Тяжёлые/дополнительные данные выносятся в `site-data/`. Имя файла включает SHA-256 содержимого (`portal/lazy_data.py`), поэтому изменение payload меняет URL и обходит устаревший браузерный кеш.

### Страница → API

Редактор использует JavaScript `editor.js`, API base выбирается так:

1. query-параметр `?api=`;
2. `<meta name="nst-editor-api">`;
3. локально — `http://127.0.0.1:8090`;
4. на hosted-странице — относительный `/api`.

Произвольный `?api=` — функциональная гибкость и одновременно риск утечки Bearer-токена на сторонний origin. Безопасная конфигурация должна ограничивать адрес доверенным источником.

Wiki admin применяет более строгое правило: `?api=` разрешает только same-origin или loopback, а явно доверенный удалённый адрес можно задать через `<meta name="nst-editor-api">`. Токен хранится в `sessionStorage`.

`queue.js` проще: локально использует `127.0.0.1:8090`, иначе относительный `/api`; пользовательский `?api=` не поддерживает.

## Выбор хранилища

| Режим | Хранилище | Когда используется | Ограничения |
|---|---|---|---|
| Локальная сборка | SQLite `data/nst.db` | Импорт, аналитика, тесты, локальный редактор | Один файл; копии и блокировки должны контролироваться |
| Vercel editor | PostgreSQL через `NST_POSTGRES_URL` | Hosted `/api/*` | Требует psycopg и полной совместимости SQL |
| Vercel с `NST_DB_PATH` | Явный SQLite path | Исключительная конфигурация Function | Serverless filesystem не является долговечным сетевым диском; не считать production persistence без проверки |
| Preview | Временная SQLite-копия | Любой preview | PostgreSQL читается из одного read-only snapshot; схема копии создаётся из `db/schema.sql`, локальный `data/nst.db` не требуется |

`db/store.py` выбирает подключение, `db/pg.py` переводит часть SQLite SQL/DDL в PostgreSQL. Это адаптер, а не полная независимость от SQLite: в `db/publish.py` и восстановлении удалённых строк остались SQLite-specific конструкции.

## Поток чтения публичной страницы

1. Браузер запрашивает HTML.
2. Генератор уже встроил основной payload.
3. `site-data.js` при необходимости загружает chunk по content-hash URL.
4. JavaScript строит таблицы, карточки, H2H и детализацию.
5. Запросы дедуплицируются; повторные вызовы того же chunk не создают параллельную загрузку.
6. Состояние поиска/вида может сохраняться локально, но серверной сессии нет.

Следствие: публичная страница может работать без API редактора, но полностью сломанный `soccer.js` или несовпадение payload остаётся клиентской проблемой.

## Поток правки

1. Лоровед открывает `soccer.html?edit=1` и вводит общий токен.
2. `editor.js` запрашивает `/api/state`, затем при необходимости search/doc/queue/log.
3. Пользователь формирует операцию.
4. `/api/edit` с `persist=false` выполняет операцию на временной копии базы.
5. Клиент показывает diff/delta и требует подтверждения.
6. С persist сервер проверяет `expect`, выполняет ту же операцию в целевой базе, пишет `corrections` и коммитит.
7. Ответ содержит изменения и новую ревизию; клиент обновляет UI.
8. Публичная статика **не меняется**, пока оператор отдельно не выполнит сборку/публикацию.

`expect` считается до snapshot/write и охватывает не все редактируемые поля. Общей транзакционной блокировки «проверить ревизию → снять before → записать» нет.

## Поток редактирования и публикации вики

1. Лоровед открывает `/wiki/admin/` и вводит общий токен.
2. WYSIWYG читает статью и её ревизии через `/api/wiki/*`.
3. Save создаёт полный snapshot следующей ревизии и переводит текущий снимок в `draft`.
4. Preview выполняется в sandboxed iframe без scripts.
5. Publish помечает текущую ревизию опубликованной; предыдущая публичная ревизия заменяется только сейчас.
6. `build_wiki.py` выбирает последнюю ревизию с `published_at` и генерирует HTML/search/sitemap.
7. Оператор публикует статику; до этого шага сайт не меняется.

В отличие от match editor, wiki save/publish/restore требуют `expect` и выполняют проверку ревизии под транзакционной блокировкой.

## Поток очереди лороведа

1. Импорт обнаруживает совпадение или конфликт.
2. Задача сохраняется в `incoming`; спорный источник и ссылки остаются привязаны к задаче.
3. `queue.html` встраивает snapshot задач при генерации.
4. После входа кабинет запрашивает актуальный `/api/queue`.
5. Решение сначала обязано пройти preview.
6. Клиент передаёт `task_id`, версию и выбранные действия.
7. Сервер повторно проверяет версию/статус и атомарно применяет допустимое решение.
8. Журнал позволяет выполнить ограниченный grouped undo.

Статический snapshot очереди доступен до авторизации. Поэтому `queue.html` не следует считать конфиденциальным кабинетом.

## Поток синхронизации и публикации

```mermaid
sequenceDiagram
    participant O as Оператор
    participant L as Локальная SQLite
    participant P as Neon/Postgres
    participant B as build_all.py
    participant V as Vercel

    O->>L: Резервная копия нужного среза
    alt Получить hosted-правки
        O->>P: db/sync.py status
        O->>P: db/sync.py pull
        P-->>L: Полная замена 16 таблиц
    else Передать локальный срез
        O->>L: db/sync.py push
        L-->>P: Полная замена 16 таблиц
    end
    O->>B: build_all.py --from-store
    B->>L: Проверки, Elo, страницы, build_wiki
    B-->>V: Publish/deploy
    V-->>O: Новая статика и /api Function
```

Синхронизация — не merge. Равенство row counts в `status()` не доказывает равенство содержимого. Перед заменой требуется резервная копия именно того среза, который могут потерять. Перед PostgreSQL `TRUNCATE` `push` сверяет полную локальную схему с `db/schema.sql`, включая wiki-таблицы и порядок колонок.

## Deployment boundary

- `vercel.json` направляет `/api/(?<handle>.*)` в `/api/handler`.
- Локальный и hosted API наследуют один `serve.Handler`; отдельного HTTP-контракта Vercel нет.
- Function ограничена 60 секундами.
- Build command использует изолированное `uv run --no-project --with-requirements requirements.txt`.
- `outputDirectory` — корень репозитория.
- `excludeFiles` влияет на bundle Function, но не означает исключение этих файлов из статической публикации;
- `.vercelignore` исключает archive/docs/tests/admin sources из загружаемой статики, сохраняя production admin assets;
- Python version и dependency lockfile явно не зафиксированы.

## Надёжность и операционные свойства

Сильные стороны текущей архитектуры:

- один HTTP-handler для локальной и hosted среды;
- проверяемые SQL-инварианты до генерации;
- preview без записи в живую базу;
- журнал полей и grouped operation id;
- content-addressed frontend chunks;
- full-snapshot sync в транзакции с проверкой foreign keys после pull;
- тесты используют копию SQLite и не должны править рабочую базу.

Слабые места:

- shared token без индивидуальной атрибуции;
- неполный optimistic lock;
- PostgreSQL-независимость не завершена;
- production SQLite на Vercel потенциально эфемерен;
- ручная публикация и ручной sync;
- публичная очередь и XSS-поверхности;
- отсутствие зафиксированной CI и полного regression/E2E-контура.

## Открытые архитектурные вопросы

1. Нужен ли отдельный migration/merge-контур вместо полной замены среза?
2. Как ограничить trusted API base, не ломая локальную разработку?
3. Следует ли расширить revision до хеша всего редактируемого состояния?
4. Нужны ли отдельные аккаунты и аудит по лороведу?
5. Где должен постоянно храниться SQLite, если Vercel выбран как editor host?
6. Как согласовать определения аналитики между мастер-таблицей, каталогом и H2H?

# 07. Редактор, очередь лороведа и HTTP API

## Общая реализация

Локальный сервер `python db/serve.py` и Vercel `api/handler.py` используют один `serve.Handler`. Vercel-наследник добавляет восстановление пути, привязку базы и JSON-guard на необработанные исключения. Отдельной копии HTTP-контракта нет.

Основные константы `db/serve.py:45-81`:

```python
TOKEN_ENV = "NST_EDITOR_TOKEN"
NAME_ENV = "NST_EDITOR_NAME"
ORIGINS_ENV = "NST_EDITOR_ORIGINS"
DEFAULT_ORIGINS = "http://127.0.0.1:8000 http://localhost:8000"
MAX_BODY = 64 * 1024
WIKI_MAX_BODY = 1024 * 1024
```

Локальный listener по умолчанию — `127.0.0.1:8090`. Статическую страницу обычно обслуживают отдельно, например `python -m http.server 8000`.

## Активация и API base

Редактор включается только при единственном query-параметре `edit=1`.
`edit=0`, пустое значение и повторяющиеся параметры редактор не включают.

Корень API проверяется **до чтения сохранённого токена**:

- свой origin разрешён;
- на loopback-странице разрешены локальные серверы `127.0.0.1`, `localhost`,
  `[::1]` на порту 8090;
- meta `nst-editor-api` задаёт явно доверенный HTTPS-корень, включая точный
  path prefix; `.` означает свой origin;
- `?api=` выбирает только уже разрешённый корень, но не создаёт новое доверие.

Userinfo, scheme-relative URL, опасные схемы, неоднозначные пути и несколько
`api` отклоняются. Все запросы используют `redirect: "error"`: сервер должен
отвечать по каноническому адресу, а не перенаправлять запрос с токеном.

Обычные адреса:

- локально: `http://127.0.0.1:8000/soccer.html?edit=1`;
- hosted: относительный `/api`, если meta собрана как `.`.

Недоверенный `?api=` отключает редактор с сообщением об ошибке, не читая токен
и не отправляя запрос. Доверие к meta предполагает контроль над HTML сборки.

## Авторизация и CORS

Проверка:

```python
given = (self.headers.get("Authorization") or "").removeprefix("Bearer ").strip()
return bool(token()) and hmac.compare_digest(given, token())
```

Принимается и `Bearer <token>`, и сырой токен. Имя редактора берётся из `NST_EDITOR_NAME` или `"Лоровед"`; поле из тела запроса не задаёт личность.

Если `NST_EDITOR_TOKEN` не задан, `token()` возвращает пустую строку, `_authorized()` всегда отказывает, а `main()` завершает процесс до открытия listener. Публичного fallback-токена нет.

Origin проверяется через `urllib.parse.urlsplit`:

- запрос без `Origin` допускается, но по-прежнему требует bearer-токен;
- точный строкой совпадающий origin из `NST_EDITOR_ORIGINS`/defaults разрешён;
- origin с точным `netloc == Host` считается своим;
- HTTP-origin на `localhost` или `127.0.0.1` разрешён только если его порт явно присутствует в allowlist; эти два hostname считаются синонимами;
- Vercel-origin доверяется только при точном совпадении с allowlist и схеме HTTPS; сам суффикс `.vercel.app` доверием не является;
- userinfo, путь, query, fragment, невалидный порт и near-miss host вроде `localhost.attacker.example` отклоняются с 403.

CORS не заменяет token и сам по себе не авторизует запись. Динамические preview-адреса Vercel нужно явно перечислять в `NST_EDITOR_ORIGINS`; project-wide wildcard не поддерживается.

Preflight `OPTIONS` не требует token:

- 204;
- `Authorization, Content-Type`;
- `GET, POST, OPTIONS`;
- max-age 600;
- чужой Origin — 403.

## Endpoints

Все live GET/POST после Origin требуют token.

| Метод и путь | Вход | Ответ | Ошибки/особенности |
|---|---|---|---|
| `GET /api/state` | Нет | `{ok, revision, publication_revision, matches, visible, manual, corrections_live, queue}` | 401, 403, 404 |
| `GET /api/log?limit=20` | `limit` | `{ok, entries, operations}` | entries 1–200; operations 1–20; нечисловое значение локально может оборвать соединение |
| `GET /api/queue[?task_id=id]` | Необязательный ID | `{ok, tasks}` | Только `conflict`; нечисловой ID локально не обёрнут |
| `GET /api/containers` | Нет | `{ok, docs, seasons, disciplines}` | 401/403 |
| `GET /api/doc?doc_key=...` | Ключ документа | `{ok, doc}` | Нет документа → `EditError`; локальный GET не превращает его в 400 |
| `GET /api/players?q=&limit=30` | Поиск, limit 1–200 | `{ok, players}` | Нечисловой limit может дать локальную необработанную ошибку |
| `GET /api/search` | `season`, `tournament`, `tour`, `player`, `include_hidden` | `{ok, total, shown, fetched, collapsed, rows, seasons, tournaments}` | `include_hidden` принимает `1/true/yes` |
| `GET /api/publish` | Нет | `{ok, requests, corrections_live}` | На PostgreSQL статически вероятен SQLite-specific сбой |
| `POST /api/locate` | `{a,b,season?,tour?,score?,include_hidden?}` | `{ok, candidates}` | `p1/p2` как aliases для `a/b` |
| `POST /api/edit` | `{operation,args,persist,expect}` | Фиксированный объект `mutate()` | 400 на validation/conflict; 500 на прочих исключениях |
| `OPTIONS *` | Preflight | 204 + CORS | Token не требуется |

### Wiki API: 9 endpoint patterns

| Метод и путь | Вход | Назначение/особенности |
|---|---|---|
| `GET /api/wiki/articles` | `q`, `status`, `limit`, `offset` | Список/поиск; `status=deleted` показывает корзину |
| `GET /api/wiki/articles/<id-or-slug>` | ID или slug | Текущий snapshot, `legacy_source` и `has_published_revision`; отдельного `/source` нет |
| `GET /api/wiki/articles/<id-or-slug>/revisions` | ID или slug | Полная история, включая tombstone |
| `POST /api/wiki/articles` | Поля новой статьи | Создать draft |
| `POST /api/wiki/articles/<id-or-slug>/save` | Контент + `expect` | Создать следующую ревизию-черновик |
| `POST /api/wiki/articles/<id-or-slug>/publish` | `expect` | Опубликовать текущую ревизию |
| `POST /api/wiki/articles/<id-or-slug>/restore` | `revision` + `expect` | Создать draft из выбранной исторической ревизии |
| `POST /api/wiki/articles/<id-or-slug>/delete` | `expect` | Мягкое удаление: только `deleted_at`/`deleted_by` и audit-поля |
| `POST /api/wiki/articles/<id-or-slug>/recover` | `expect` | Очистить только tombstone; ревизию не принимает |

Все wiki GET/POST требуют token. `draft`/`published` исключают корзину, `deleted` показывает только её. Для tombstone доступны get/source/history, но save/publish/restore запрещены. Публичная генерация исключает корзину, но проверяет slug всех статей.

Неизвестный путь возвращает 404 только после авторизации. JSON — UTF-8, `Cache-Control: no-store`.

## Тело запроса и ошибки

POST:

- максимум 64 KiB для матчевого editor API и 1 MiB для `/api/wiki/*`;
- дефекты разбора HTTP-заголовков, включая пробел/TAB перед двоеточием,
  отклоняются до чтения тела и вызова ядра: JSON 400, соединение закрывается;
- ровно один `Content-Length` из ASCII-цифр; любой `Transfer-Encoding`,
  повтор заголовка, знак/пробел/подчёркивание, превышение размера или усечённое
  тело — JSON 400 с закрытием соединения;
- только строгий UTF-8; автоопределения UTF-16/32 нет;
- не-JSON, повторяющиеся ключи на любой глубине, непарные Unicode-суррогаты,
  `NaN`, `Infinity` и переполнение дробного числа в бесконечность — 400;
- JSON не объект — 400;
- пустое тело трактуется как `{}`.

Общие проверки выполняются до ядра для edit, locate и всех wiki POST.
На ошибках тела сохраняется CORS разрешённого Origin. Корректный UTF-8,
emoji/парные суррогаты и конечные JSON-числа остаются допустимыми.

`POST /api/edit`: `persist` — только JSON boolean; отсутствие означает preview
(`false`). Строки `"false"`/`"true"`, числа и `null` вместо boolean не включают
запись, а отклоняются. `operation` — непустая строка, `args` — объект;
`expect` — непустая строка ревизии БД или `null`. Переданные ID и счёт должны
быть целыми int64, не boolean/float/числовыми строками; flags — boolean.
Типы вложенных `frame`/`games` также проверяются до `mutate()`.

Текстовое поле `editor` оставлено для совместимости, но не задаёт личность:
подпись всё равно берётся из серверной конфигурации. Неверный тип поля — 400.

Для POST:

- `EditError` → 400;
- `KeyError`, `TypeError`, `ValueError` → 400 «непонятный запрос»;
- прочее → 500 «сервер не справился».

Локальные GET матчевых endpoints не имеют общего try/except. Wiki GET уже обёрнут собственным guard и возвращает JSON 400/500. Vercel `_guarded()` превращает необработанные ошибки в JSON 500. Ошибки разбора тела после этой HTTP-правки возвращаются с CORS разрешённого Origin.

## Wiki: ревизии и optimistic locking

Save/publish/restore/delete/recover требуют `expect` — номер текущей ревизии статьи. Допускаются только целые `int` или integer strings; `bool`, `float` и другие строки отклоняются. Повторная публикация уже опубликованной текущей ревизии запрещена.

Транспорт проверяет **переданные** wiki `expect`, `revision`, `legacy_id` как
положительный int64 или строку целого числа; совместимые целочисленные строки
передаются ядру без преобразования. Переданные текстовые поля и `legacy_metadata`
проверяются на строку/объект. Отсутствие обязательных полей, существование статьи,
актуальность ревизии и допустимость операции по-прежнему проверяет wiki-ядро;
HTTP не подставляет недостающий `expect` и не добавляет wiki режим preview.

SQLite использует `BEGIN IMMEDIATE`; PostgreSQL блокирует `wiki_articles` и `wiki_revisions` в `SHARE ROW EXCLUSIVE MODE`. Проверка `expect` и запись выполняются в одной wiki-транзакции. Это отдельный контракт от матчевого `revision`: тестовый fingerprint включает `wiki_articles`/`wiki_revisions`, но глобальный editor `revision()` и `publication_revision()` пока их не включают.

## Операции

Полный список из `serve.OPERATIONS`:

| Операция | Назначение |
|---|---|
| `set-score` | Счёт всей связки матчей |
| `set-players` | Канонические ники, label/roster, пересборка `side_players` |
| `set-place` | Тур/лига/стадия и защита `source_place` |
| `set-date` | `YYYY`, `YYYY-MM`, `YYYY-MM-DD`, точность даты |
| `set-phase` | Regular/OT/PK/both и playoff flag |
| `set-rating` | Флаг участия в рейтинге с валидацией 1×1/score/year/void |
| `rate-scope` | Массовый rating flag по season/doc, с `skipped` |
| `set-source` | Список links выбранного матча; note — всей связки |
| `add-video` | Добавление video URL без удаления других источников |
| `set-provenance` | Опасная правка import key и provenance |
| `add-match` | Создание игры в doc/season, tournament/stage, sides/players |
| `add-tournament` | Создание документа/турнирной рамки |
| `set-doc` | Правка рамки документа |
| `drop-match` | Удаление матча с journalable restore |
| `drop-tournament` | Удаление документа/турнира |
| `rename-player` | Переименование игрока |
| `merge-player` | Слияние двух игроков |
| `void` / `unvoid` | Обратимое исключение/восстановление |
| `unhide` | Снять `hidden_by` только с выбранного показа |
| `publish-request` | Поставить запрос на публикацию; не меняет статику |
| `undo` | Откат `last`, `op:<label>` или correction ID |
| `review-task` | Решение задачи очереди, включая пакет игр |
| `review-existing` | Привязка существующего матча к задаче |

Большинство матчевых операций меняют всю связку `duplicate_of`/`hidden_by`. Исключения: `unhide` меняет одну строку; `set-provenance` — поля выбранной строки; `set-source` — links выбранной строки, note всей связки.

### Обязательные args

Транспорт проверяет наличие ключей:

- `add-video`: `match_id`, `url`;
- `set-score`: `match_id`, `s1`, `s2`;
- `set-players`: `match_id`, `sides`;
- `add-match`: `sides` и `doc_key`/`season`;
- `add-tournament`: `doc_key`, `title`;
- `set-doc`, `drop-tournament`: `doc_key`;
- `rename-player`: `player_id`, `nick`;
- `merge-player`: `keep_id`, `drop_id`;
- `review-task`: `task_id`, `decision`, `note`;
- `review-existing`: `task_id`, `match_id`, `outcome`, `note`;
- `undo`: `what`;
- остальные match operations — `match_id`;
- `publish-request` не имеет обязательных args.

`set-score` требует неотрицательные int. `set-players` требует список из двух непустых подписей. `set-source.links` — список пар `[kind,url]`. `rate-scope` требует season или doc_key.

### Видео

`add-video` не загружает файл:

- только `http/https`;
- обязателен hostname;
- credentials в URL запрещены;
- максимум 4096 символов;
- whitespace запрещён;
- точная пара video+URL не добавляется повторно.

Нет MIME-проверки, файлового хранилища или blob upload, потому что объектом является URL.

## Preview, persist и delta

> Реализация задачи №3 уже находится в рабочем дереве. Сведения ниже обновлены
> по `db/api.py` и `db/transactions.py`; live PostgreSQL отдельно не проверялся.

`api.mutate()`:

1. Проверяет editor и выбирает persist либо preview.
2. При persist берёт блокировку до проверки `expect`: SQLite `BEGIN IMMEDIATE`,
   PostgreSQL — `SHARE ROW EXCLUSIVE` для таблиц среза.
3. На том же соединении проверяет ревизию и материализует согласованный `before`.
4. Выполняет операцию и журналирование; вложенные commit откладываются до внешней
   границы `transactions.atomic`, вложенный rollback отменяет весь пакет.
5. Из той же транзакции материализует `after`, строит delta и ответ.
6. Только после успешной подготовки ответа фиксирует транзакцию; исключение
   в операции, журнале, пересчёте или ответе откатывает весь пакет.

Preview сначала создаёт согласованную копию, проверяет `expect` относительно
этой копии и выполняет то же транзакционное ядро только на ней.

Preview:

- `persisted=false`;
- `journal=[]`;
- реальная операция выполняется на копии;
- `op` может быть непустым;
- `revision_after` считается по **живой** БД, а не по preview-копии.

Persist:

- пишет в рабочую SQLite/Postgres;
- возвращает journal, op, linked/created/reverted/released, match, delta, comparison.

Delta:

- scalar → `[old,new]`;
- identity lists (`player`, `id`, `name`, `doc_key`, …) сравниваются по ключу;
- перестановка → `__order__`;
- изменение длины → `{"__length__":[old_len,new_len]}`;
- для затронутых игроков добавляется `match_history`.

### Копия для preview

- SQLite: `source.backup(destination)` во временный каталог для исходного preview.
- PostgreSQL и снимки активной write-транзакции: перенос таблиц с существующего
  согласованного соединения в SQLite по канонической схеме; `sync.pull` не нужен.
- Незакоммиченный SQLite writer нельзя снимать собственным `backup()`: поэтому
  снимки для пересчёта материализуются через SELECT того же соединения.
- Временные файлы удаляются в `finally`.

Шаблон — `db/schema.sql`; hosted preview не требует рабочую `data/nst.db`.

## Revision и optimistic locking

Editor revision — первые 16 hex SHA-256 согласованного снимка таблиц из
`db/api.py:REVISION_TABLES`: справочники, документы, игроки/алиасы, матчи/стороны/
составы/ссылки, incoming и действующие corrections. Входят все поля этих строк,
кроме служебных часов; пересобранные ID `side_players` и неиспользуемые стадии
не меняют ревизию. Намерение в действующем журнале входит в отпечаток.

Wiki и standings не входят в матчевую ревизию. Вики использует собственный номер
ревизии; полноту синхронизации проверяют отдельным содержательным fingerprint.
При persist проверка `expect`, запись и подготовка delta выполняются под одной
блокировкой на одном соединении. Это не превращает необязательный `expect`
в обязательный: клиент без него не получает защиту от устаревшего намерения.

`task_expect` очереди использует отдельный `edit_version`; общий `expect`
на сервере необязателен.

Обычная панель закрепляет `revision` успешного preview за операцией, аргументами
и состоянием формы. Обновление `/api/state` это основание не заменяет. Изменение
формы, смена панели или попытка записи требуют нового preview. Действия без
кнопки preview используют ревизию прочитанной панели; после конфликта панель
нужно открыть заново. Успешная собственная запись передаёт `revision_after`
следующему действию на этой панели.

HTTP-контракт строгий: `persist` — настоящий JSON boolean, по умолчанию `false`.
Строки `"false"`/`"true"`, числа и `null` возвращают JSON 400 без мутации.
`args` должен быть объектом; boolean не принимается вместо целого ID или счёта.
Ошибочные UTF-8, JSON, длина тела и неподходящие типы аргументов также дают
понятный JSON-отказ. Подпись редактора по-прежнему задаётся сервером, а не телом.

## Журнал и undo

`_write()`:

- создаёт `op = uuid.uuid4().hex[:12]`;
- пишет по строке на каждое изменённое поле;
- помечает `manual=1` всю связку;
- выполняет производственные updates до commit;
- пустая правка законна: journal пуст, commit есть, op случайный.

Undo:

- `last` — последняя операция;
- `op:<label>` — конкретная операция;
- numeric correction ID — одна запись.

Late-edit protection есть только для `op:<label>`. Numeric undo может частично откатить операцию. В документации queue сказано, что grouped undo всего пакета использует метку операции; это рекомендуемый путь.

## Очередь лороведа

API отдаёт только `conflict`. Задача содержит row, links, review matches/docs, `edit_version` и сведения источника.

`queue.html` встраивает snapshot задач **до авторизации**. После входа кабинет перечитывает `/api/queue`. Публичный HTML не следует считать защищённым хранилищем.

Черновики:

- ключ `nst-review-drafts-v1`;
- привязка к task ID и `sourceRef`;
- только локальный браузер;
- не синхронизируются между устройствами;
- изменение полей сбрасывает preview requirement;
- успешное сохранение удаляет черновик.

Правила сохранения:

- preview обязателен;
- версия задачи проверяется на сервере;
- games и verdict сохраняются одной транзакцией;
- командный пакет ограничен 30 играми;
- неизвестные ники в team review отклоняются, новый игрок из опечатки не создаётся;
- закрытую задачу нельзя решить повторно;
- источники прикрепляются к созданным/изменённым матчам.

Подробный пользовательский сценарий — [`docs/lore-review-editor.md`](../../docs/lore-review-editor.md).

## Публикация

`publish-request` только создаёт `publish_requests`. Сборка не запускается автоматически, `corrections` не пополняется. Очередь запоминает revision и число живых правок.

`db/publish.py` сейчас использует `sqlite_master`, `PRAGMA database_list` и `last_insert_rowid()`, поэтому `/api/publish` и publish-request на PostgreSQL требуют отдельной проверки/портирования.

## Известные риски API

| Риск | Доказательство | Следствие |
|---|---|---|
| Ошибка доверенной конфигурации API | meta `nst-editor-api` в HTML | Доверенный HTTPS-корень должен контролироваться владельцем; query сам по себе доверие не расширяет |
| Неверная конфигурация CORS allowlist | `serve.py` `_origin()` | Динамический Vercel preview нужно явно перечислить в `NST_EDITOR_ORIGINS`; near-miss origins уже отклоняются |
| Общий identity | `editor_name()` | Невозможно различить нескольких лороведов в журнале |
| Необязательный `expect` | Клиент может не передать ревизию | Без `expect` проверка устаревшего намерения не выполняется |
| Ошибки локальных не-wiki GET без JSON | нет общего guard | Обрыв вместо внятного 400/500; wiki GET уже защищён |
| SQLite-only publish | `db/publish.py` | Hosted endpoint может упасть |
| Live PostgreSQL не проверен | Табличные блокировки/снимки и restore проверены офлайн | Настоящий PG требует отдельной тестовой среды |
| Смешанный `match_id` response | document IDs используют тот же response field | Клиент может привязать unrelated match к document operation |

Эти риски подтверждены статическим чтением кода. Они не означают, что эксплуатация уже произошла.

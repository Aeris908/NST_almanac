# 10. Эксплуатация и безопасность

## Среды

| Среда | Данные | Фронтенд | API |
|---|---|---|---|
| Локальная разработка | SQLite `data/nst.db` | `python -m http.server 8000` или открытие файлов | `python db/serve.py`, `127.0.0.1:8090` |
| Vercel production | Neon/Postgres через `NST_POSTGRES_URL` | Статические файлы из output root | `api/handler.py` |
| Preview editor | Временная SQLite | Та же страница | Мутация выполняется на копии |
| Тесты | Копия SQLite в `tmp_path`; local PG при явной конфигурации | Иногда статический анализ | Тестовые transport/integration paths |

Production state на дату документации не проверялся. На 2026-11-28 локальный wiki-срез не синхронизирован с PostgreSQL и не задеплоен на Vercel; нельзя считать, что local SQLite, Neon и опубликованный сайт совпадают.

## Секреты

| Значение | Где хранить | Нельзя |
|---|---|---|
| `NST_EDITOR_TOKEN` | Vercel env / локальное окружение / `.env` | Коммитить, вставлять в URL, передавать на произвольный `?api=` |
| `NST_POSTGRES_URL` | Vercel env / `.env` | Логировать, публиковать в HTML, коммитить |
| `DATABASE_URL` | Только там, где реально поддерживается | Считать, что Vercel API его прочитает |
| `VK_API_TOKEN` | Окружение коллекторов | Печатать в отчётах/логах |
| `NST_EDITOR_NAME` | Окружение | Использовать как доказательство индивидуальной аутентификации |

`.env` игнорируется Git. Перед публикацией diff проверить на секреты, connection strings и токены. `NST_DB_PATH` не должен указывать на секрет или чужой пользовательский файл.

**Обязательно:** без непустого `NST_EDITOR_TOKEN` авторизация всегда возвращает 401, а локальный `db/serve.py` завершается до открытия listener. Публичного fallback-токена больше нет; production и локальная разработка используют один fail-closed контракт.

Редактор активируется только по единственному `edit=1`. Query `api` не расширяет
доверие: допускаются свой origin, разрешённый loopback в локальном режиме и
точный корень, заданный владельцем в meta `nst-editor-api`. Проверка предшествует
чтению токена; HTTP-перенаправления для editor fetch запрещены.

## Локальный запуск

В одном терминале:

```bash
python -m http.server 8000
```

Во втором:

```bash
python db/serve.py
```

Открыть:

- публичный сайт: `http://127.0.0.1:8000/soccer.html`;
- публичная вики: `http://127.0.0.1:8000/wiki/index.html`;
- админка вики: `http://127.0.0.1:8000/wiki/admin/index.html`;
- редактор: `http://127.0.0.1:8000/soccer.html?edit=1`;
- очередь: `http://127.0.0.1:8000/queue.html`.

Default CORS origins разрешают 8000. API слушает 8090. При другом порте статики задать `NST_EDITOR_ORIGINS` явно.

Проверка API:

```bash
curl -H "Authorization: Bearer $NST_EDITOR_TOKEN" http://127.0.0.1:8090/api/state
```

Не печатать значение токена и не сохранять команду с ним в общий лог.

## Резервное копирование

### SQLite

Перед pull, полной сборкой, mass edit или откатом:

1. Убедиться, что нет активной записи/сервера либо сделать согласованную копию поддерживаемым SQLite backup API.
2. Скопировать `data/nst.db` в каталог вне публикации.
3. Записать дату, HEAD, направление предполагаемого sync и SHA-256.
4. Проверить копию:

```bash
python - <<'PY'
import sqlite3
con = sqlite3.connect('file:/path/to/backup.db?mode=ro', uri=True)
print(con.execute('pragma integrity_check').fetchone()[0])
print(con.execute('pragma foreign_key_check').fetchall())
con.close()
PY
```

5. Хранить backup отдельно от `deploy/`, `site-data/` и Git.

Простое копирование файла во время активной SQLite-записи может дать несогласованный backup. Предпочтителен backup API или остановленный writer.

Известная wiki-копия перед исправлением VK-упоминаний: `data/backups/nst-before-wiki-mentions-20261128T084751Z.db`, 27 762 688 байт. Её SHA-256 — `fc8f5ebeb9868f23be52a9e366b6e5efab3ef829003bd3c37bfcf16ff68421f0`. Перед восстановлением проверить хеш, `integrity_check`, FK и ожидаемые 749 статей/749 ревизий.

### PostgreSQL

Перед `push` сохранить server snapshot, а не только local SQLite. Перед `pull` сохранить local SQLite. Оба направления разрушительны для противоположного среза.

`sync.py status` теперь сравнивает содержимое всех 19 таблиц, а количества
показывает справочно. Отпечаток `nst-content-sha256-v1` нормализует адресно JSON
и даты, сохраняет смысловые различия TEXT и не зависит от порядка строк.
Совпадение количеств без совпадения отпечатков не означает равенство срезов.
Статус не выполняет merge, push или pull и не заменяет резервную копию.

## Диагностика

### Git и сборка

```bash
git status --short
git rev-parse HEAD
git log -5 --oneline
python db/validate.py
```

`validate.py` может открыть writable connection; для read-only расследования использовать копию или mode=ro.

### SQLite

Проверять:

- `integrity_check`;
- `foreign_key_check`;
- counts и содержательные отпечатки по 19 таблицам;
- `source_ref` duplicates;
- broken `duplicate_of`/`hidden_by`;
- revisions и две живые операции journal;
- свежесть `played_on` и source batches.

### Вики

Проверять:

- `wiki_articles` и `wiki_revisions`: на 2026-11-28 соответственно 749 и 867;
- все 867 ревизий имеют `published_at`; 749 ревизий 1 и 118 ревизий 2;
- 0 tombstone и 749 snapshots со `status='published'`;
- 748 VK + 1 HTML; 139 пустых `legacy_source` и 140 пустых `body_text`;
- сохранность `legacy_source`/`legacy_metadata` и provenance;
- наличие `.nst-wiki-manifest.json`, `catalog-index.json`, `search-index.json`, `sitemap.xml`;
- для новой публикации — совпадение выбранной latest-published ревизии с HTML и canonical.

### API

Проверять:

- HTTP code и JSON;
- Origin/CORS headers;
- token configuration без вывода секрета;
- `/api/state` revision;
- `/api/queue` только conflict;
- `/api/publish` отдельно на PostgreSQL;
- wiki GET списка/статьи/истории; мутации только с актуальным `expect`;
- stderr local server/Vercel function logs.

Локальный `log_message()` печатает метод, path и status, но не body/token. Query string в path может содержать чувствительные значения, если оператор их туда положит.

### Vercel

Проверить:

- какой commit реально deployed;
- build command и logs;
- environment variable names, не значения;
- Function region/runtime;
- `maxDuration`/timeouts;
- Neon connectivity;
- static output root;
- `.vercelignore` для загружаемых/обслуживаемых файлов проекта;
- `functions.excludeFiles` только для bundle Function;
- cache behavior content-hash chunks.

`functions.excludeFiles` не является privacy control для статических файлов; статикой управляет `.vercelignore`.

## Runbook: правки лороведа

1. Лоровед сохраняет preview/persist в целевой БД.
2. Журнал получает `op` и editor signature.
3. При необходимости ставится publish request.
4. Оператор фиксирует revision и corrections_live.
5. Делает backup нужного среза.
6. Синхронизирует в правильном направлении.
7. Валидирует.
8. Собирает `--from-store`.
9. Проверяет diff и preview.
10. Публикует и проверяет live revision.

Сохранение в редакторе не означает публикацию. Запрос публикации тоже не означает deploy.

## Runbook: публикация вики

1. Сделать backup SQLite и зафиксировать HEAD, direction sync и SHA-256.
2. Проверить `python db/validate.py`: 23 матчевых и 7 wiki-инвариантов.
3. Сохранить правку с актуальным `expect`; после save текущий snapshot становится `draft`, предыдущая опубликованная ревизия остаётся публичной.
4. Опубликовать текущую ревизию с `expect`; повторная публикация той же ревизии запрещена.
5. Для отмены контента использовать restore: он создаёт новую ревизию-черновик, а не перематывает историю.
6. Для удаления использовать delete; recover только очищает tombstone и не восстанавливает ревизию.
7. Собрать `python build_all.py --from-store` или `python build_wiki.py --db data/nst.db --output wiki`.
8. Проверить latest-published HTML, canonical, search index, sitemap и manifest diff; чужой HTML не должен меняться.
9. Опубликовать Vercel и проверить live страницу/API. До этого локальную вики не считать опубликованной.

## Runbook: импорт новых данных

1. Подтвердить URL/источник и правила использования.
2. Пересчитать результат из первичного источника.
3. Сохранить raw payload и fingerprint/`source_ref`.
4. Запустить parser/reconcile в review режиме.
5. Получить отчёт added/matched/changed/skipped/duplicate/ambiguous.
6. Не выводить identity из score alone.
7. Оставить неоднозначное в `incoming`.
8. На копии SQLite проверить importer tests и validator.
9. Только после принятия решения переносить в рабочий срез.
10. Выполнить backup/sync/build по общему runbook.

## Runbook: инцидент

### Потеряна синхронизация

- остановить push/pull;
- сохранить обе стороны;
- сравнить revision, counts, journal и source batches;
- не восстанавливать автоматически более новый/старый срез без решения;
- определить, какие hosted edits отсутствуют локально и наоборот;
- составить merge/replay plan либо восстановить backup с явным владельцем решения.

### Неверные данные после импорта

- не удалять строки вручную;
- найти `source_ref`, batch и corrections;
- проверить `manual`, `void`, duplicate chain;
- восстановить через журнал/undo или backup;
- исправить importer и добавить regression test;
- повторно выполнить review import.

### Сломан UI после release

- проверить deployed commit;
- сравнить generated payload и JS;
- проверить console `ReferenceError`;
- при необходимости откатить предыдущий deployment;
- данные откатывать отдельно только если release их менял.

### PostgreSQL API failure

- проверить, не вызван ли SQLite-specific publish/restore path;
- проверить env: handler читает только `NST_POSTGRES_URL`, не `DATABASE_URL`;
- сохранить stderr без секретов;
- не переключаться на production SQLite как незаметный fallback.

## Матрица безопасности

| Приоритет | Находка | Основание | Что делать |
|---|---|---|---|
| Критический | `?api=` получает Bearer token | `editor.js` | Ограничить API base доверенными значениями; не использовать пользовательский параметр без allowlist |
| Высокий | DOM XSS-поверхности | `innerHTML` в части JS | Экранировать недоверенные строки, использовать textContent/DOM APIs, добавить payload tests |
| Высокий | Общий токен без RBAC | `editor_name()` | Определиться, приемлема ли одна identity; иначе ввести accounts/audit |
| Средний | Неверная конфигурация origin allowlist | `serve.py` `_origin()` | Явно перечислять production и динамические Vercel preview; near-miss origins уже отклоняются |
| Средний | Публичный snapshot очереди | `queue.html` | Не считать кабинет конфиденциальным; минимизировать embedded payload или защитить страницу |
| Средний | Неполный revision/гонка | `api.mutate()` | Включить редактируемые поля, выполнять проверку и запись в одной транзакции |
| Средний | PostgreSQL portability | `publish.py`, `edit.restore_row()` | Портировать PRAGMA/sqlite_master, добавить PG tests |
| Средний | Эфемерный SQLite на Vercel | Deployment model | Использовать Neon для writes; не полагаться на локальный файл |
| Средний | Нет lockfile/Python pin | `requirements.txt`, Vercel | Зафиксировать зависимости/runtime |
| Низкий | Ошибки body без CORS | `_json_body()` | Передавать origin в reply для внятного browser error |
| Низкий | Ошибки локальных GET без JSON | `do_GET` | Добавить guard так же, как Vercel |

Критический/высокий уровни отражают уязвимость конфигурации и поверхности атаки, а не факт успешной эксплуатации.

## Что уже сделано хорошо

- `hmac.compare_digest` для token;
- токен и body не печатаются стандартным access log;
- 64 KiB body limit для матчевого API и 1 MiB для wiki;
- JSON type check;
- безопасный VK/HTML renderer и повторная sanitation при публичной генерации;
- неизменяемые `legacy_source`/`legacy_metadata`;
- wiki `expect` и блокировка проверки/записи одной транзакцией;
- manifest-aware staging, backup и rollback managed-дерева для вики; source/target symlink и Windows junction отклоняются, откат повторяет только уже изменённые пути и удаляет созданные каталоги;
- точный parsed Origin allowlist: configured origin, точный Host и явно allowlisted loopback ports; near-miss origins отклоняются;
- `Cache-Control: no-store` для API;
- preview на копии;
- журнал old/new и `op`;
- video URL validation без credentials;
- foreign keys и 23 матчевых + 7 wiki-инвариантов;
- SQLite/Postgres sync в транзакции;
- tests используют tmp copy;
- content-hash chunks уменьшают stale cache risk.

## Что нельзя публиковать

- `.env`;
- connection strings и токены;
- SQLite backups с персональными/архивными данными;
- stderr/logs с чувствительными query;
- scratch-файлы с диагностическими дампами;
- случайные generated diffs;
- содержимое приватных Google Sheets/VK exports без проверки прав.

Перед изменением security settings, accounts или CORS требуется явное решение владельца проекта: это меняет операционную модель, а не только код.

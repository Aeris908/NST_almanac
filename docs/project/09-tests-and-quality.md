# 09. Тесты и качество

> **Уточнение от 2026-12-09:** численность прогонов ниже — исторические результаты,
> не приёмка незакоммиченной реализации `PLAN.md`. Свежий протокол и блокеры —
> [раздел 15](15-plan-execution.md). Рабочая БД больше не является тестовой fixture.

## Актуальная изоляция проверок

Для DOM-проверок нужен Node и locked-зависимости вики-админки. Подготовка окружения
с разрешённым доступом к npm выполняется отдельно, до offline-прогона:

```text
npm --prefix wiki/admin ci --ignore-scripts --no-audit --no-fund
```

Эта установка добавлена в offline-job CI. При текущей локальной приёмке сеть и
установка пакетов не запускались: использована уже установленная зависимость.

```text
python -B tests/run_offline.py <профильные тесты> -o addopts= -q
python -B tests/run_offline.py --clean-tree -ra --junitxml=scratch/offline-clean-tree.xml
```

`tests/conftest.py` включает sandbox **до collection**, строит воспроизводимую
fixture из закоммиченных носителей и перенаправляет `store.DB_PATH` и ранее
загруженные module-level пути в тестовый каталог. Каждый тест правит отдельную
копию. Отсутствие нужного состояния теперь ошибка, а не незаметный skip.

Sandbox запрещает чтение рабочей `data/nst.db` и `.env`, внешний DNS/соединения,
очищает унаследованные секреты и передаёт ограничения дочернему Python через
временный `sitecustomize`. Loopback остаётся доступным для настоящих локальных
HTTP-проверок. Явная альтернатива `NST_TEST_DB` должна быть тестовым срезом,
а не рабочей базой. Не запускать live/Postgres без отдельного разрешения.

**Граница гарантии:** audit-hook не является OS sandbox. Независимое ревью
09.12 обнаружило обходы ATTACH/hardlink, непокрытые socket-вызовы и неполную
очистку окружения. Независимый повтор подтвердил исправления R1–R5 в Windows:
56 passed, авторские границы33passed/1Windows-skip и совместимость30passed.
Linux-native sendmsg остаётся BLOCKED отсутствием Linux-среды; dispatch-проверка
не заменяет реальный syscall. Нельзя считать Python guard защитой от враждебного кода,
Python `-S`, native-процессов или намеренной подмены bootstrap.

Регрессия неизвестного счёта включена в pytest через
`tests/test_ui_unknown_score.py`: оба существующих Node-теста исполняют настоящий
`openPlayerModal` на syntheticDATA, без DOM браузера или рабочей БД. Независимая
приёмка UI:31assertions/8targetedpytestpassed; реальный браузер и mobile layout
проверяются отдельно, а не выводятся из VM-успеха.

`--clean-tree` проверяет копию исходников без SQLite и `deploy/`, не перемещая
исходную базу. Отчёт остаётся в исходном `scratch/`; не путать fixture-срез
с рабочими ручными правками. Браузерные команды и границы стенда:
[`tests/browser/README.md`](../../tests/browser/README.md).

Текущий runner материализует в чистую копию runtime-цепочку `jsdom` из
`wiki/admin/package-lock.json` (сейчас 28 пакетов), сверяя manifest и установленные
версии; исходники продолжают исполняться из копии. Не копируются произвольные
extraneous-пакеты, ссылки и код другого checkout. Унаследованные `NODE_PATH` и
`NODE_OPTIONS` очищаются; Node получает проверенный preload ограничения модулей.
Отсутствующая или несовпадающая зависимость — явная ошибка, не skip. Это проверка
metadata доверенной локальной установки, не переисчисление npm-tarball integrity.
Промежуточные junction и ancestor-resolution закрыты; пять последующих регрессий
Node API получили независимый APPROVE на Node26/Windows (10passed/8deselected).
Guard ограничивает загрузку модулей, native filesystem/network API не изолирует.
Полные актуальные результаты и пределы приёмки — в разделе15; Node22, Linux-native
sendmsg и настоящий Actions run отдельно не подтверждены. Учитывать `jsdom` engines.

Регрессии `tests/test_hosted_startup.py` проверяют импорт настоящего hosted handler
без чтения локальной SQLite, доступность сезонов и смену legacy-кэша db_a→db_b→db_a.
PG-preview тест в `tests/test_sync.py` проходит через настоящий `PgConnection` над
локальным double: один connect/snapshot, отсутствие `sync.pull`, закрытие и очистка.
Это не проверка живой PostgreSQL. Точечный clean-tree набор от11.12:5passed.

## Стек

- **Pytest** для Python-тестов;
- `tests/conftest.py` копирует построенную fixture в `tmp_path`, не читая рабочую БД; wiki-таблицы в тестовой копии очищаются перед wiki-тестами;
- тестовый fingerprint включает `wiki_articles` и `wiki_revisions`; это не глобальный editor `revision()`/`publication_revision()`;
- strict markers;
- marker `live` для внешней БД;
- UI/API-регрессии в основном проверяются статически или через отдельные сценарии, а не полноценным browser E2E framework.

`pytest.ini`:

```ini
[pytest]
testpaths = tests
addopts = --strict-markers -q
markers =
    live: проверка внешней базы (только с NST_RUN_LIVE_TESTS=1)
```

`scratch/` намеренно исключён: одноразовые файлы `test_*.py` там не являются официальными тестами.

## Инвентарь и статус полного прогона

Свежий полный non-live suite текущего рабочего дерева выполнен после всех review-исправлений и fallback для старых Python runtime: **533 passed, 11 skipped**. Live Neon не включался.

Исторические значения 214, 299, 323, 333, 334, 366, 397, 401, 402 и 477 относятся к другим датам/наборам и не используются как текущий результат.

## Фактически выполненные проверки

### Текущие targeted-проверки

```text
python db/validate.py
OK: инварианты матчей (23) и вики (7) выполнены

python -m pytest tests/test_wiki_public.py tests/test_pg.py -q
55 passed, 7 skipped

python -m pytest tests/test_wiki_admin.py -q
4 passed

python -m pytest tests/test_pg.py tests/test_wiki_render.py -q
40 passed, 1 skipped

python -m pytest tests/test_transport.py -q
43 passed

cd wiki/admin && npm test
26 tests, 26 pass, 0 fail

cd wiki/admin && npm run build
success; Vite v8.4.0; 63 modules; есть предупреждение о build.outDir

python build_all.py --from-store
success; wiki: 749 статей, 140 пустых; deploy/wiki собран
```

Регрессионные тесты рендера проверяют VK-упоминания `[[id...|Имя]]`/`[[club...|Имя]]`, удаление активного HTML и сохранение текста после void-элементов drop-list. Тесты публикации проверяют production search bootstrap, manifest-aware public assets, отказ symlink/junction в source/target, rollback после постоянных отказов replace/unlink/copy2 и очистку каталога, созданного перед неудачной заменой.

### Текущий полный non-live набор

```text
533 passed, 11 skipped in 179.22s (0:02:59)
```

Прогон выполнен после всех текущих исправлений. Live-тесты не включались. Одиннадцать skips: 1 live-перевод PostgreSQL, 4 live-записи PostgreSQL и 6 реальных Windows-symlink тестов, требующих отдельной привилегии. Он не заменяет ручную browser-проверку.

### Ранее выполненный Elo-focused набор

```text
230 passed in 39.02s
```

Условия:

- `NST_RUN_LIVE_TESTS=0`;
- `PYTHONDONTWRITEBYTECODE=1`;
- `python -B`;
- `-p no:cacheprovider`;
- `-m "not live"`.

Это подтверждает выбранный Elo/analytics набор, но не весь проект.

### Валидатор

В текущей проверке буквальный `python db/validate.py` завершился успешно:

```text
OK: инварианты матчей (23) и вики (7) выполнены
```

Ранее строгий read-only аудит выполнял `validate.run()` и `verify_db.main()` через SQLite `mode=ro`, `PRAGMA query_only=ON` и блокировку записи файлов, сети и subprocess. `validate.run()` подтвердил 4 246 строк, 452 дубля, 68 скрытых, 2 560 матчей витрины, pool 402, 15 документов и 1 131 игру с документом.

`verify_db` подтвердил Python pool 402 = DB pool 402, байтовое совпадение мастер-таблицы (154 KB), special/team carrier parity и исторический порядок кубка на 82 строки. VK-строка была пустой/заблокированной, а не реальным подтверждением API. В `verify_db.py` также обнаружено, что один и тот же показатель 476 печатается для special и team, хотя фактические live rows — 385 special и 633 team, а recovered team carrier — 542. Это дефект диагностического вывода, не доказательство parity.

### Browser-структурные проверки

Локальный `http://127.0.0.1:4173`:

- поиск «Сокол» — 2 результата;
- reset — 749 статей и 50 карточек;
- «Показать ещё» — 100 карточек;
- `%` — 33 результата, `_` — 404, `%_` — 0; `%` и `_` трактуются буквально;
- статья `S. NHL 94` открылась, canonical — `https://nekketsu.site/wiki/p53279627.html`, content hash присутствует;
- console errors/warnings на публичной странице не обнаружены;
- admin login screen загрузился без console errors.

Pointer click, visual/mobile screenshot и authenticated admin golden path **не выполнены**: in-app browser viewport был `0x0`/hidden, а ввод токена автоматизацией запрещён. Визуальный успех не утверждается.

## Области тестов

| Группа | Примеры модулей | Что проверяет |
|---|---|---|
| Данные/импорт | `test_importers.py`, `test_team_archive.py`, `test_recovered_teams.py`, `test_season1_archive.py` | Носители, порядок, manual protection, recovery |
| Source rules | `test_reconcile_rules.py`, `test_club_sources.py`, `test_club_import.py`, `test_comment_origin.py` | Identity, provenance, conflict rules |
| Sportcup | `test_sportcup_participants.py`, `test_sportcup_tiebreaks.py`, `test_shootout_decisions.py` | Participants, tiebreak, penalties, void decisions |
| Elo | `test_elo_v2.py`, `test_elo_audit.py`, `test_package_a_histories.py` | Формулы, replay, калибровка, historical results |
| Профили/страницы | `test_player_profiles.py`, `test_players_dataset.py`, `test_players_page.py`, `test_queue_page.py` | Агрегаты и generated HTML |
| UI regressions | `test_ui_regressions.py`, `test_ux_workflow.py`, `test_ux_phase2.py` | Наличие/структуру важных UI-контрактов |
| Editor/API | `test_edit_api.py`, `test_transport.py`, `test_refusals.py`, `test_video_attachment.py` | Мутации, preview, validation, URL, HTTP |
| Wiki | `test_wiki_schema.py`, `test_wiki_render.py`, `test_wiki_crud.py`, `test_wiki_import.py`, `test_wiki_public.py`, `test_wiki_admin.py` | Схема, safe render, ревизии, корзина, импорт, генерация и admin UI |
| Review queue | `test_review_decisions.py`, `test_youth_group.py`, `test_team_archive.py` | Draft/version/atomic decisions/undo |
| Sync/Postgres | `test_sync.py`, `test_pg.py`, `test_pg_review_writes.py` | Полная замена среза, adapter, writes |
| Hosted build/publish | `test_hosted_build.py`, `test_publish.py`, `test_operations.py` | Build env, publication queue, operations |
| Скрипты/JSON | `test_script_json.py`, `test_vk_connection_log.py` | Синтаксис и диагностические контракты |

## Рекомендуемые команды

### Безопасный полный прогон

Пустого `VK_API_TOKEN=` недостаточно: `portal.env_file.secret()` при пустом окружении всё равно читает `.env`. Фиктивный непустой токен тоже опасен, потому что `build_final_analytics.py` воспринимает его как разрешение на VK-проверку при импорте.

В аудите использовалась следующая изоляция; loopback оставлен для локальных HTTP-тестов:

```bash
VK_API_TOKEN= NST_RUN_LIVE_TESTS=0 PYTHONDONTWRITEBYTECODE=1 python -B - <<'PY'
import os
import socket
from pathlib import Path
import portal.env_file as env

env.ENV_PATH = Path('__nst_test_env_disabled__')
env.load = lambda path=None: {}
env.secret = lambda name, path=None: os.environ.get(name, '')

original_connect = socket.socket.connect
original_create_connection = socket.create_connection

def local_only(address):
    host = address[0] if isinstance(address, tuple) and address else str(address)
    return host in ('127.0.0.1', 'localhost', '::1', '0.0.0.0')

def guarded_connect(self, address):
    if not local_only(address):
        raise OSError('Внешняя сеть отключена во время проверки')
    return original_connect(self, address)

def guarded_create_connection(address, *args, **kwargs):
    if not local_only(address):
        raise OSError('Внешняя сеть отключена во время проверки')
    return original_create_connection(address, *args, **kwargs)

socket.socket.connect = guarded_connect
socket.create_connection = guarded_create_connection

import pytest
raise SystemExit(pytest.main(['-p', 'no:cacheprovider', '-m', 'not live']))
PY
```

Для узкого набора заменить список аргументов `pytest.main()` на, например, `['-p', 'no:cacheprovider', 'tests/test_elo_v2.py', 'tests/test_edit_api.py', '-m', 'not live']`, сохранив изоляцию окружения.

Валидация:

```bash
python db/validate.py
```

Эта команда может открыть SQLite writable. Для строгого read-only аудита следует копировать базу во временный файл либо использовать mode=ro bootstrap, а не полагаться на то, что валидатор только читает.

Live Neon tests:

```bash
NST_RUN_LIVE_TESTS=1 python -m pytest -m live
```

Запускать только с явным разрешением и проверенной тестовой БД. `NST_PG_TEST_URL` предназначен для локального PostgreSQL; тесты запрещают remote hosts.

## Почему collection не всегда безопасен

`tests/test_store.py` импортирует `db.build_db`, который импортирует `build_final_analytics.py`. Этот модуль выполняет диагностику на import-time. При непустом `VK_API_TOKEN` возможен HTTP-запрос ещё до выполнения теста.

Поэтому collection/full pytest нужно запускать с изоляцией `.env` и, при строгом аудите, с сетевым запретом. В предыдущей попытке collection dummy nonempty token привёл к нежелательной VK-попытке; команду не повторяли до изменения подхода. Полный прогон 497/5 до последних review-исправлений использовал wrapper выше; свежий прогон запущен тем же способом.

## Валидаторы и проверки качества

- `db/validate.py` — 23 SQL-инварианта матчей + 4 SQL и 3 программные проверки вики, а также catalog/pool/docs/Elo year/alias checks.
- `db/verify_db.py` — parity носителей, master table, historic order; содержит неточный live-count diagnostic.
- `tests/test_script_json.py` — синтаксические/JSON-контракты.
- Build pipeline останавливается на ненулевом exit любого шага.
- `git diff --check` — пробелы/конфликтные маркеры в изменениях, не бизнес-валидация.
- Markdown link check — локальная проверка этой документации, не покрытие приложения.

## Пробелы

- Отказы symlink/junction в staged-публикации покрыты mock-тестами; реальное создание ссылок на Windows без привилегии не проверялось, поведение PG-коллаций для `lower()`/`[[:space:]]` — тоже.
- Live Neon, боевой PostgreSQL и production Vercel не проверялись; локальный wiki-срез не синхронизирован и не задеплоен.
- Browser-проверка ограничена структурными сценариями: pointer click, visual/mobile screenshot и authenticated admin golden path не выполнены.
- Нет доказательства browser E2E для всех страниц и editor golden paths.
- Нет автоматического accessibility scan в выполненном наборе.
- Нет CI workflow, который бы гарантированно запускал весь набор на каждый commit.
- Нет out-of-sample Elo quality gate.
- Нет проверки текущего production Vercel/Neon.
- Нет visual regression baseline.
- Нет миграционных тестов на все версии schema; отдельно отсутствует upgrade path для старой `wiki_articles` без tombstone-колонок.

## Критерий готовности изменения

Минимум:

1. Узкий профильный тест.
2. Валидатор для изменений данных.
3. Ручная проверка UI для frontend.
4. `git diff --check`.
5. Для shared interfaces/config — более широкий набор и проверка hosted/sync сценария.

Неудачный тест или заблокированная обязательная проверка не считается успехом. В отчёте нужно различать fail, skip и «не запущено».

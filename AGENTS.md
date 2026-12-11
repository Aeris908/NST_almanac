# AGENTS.md — рабочая инструкция агента (NST Almanac)

Корень проекта: `C:\Users\Aeros\Desktop\Мастер-таблица` (далее `ROOT`).
Файлы в UTF-8. В PowerShell: `Get-Content -Encoding UTF8`, иначе кракозябры.

## 1. Что за проект

`NST Almanac` — статический ретро-портал + редактируемый архив сообщества **NST (Nekketsu Sports Tournaments)** по играм Kunio-kun (Goal 3/футбол — основная наполненная дисциплина; хоккей, баскетбол, файтинг — карточники). Стиль 8-bit Famicom/Dendy + CRT. Две роли: публичный архив и рабочее место лороведа.

Три контура:
1. **Build/offline** — источники (VK, Sportcup, Google-таблицы, Challonge, ACME) → закоммиченные носители `*.json`/CSV → `data/nst.db` → аналитика Elo v2 → HTML/JSON → `deploy/`.
2. **Публичный read** — HTML со встроенным payload + ленивые чанки из `site-data/` (content-hash). API не нужен.
3. **Editor/write** — `db/serve.py` (локально) / `api/handler.py` (VPS: systemd `nst-almanac-api`, 127.0.0.1:8090) → `db/api.py` → `db/edit.py` → SQLite (`data/nst.db`) или Postgres/Neon. **Правка в БД не меняет сайт** — нужна отдельная сборка.

Главная идея: одна база матчей, источник — атрибут строки (`source`, `source_ref`), а не отдельное хранилище. Страницы — детерминированные производные базы.

## 2. Директивы владельца (постоянные, не переспрашивать)

- Всё на русском: код, коммиты, UI, комментарии/докзаги.
- Русские docstring, маленькие читаемые модули. Мёртвый код переносить в `archive/`, **ничего не удалять**.
- «Перепроверяй»: показывай вывод команд/тестов, а не «я уверен». Нашёл баг — чини.
- **Источник важнее базы, комментарий важнее вики-таблицы**. «Ничего не угадывать»: спор уходит в `incoming`/`note`, а не в догадку.
- «Не было бы дублей, но и потеряшек не должно»; `void` — обратимая правка, при ней ТП обоим.
- Сезон 1 — основа Google-таблица; блицы — только итоги; минибаттлы/dodgeball — игнор.
- **Один шаг — одна задача**: полный цикл проверки → коммит `#NN: что и почему`.
- **Push/force-push/теги — только по явной команде владельца**. Историю не переписывать. Вне рабочей папки ничего не трогать (осторожно: чужая `Мastер-таблица` с латинской «М»).
- `ruff format` **не запускать**; `ruff check` — можно, сравнивать счётчик до/после.
- Токены только из `.env`/env, никогда не печатать и не коммитить. Не повторять `vercel ls`, `npx vercel`, `taskkill //F //IM python.exe`, чтение `HKCU\Environment`. Локальные серверы останавливать по PID.

### 2.1. Контекст и переход между диалогами (директива от 2026-12-09)

- Полностью изучать все доступные сообщения и отчёты субагентов, включая замечания
  проверяющих и ответы на них. Недоступные сообщения явно отмечать; авторский отчёт
  не подменяет независимую приёмку, старый успешный прогон — проверку нового дерева.
- Держать рабочий контекст максимально содержательным: сохранять существенные
  выводы, доказательства, ограничения и незавершённые вопросы. Не сжимать его
  преждевременно ради экономии токенов и не заполнять нерелевантным материалом.
- Отслеживать обращения **к модели**, а не число инструментов или сообщений
  пользователя. Если точный счётчик API, прежняя история или скрытые повторы
  недоступны, указывать неопределённость и готовить переход заранее, а не
  выдавать наблюдаемое число шагов за точный общий счётчик.
- **На пороге 80 обращений** не начинать новые подзадачи: сохранить файл
  `HANDOVER-YYYY-MM-DD[-тема].md` и завершить текущий рабочий цикл. Со слов
  владельца, предел API — 100 обращений за диалог; оставшийся запас нужен для
  сохранения и перехода.
- Хендофф должен содержать цель и директивы, HEAD/статус рабочего дерева,
  результаты и источники отчётов каждого субагента, блокеры, собственные и
  исходные изменения, команды и фактические результаты проверок, пути копий
  данных, известные PID/сессии, следующий шаг и состояние счётчика.
  Секреты в него не включать. Перед переходом обновлять файл до текущего состояния.
- Предварительная точка перехода: [`HANDOVER-2026-12-09.md`](HANDOVER-2026-12-09.md).
- Владелец разрешил субагентов для любых задач текущего плана: одновременно
  **не больше 10 работ вместе с оркестратором**. Каждый субагент соблюдает тот же
  порог 80 обращений и передаёт собственный хендофф; вложенные делегации допускаются
  только после согласования слота с оркестратором. Разводить владение файлами,
  проверяющий не исправляет проверяемую реализацию вместо разработчика.

## 3. Карта каталогов

| Путь | Что это | Правило |
|---|---|---|
| `build_all.py` | Главный оркестратор: 15 шагов + копирование в `deploy/` | `--from-store` пропускает только 4 шага пересоздания базы; при `VERCEL=1` делает `sync.py pull` |
| `build_wiki.py` | Статика вики из последней **опубликованной** ревизии | staging/backup/rollback, manifest-aware |
| `build.bat` | Windows-обёртка, **не пробрасывает аргументы** | `--from-store` только через `python build_all.py` |
| `db/` | Схема, импорт, правка, API, синк, вики, валидация | см. ниже |
| `portal/` | Генераторы страниц, справочники, Elo, ленивые данные | `build_soccer.py:compose_payload()` — ядро payload'а |
| `collectors/` | Парсеры/подготовка носителей (VK, Sportcup, ACME, Sheets) | **Сборка их не вызывает**; запуск из корня, запросы в сеть только по явной необходимости |
| `data/` | `nst.db` (источник правды локально), замороженные JSON, бэкапы, сырые дампы | `nst.db` в `.gitignore` — **не пересоздавать без копии** |
| `templates/` | Шаблоны `@@TOKEN@@` для HTML | JSON в `<script>` — только через `portal/templates.py:json_for_script()` |
| `index.html`, `soccer.html`, `players.html`, `quotes.html`, `queue.html`, `acme-basketball.html` | Генерируемые корневые страницы | редактировать шаблоны/генераторы, не артефакты |
| `*.js`, `*.css` в корне | Исходные ассеты (копируются в `deploy/`) | `soccer.js`, `editor.js`, `players.js`, `queue.js`, `site-data.js`, `audio-player.js`, `report-helper.js`, `acme-basketball.js` |
| `site-data/` | ~160 content-addressed JSON-чанков (имя = SHA-256) | генерируемые, руками не трогать |
| `deploy/` | Готовый бандл (статический сайт) | генерируемый; VPS отдаёт именно его |
| `wiki/` | Публичная статика + `wiki/admin/` (TipTap/Vite) | админка: `npm ci && npm test && npm run build` |
| `audio/` | Плейлисты + ID3-скан (`scan_audio.py`) | генерируется |
| `archive/` | Исторические генераторы, `elo_v1.py`, `wiki-pages-2026-11-28/` | **не мусор**: архив вики нужен `test_wiki_import.py`, `elo_v1.py` — эталон старой модели; `generate_full_esports_suite.py` запускать нельзя |
| `scratch/` | Одноразовые скрипты/замеры/дампы, ignored | не тесты; удалять только будучи уверенным |
| `.browser-check/`, `output/playwright/`, `.playwright-cli/` | Временные отчёты/скриншоты | можно чистить, не источник данных |
| `docs/project/` | **Актуальный индекс документации** (`README.md` там) | читать первым; `docs/project/13-vps-build-and-release.md` — актуальная выкладка |
| `README.md`, `HANDOVER-2026-11-*.md`, `docs/project-audit-*.md`, `docs/release-*.md` | Исторические срезы | цифры/команды там не считать текущими — перепроверять |
| `.agents/skills/` | `data-integrity`, `import-reconciliation` | использовать при правках БД/импортах |

### Ключевые модули `db/`

- `schema.sql` — каноническая DDL: **19 таблиц**, 2 view (`v_singles_pool`, `v_rating_pool`), идемпотентные шаги достройки, без migration framework.
- `store.py` — единственная точка выбора SQLite/Postgres, `fold()` для кириллицы; `pg.py` — переводчик SQL SQLite→PG.
- `build_db.py` (схема + рейтинг-пул), `import_stores.py` (каталог/спец/команды/кубок), `import_live.py` (VK live + восстановленные команды), `import_acme_basketball.py` (742 матча + standings; до валидации в пайплайне).
- `pool.py`, `catalog.py`, `docs.py` — читатели; `rating_history.py` — каноническая история Elo v2; `fields.py` — правильное отображение `phase` ↔ OT/PK.
- `edit.py` — единственный путь записи (23 операции, `corrections`, `manual=1`, `op`-метка, undo); `api.py` — preview/ревизии/дельты/поиск/очередь + wiki-ручки.
- `review_queue.py`, `review_state.py`, `review.py`, `elo_review_queue.py`, `lore_review_queue.py`, `flag_twins_for_review.py`, `close_*.py` — задачи лороведа и доказанные склейки. Автоматического слияния по счёту нет.
- `wiki.py`, `wiki_import.py`, `wiki_render.py` — CRUD/ревизии/безопасный рендер; `publish.py` — очередь выкатки (`request/list/apply/close`); `sync.py` — `init/push/pull/status`; `validate.py` (23+7 инвариантов), `verify_db.py`, `serve.py`.

### Модель данных (основное)

`disciplines → tournaments → stages/series/matches`; `tournament_docs → matches`; `matches → match_sides → side_players → players`; `match_links`; self-FK `duplicate_of`/`hidden_by`; `corrections`, `incoming`, `publish_requests`; `wiki_articles → wiki_revisions`; `standings → standing_rows → standing_row_players`.

Матч — это стороны и участники, а не `p1/p2`. `row_set ∈ pool|catalog|special|team`; `status ∈ played|technical|void|scheduled`; `phase ∈ regular|overtime|penalties|overtime_penalties`; `outcome ∈ win|loss|draw|none`; `order_in_source` критичен для Elo. Строка вставляется один раз по `(source, source_ref)`; `manual=1` защищает правки. Дубль — тот же `source_ref` либо тот же документ в том же туре при той же паре и счёте; совпадение счёта само по себе доказательством не является.

## 4. Потоки и команды

```bash
# Сборка
python build_all.py                       # полная, из носителей (регенерирует БД!)
python build_all.py --from-store          # публикация текущего среза/правок; НЕ read-only
python build_wiki.py --db data/nst.db --output wiki

# Проверки
python -m pytest                          # тесты работают на копии data/nst.db
python -m pytest -m "not live"            # без сети/Postgres
python db/validate.py                     # 23 match + 7 wiki инвариантов
python db/verify_db.py                    # сверка базы с пулом сайта
node tests/ui_regressions.cjs             # клиентская логика
cd wiki/admin && npm ci && npm test && npm run build

# Синхронизация и публикация
python db/sync.py status|push|pull|init
python db/publish.py request|list|apply|close

# Правки
python db/edit.py <op> ...                        # низкоуровнево, сразу в БД
python db/api.py set-score 2928 5 1 --editor aeros           # preview на копии
python db/api.py set-score 2928 5 1 --editor aeros --apply
python db/api.py undo op:<метка>                  # правильно; undo <id> — одно поле (ловушка)

# Редактор локально
python db/serve.py --port 8090            # + NST_EDITOR_TOKEN / NST_EDITOR_NAME
python -m http.server 8000                # http://127.0.0.1:8000/soccer.html?edit=1

# Коллекторы/сверка (только по задаче)
python collectors/sync_sportcup.py [--check]
python collectors/vk_recheck.py topics|comments ...
python collectors/vk_reconcile.py
python db/import_live.py --extract
```

Живые тесты: `$env:NST_RUN_LIVE_TESTS='1'; python -m pytest -m live` (потом `Remove-Item Env:NST_RUN_LIVE_TESTS`).
Изоляция для аудита: `test_store.py` импортирует `build_final_analytics`, который при импорте стучится в VK; подменять `portal.env_file.secret` и блокировать сокеты (рецепт в `docs/project/09-tests-and-quality.md`).

**Релиз на VPS** — строго по `docs/project/13-vps-build-and-release.md`: бэкап → `sync.py pull` → `validate` → `import_acme_basketball.py` → `validate` → `env -u VERCEL NST_EDITOR_API=. python build_all.py --from-store` → проверить `/api/state` (401 без токена, 200 с ним) → только потом переключать systemd/Caddy. Откат — прежний `WorkingDirectory`/Caddy + бэкап.

## 5. Ловушки (проверено на практике)

1. `sync.py` — **полная замена**, не merge; `status` сравнивает только количества. `push` не «на всякий случай». Перед push/pull — бэкап нужного среза.
2. `--from-store` сохраняет срез, но перезаписывает аудио, очереди, master-table JSON, все HTML, `site-data/`, `wiki/`. Полная сборка меняет ID строк.
3. `manual=1` защищает отдельную строку, не весь срез. `duplicate_of` не скрывает, скрывает `hidden_by`.
4. `undo <id>` откатывает одно поле (ник вернётся, slug — нет): использовать `undo op:<метка>`.
5. `expect` в матчевом API не покрывает все поля; wiki `expect` — номер ревизии (int) под транзакцией. `persist="false"` (строка) → True.
6. `?edit=0` тоже включает редактор; `?api=` уносит Bearer-токен на произвольный origin — не использовать. `queue.html` не конфиденциальна.
7. Позиционный diff врёт — смысловой только `db/api.diff`. Пул проверять по `side_players → players.nick`, а не по `label`.
8. `build_final_analytics`/`db.build_db` делают VK-запрос на импорте. `v_singles_pool` теряет OT/PK для `overtime_penalties` (`db/fields.py` делает правильно).
9. Три разных определения H2H и clean sheet (master table, `soccer.js`, профиль); `soccer.js` содержит устаревшие хардкоды трофеев/голов.
10. Часть рендера через `innerHTML` без экранирования; нет `popstate`; общий токен редактора без персональной атрибуции.
11. Внешние срезы заморожены: `data/sportcup_games.json`, `data/challonge_penalty4.json`, ACME-носитель в Git **не** синхронизируется с Postgres — после `pull` импорт ACME повторяют отдельно.
12. `api/handler.py` читает `NST_POSTGRES_URL`/`NST_DB_PATH`, **не** `DATABASE_URL`; SQLite на VPS эфемерен, hosted-запись только в Postgres.
13. `publish-request` ≠ deploy; запись в редакторе ≠ обновление сайта.

## 6. Чек-лист перед коммитом

1. `git status --short`, `git diff --check` — только ожидаемые файлы, без мусора.
2. `python -m pytest` (или `-m "not live"`), точечно — тесты затронутой подсистемы.
3. `python db/validate.py`, при изменении данных/срезов — `python db/verify_db.py`.
4. При правках БД/импортах — проверить идемпотентность и что соседние срезы (футбол, Elo-пул) не изменились.
5. При изменении страниц/стилей — пересобрать `python build_all.py --from-store` и сверить `deploy/`; для вики-админки — `npm test && npm run build`.
6. Коммит `#NN: описание` на русском. **Не пушить без явной просьбы.**

## 7. Текущее состояние (проверено 2026-12-01)

- Ветка `main`, HEAD `c84dd9e` «ACME-баскетбол — турнирная структура и карточки игроков» (2026-11-29), с origin совпадает.
- Реальные цифры БД: 19 таблиц, `matches=4988` (4246 футбол + 742 ACME), `wiki_articles=749`, `wiki_revisions=867`, `incoming=262`, `standings=6`. Документы от 28.11 и раньше называют 16 таблиц/4246 матчей — это старые срезы.
- ACME-импорт технически завершён и идемпотентен (семантические снапшоты «after second/third» совпадают, футбол не изменился, 23+7 инвариантов OK), но **по спецификации `docs/superpowers/specs/2026-11-29-acme-basketball-import-design.md` не закрыт**: 5 источников `unavailable` (3 VK-темы, ACME 4P, Oball), 52 неизвестных игрока, 53 строки на ревью, 1 конфликт.
- Незакоммичены (не удалять!): 8 ACME-снапшотов в `data/` (в т.ч. `nst.acme-before-20261129-162258.db` — срез «до импорта»), каталог `.browser-check/`. Отслеживаемых изменений нет.
- Актуальный прогон в `.browser-check/pytest-final.xml` (29.11): 575 tests, 0 failures, 11 skipped (5 live-PG + 6 Windows-symlink).

## 8. Порядок чтения документации

1. `docs/project/README.md` — индекс, «источник истины», маршруты по ролям.
2. `docs/project/02-architecture-and-data-flow.md`, `03-repository-map.md` — архитектура и карта.
3. `docs/project/05-data-model-and-sources.md`, `06-elo-and-analytics.md` — данные и рейтинги.
4. `docs/project/07-editor-queue-and-api.md`, `08-build-and-deployment.md`, **`13-vps-build-and-release.md`** — API, сборка, выкладка.
5. `docs/project/09-tests-and-quality.md`, `10-operations-and-security.md`, `11-decisions-and-glossary.md` (18 незыблемых инвариантов), `12-wiki.md`.
6. `docs/design-system.md`, `docs/site-design-document.md` — UI/токены. JSON в `<script>` только через `json_for_script()`.

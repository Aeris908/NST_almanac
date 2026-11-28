# 05. Модель данных и источники

## Принцип хранения

Единая база матчей и вики — SQLite `data/nst.db`. Источник (`vk_wall`, `vk_wiki`, `sportcup_api`, `special_data`, `team_data`, `manual`) является атрибутом строки, а не отдельной параллельной базой. PostgreSQL повторяет ту же модель для hosted-редактора.

Каноническая DDL — `db/schema.sql`. Миграции представляют собой идемпотентные шаги в конце этого файла и в `db/build_db.py`; отдельного versioned migration framework нет. Локальная схема применена и содержит 16 таблиц. Известный пробел: нет upgrade path для старой `wiki_articles`, в которой ещё нет парных колонок `deleted_at`/`deleted_by`.

## Связи

```mermaid
erDiagram
    disciplines ||--o{ tournaments : has
    tournaments ||--o{ stages : has
    tournaments ||--o{ series : has
    tournaments ||--o{ matches : contains
    stages ||--o{ matches : locates
    series ||--o{ matches : groups
    tournament_docs ||--o{ matches : frames
    matches ||--o{ match_sides : has
    match_sides ||--o{ side_players : roster
    players ||--o{ player_aliases : aliases
    players ||--o{ side_players : plays
    matches ||--o{ match_links : evidence
    matches ||--o{ incoming : matched_by
    matches o|--o{ matches : duplicate_of
    matches o|--o{ matches : hidden_by
    wiki_articles ||--o{ wiki_revisions : has
```

## 16 таблиц

### Справочники

| Таблица | Ключевые поля | Назначение |
|---|---|---|
| `disciplines` | `slug UNIQUE`, `name` | Виды спорта; сейчас 4 строки |
| `players` | `slug UNIQUE`, `nick`, `kind=player/clan` | Игроки и кланы; `nick` уникален только по валидатору |
| `player_aliases` | `alias UNIQUE`, `player_id`, `source` | Исторические написания ника |
| `tournaments` | `discipline_id`, `season`, `kind`, `name`, `year` | Турнирный контейнер; unique `(season, kind, name)` |
| `stages` | `tournament_id`, `name`, `order_index` | Стадия/раунд; unique `(tournament_id, name)` |
| `series` | `tournament_id`, `name`, `order_index` | Серия баттлов/мини-игр; в текущей базе 0 строк |
| `tournament_docs` | `kind=special/team`, `doc_key UNIQUE`, `payload`, `match_field`, `match_keys`, `manual`, `order_index` | Текстовая рамка турнира; игры добавляет reader из `matches` |

`tournaments.kind` на уровне schema не ограничен CHECK. Комментарий перечисляет `league | cup | minor | special | team`, но БД сама не запрещает другие значения.

### Матчи и результаты

| Таблица | Ключевые поля | Назначение |
|---|---|---|
| `matches` | `tournament_id`, `stage_id`, `row_set`, `doc_id`, `league`, `tour`, `phase`, `played_on`, `status`, `manual`, `source_ref`, `duplicate_of`, `hidden_by` | Нормализованная встреча |
| `match_sides` | `match_id`, `side_index`, `outcome`, `score`, `label`, `roster` | Сторона и результат; unique `(match_id, side_index)` |
| `side_players` | `side_id`, `player_id`, `seat_index` | Состав стороны; unique `(side_id, player_id)` |
| `match_links` | `match_id`, `kind`, `url` | Подтверждение: VK post, video, wiki, API |

Сторона — важная единица модели: в 1×1 на стороне один игрок, в 2×2 — два, в баттле возможно больше. Поэтому счёт и `outcome` хранятся не в строке игрока и не в паре `p1/p2`.

### Редактор и выгрузки

| Таблица | Ключевые поля | Назначение |
|---|---|---|
| `corrections` | `table_name`, `row_id`, `field`, `old_value`, `new_value`, `editor`, `op`, `reverted_at` | Полевой журнал; `op` группирует одну операцию |
| `incoming` | `batch`, `source`, `source_ref`, `payload`, `verdict`, `matched_match_id` | Сырой результат импорта и решение сверки |
| `publish_requests` | `revision`, `corrections_live`, `editor`, `note`, `status`, `applied_at`, `detail` | Запрос на публикацию; не является журналом правок |

`corrections` и `publish_requests` не имеют FK на произвольные `table_name/row_id`: это intentionally generic журналы, целостность обеспечивает код операции.

### Вики

| Таблица | Ключевые поля | Назначение |
|---|---|---|
| `wiki_articles` | `legacy_id UNIQUE`, `slug UNIQUE`, `status`, `revision`, `deleted_at`, `deleted_by` | Текущий редактируемый snapshot; `legacy_source`/`legacy_metadata` неизменяемы |
| `wiki_revisions` | `article_id`, `revision`, `published_at` | Полная история title/body/media; unique `(article_id, revision)` |

`status` допускает только `draft` и `published`; корзина определяется парными `deleted_at`/`deleted_by` с CHECK. Мягкое удаление не меняет контент, ревизии, source или metadata. `recover` только очищает tombstone, тогда как restore создаёт новую ревизию-черновик из истории.

Публичная страница выбирает максимальный номер ревизии с `published_at IS NOT NULL`, а не текущий snapshot. Поэтому save опубликованной статьи переводит snapshot в `draft`, но предыдущая опубликованная ревизия остаётся видимой. Публичный генератор исключает tombstone, однако проверяет slug всех статей, включая drafts и корзину.

## Важные поля `matches`

### Срезы

- `pool` — рейтинговый пул источников;
- `catalog` — сезонный/кубковый каталог;
- `special` — специальный турнир с `doc_id`;
- `team` — командный турнир с `doc_id`.

`duplicate_of` — служебная связь «та же игра уже есть», в том числе между pool и catalog. Сама по себе она **не скрывает** витрину. `hidden_by` означает второй показ внутри одного `row_set`; именно reader скрывает такие строки.

### Статусы и фазы

`status`:

- `played` — обычный результат;
- `technical` — техническое поражение/снятие;
- `void` — обратимо исключена;
- `scheduled` — запланирована.

`phase`:

- `regular`;
- `overtime`;
- `penalties`;
- `overtime_penalties` — матч дошёл и до OT, и до серии.

`outcome` стороны: `win`, `loss`, `draw`, `none`. Для технических матчей допустимы `none`; исход важнее одного только счёта.

### Даты и порядок

`played_on` — ISO-дата или NULL. `date_precision`: `exact`, `month`, `season`, `source_order`, `none`. Валидатор требует, чтобы `exact` имел дату, а неточные значения — не имели её.

`order_in_source` сохраняет последовательность, необходимую Elo replay. При неполной дате год может определяться турниром/документом по правилам `portal.elo.rating_year()`.

### Защита и provenance

- `manual=1` — правку/создание сделал редактор, импортёр не должен перезаписать;
- `source` + `source_ref` — идентичность у источника;
- `source_locator`, `source_page`, `source_text`, `source_date_raw`, `source_place`, `note` сохраняют доказательства и контекст;
- `series_detail` хранит счёт по ногам серии;
- `is_playoff` и `in_rating_pool` — отдельные флаги, их нельзя выводить друг из друга автоматически.

Schema unique — `(source, source_ref)` при непустом `source_ref`. Валидатор строже: `source_ref` должен быть уникален **глобально**.

## Два views

- `v_singles_pool` — плоский набор 1×1 без `duplicate_of` и `void`, где ровно один игрок на сторону;
- `v_rating_pool` — строки `v_singles_pool`, у которых `matches.in_rating_pool=1`.

**Известный дефект:** view `v_singles_pool` в `schema.sql` выставляет `ot` только для `overtime`, `pk` только для `penalties`. Для `overtime_penalties` оба флага теряются. `db/fields.py` содержит правильное отображение. Сейчас 231 строка имеет эту фазу, но ни одна не входит в 402-строчный SQL rating pool, поэтому дефект латентен для текущего SQL-Elo. Canonical Python history использует отдельную логику.

## Текущий срез SQLite

Файл: 31 887 360 байт; SQLite 3.53.4; SHA-256: `2f4d53474523a65e50d3e52d1247107b2b86fffc6a099ca375671afcafa56856`.

| Таблица | Строк |
|---|---:|
| `disciplines` | 4 |
| `players` | 133 |
| `player_aliases` | 181 |
| `tournaments` | 51 |
| `stages` | 337 |
| `series` | 0 |
| `tournament_docs` | 15 |
| `matches` | 4 246 |
| `match_sides` | 8 492 |
| `side_players` | 10 010 |
| `match_links` | 4 907 |
| `corrections` | 31 |
| `incoming` | 209 |
| `publish_requests` | 0 |
| `wiki_articles` | 749 |
| `wiki_revisions` | 867 |

Read-only проверка SQLite: `integrity_check=ok`, `foreign_key_check` — 0 ошибок. Нет повторных `source_ref`, битых duplicate/hidden ссылок и self-reference; нет `hidden_by` chains. 68 строк имеют одновременно `duplicate_of` и `hidden_by`; 9 двухшаговых duplicate chains находятся в Solo Goal 3 Autumn 2021.

Вики: 748 статей из VK и 1 HTML; 139 пустых `legacy_source`, но публичный генератор показывает 140 пустых `body_text`; metadata-only history — 20 097 записей. Все 867 ревизий опубликованы: 749 ревизий 1 и 118 ревизий 2. Tombstone-статей нет, все 749 snapshots имеют `status='published'`.

Ревизия 1 содержит 119 ссылок `/wiki/index.html?q=id...`; после исправления VK-упоминаний `[[id...|Имя]]` соответствующие 118 ревизий 2 содержат `https://vk.ru/id...`. `legacy_source`, `legacy_metadata` и provenance сохранены.

Распределение матчей:

| Признак | Значения |
|---|---|
| `row_set` | catalog 2 713; pool 402; special 482; team 649 |
| `status` | played 4 201; technical 45; void 0; scheduled 0 |
| `phase` | regular 3 752; overtime 106; penalties 157; overtime_penalties 231 |
| `manual=1` | 15 |
| `is_playoff=1` | 429 |
| `played_on` заполнен | 2 126 |
| `source_ref` заполнен | 1 517; NULL — 2 729 |
| `duplicate_of` заполнен | 452 |
| `hidden_by` заполнен | 68 |
| `doc_id` заполнен | 1 131 |

Очередь: 207 `conflict`, 2 `same`; нет `unreviewed`, `new`, `rejected`. Из конфликтов командного архива 53 не имеют `matched_match_id`.

Две живые операции журнала: `8eb076cf44bd` — 16 записей/11 строк; `bb9218bab5cc` — 15 записей/13 строк. Это факт текущей SQLite, а не доказательство production-журнала.

## 23 инварианта матчей и 7 вики

`db/validate.py` проверяет 23 инварианта матчей:

1. матч без сторон;
2. непрерывность `side_index` от 0;
3. согласованность `outcome` и счёта;
4. равный счёт в нерегулярной фазе с недопустимым исходом;
5. несимметричную ничью;
6. технический матч без корректной снявшейся стороны;
7. цепочку `hidden_by`;
8. `hidden_by` в другом `row_set`;
9. повтор `source_ref`;
10. pool без `source_ref`;
11. будущую дату;
12. дату раньше 2000 года;
13. несовпадение `date_precision` и `played_on`;
14. стадию из другого турнира;
15. одного игрока в обеих сторонах;
16. повтор ника;
17. сторону без игрока и подписи;
18. pool/catalog без счёта и без пометки;
19. special/team без `doc_id`;
20. pool/catalog с `doc_id`;
21. несовпадение `row_set` и `doc.kind`;
22. документ без сторон 0 и 1;
23. один `doc_id` в разных турнирах.

После появления wiki-таблиц добавляются 7 проверок:

1. текущий snapshot совпадает с текущей ревизией;
2. опубликованная статья имеет опубликованную ревизию и совпадающий timestamp;
3. известен `source_format`;
4. известен `status`;
5. slug безопасен и не равен `index`;
6. `legacy_metadata` — JSON-объект;
7. `media_json` — JSON-объект.

Дополнительно валидатор требует непустые catalog/pool, минимум один special и один team document, определённый Elo-год для pool и отсутствие alias, переименовывающего уже существующий канонический ник.

Read-only проверка через `validate.run()` и SQLite URI `file:...?mode=ro` дала: 4 246 строк, 452 дубля, 68 скрытых, 2 560 матчей витрины, pool 402, 15 документов (special 10, team 5), 1 131 игра с документом; все 23 матчевых и 7 wiki-инвариантов выполнены. `store.connect()` не принимает аргумент `mode`; read-only режим задавался URI, а сам вызов соединения в аудите подменялся. Обычный `python db/validate.py` также завершился с `OK: инварианты матчей (23) и вики (7) выполнены`.

## Источники данных

| Источник | Носитель/инструмент | Роль |
|---|---|---|
| VK archive/live | `collectors/`, `data/vk_live_matches.json`, `vk_page`/`vk_text` | Подтверждения, live-строки, provenance |
| wiki-pages archive | `archive/wiki-pages-2026-11-28/`, `db/wiki_import.py` | 749 статей, исходная VK/HTML-разметка и metadata-only history |
| Sportcup | `collectors/sync_sportcup.py`, `data/sportcup_games.json` | Frozen snapshot 2026-11-02; 374 UUID, 298 rating matches после 12 void decisions |
| Сезонные носители | `db/build_db.py`, сезонные JSON/CSV | Pool, каталог и aliases |
| Специальные турниры | `special_tournaments_data.json`, `db/import_stores.py` | 10 документов, 97 carrier rows |
| Командный архив | `team_tournaments_data.json`, `db/import_stores.py` | 5 документов, 16 carrier rows |
| Восстановленный архив | `data/team_recovered_matches.json`, `db/import_live.py` | 542 строки |
| Исторический кубок | `db/import_stores.py`, `db/catalog.py` | Отдельный порядок 82 строк |
| Турнирные хроники | `tournament_chronicles_data.py` | Текстовое обогащение, не первичная нормализация матчей |
| Цитаты | данные генератора цитатника | Отдельный публичный контент |
| Ручные решения | editor/queue | `manual`, corrections, incoming verdicts |

Внешние ссылки на VK/Google Sheets/Sportcup должны проверяться перед импортом. По правилам проекта нельзя переносить число в базу только потому, что инструмент его вернул: адрес источника и арифметика перепроверяются.

## Импортный пайплайн

```mermaid
flowchart LR
    A[Source JSON/CSV/API] --> B[Source-specific parser]
    B --> C[Canonical candidates]
    C --> D{source_ref found?}
    D -->|yes| E[Insert-once or manual protection]
    D -->|no| F[Source/place/date matching]
    E --> G{Existing identical?}
    F --> G
    G -->|same| H[same]
    G -->|different| I[conflict + payload]
    G -->|new| J[manual-safe insert]
    H --> K[incoming]
    I --> K
    J --> L[matches / links / docs]
    K --> M[Lore review]
```

Правила:

- Pool import идемпотентен по `(source, source_ref)` и вставляет запись один раз.
- Wiki import по умолчанию dry-run, проверяет SHA-256 JSONL по archive manifest и при повторном применении сверяет provenance, не затирая правки. В рабочей SQLite уже импортированы все 749 статей.
- Store import может пересоздать свой неманипулируемый срез; стабильный контент не гарантирует стабильные ID.
- `manual=1` защищает отдельные отредактированные строки, но не делает всю базу неизменяемой при обычной полной пересборке.
- Конфликт не разрешается автоматически в пользу нового источника.
- `void` сохраняет строку и даёт возможность восстановления.
- Для спорных решений требуется лоровед, а не догадка по score alone.

`build_all.py --from-store` нужен для публикации правок: пропускает пересоздание базы из носителей и hosted pull, но **не является полностью read-only** — аудио, `elo_review_queue.py`, валидация и генераторы могут менять производственные файлы/очередь.

## Журнал и undo

Каждое изменение поля создаёт `corrections` с `old_value`/`new_value`; всем затронутым матчам ставится `manual=1`. `op` — 12 hex-символов UUID.

Undo:

- `last` — последняя операция;
- `op:<label>` — конкретная метка;
- числовой ID — конкретная correction.

Защита от поздних правок существует не для всех форм undo. Числовой undo может откатить часть операции, если после неё изменили связанное поле. Перед откатом нужно проверить журнал и текущее состояние.

`publish_requests` не пишется в corrections и не откатывается как правка архива.

## Правила изменения данных

1. Сначала прочитать `db/schema.sql`, importer и валидатор.
2. Сделать копию SQLite и зафиксировать её хеш.
3. Определить источник, `source_ref`, season, tournament container и duplicate rule.
4. Использовать review/dry-run там, где он предусмотрен.
5. Не выводить identity только из счёта.
6. Сохранять исходные URL, текст и неразрешённые строки.
7. Запустить узкие importer/edit tests и `db/validate.py`.
8. Для sync сначала `python db/sync.py status`; не перезаписывать БД по row counts.
9. Не удалять/сливать неоднозначные записи без решения владельца данных.

Подробнее — проектные skills [data-integrity](../../.agents/skills/data-integrity/SKILL.md) и [import-reconciliation](../../.agents/skills/import-reconciliation/SKILL.md). Второй файл может быть untracked в конкретной копии репозитория; это локальные инструкции, а не гарантированная часть Git.

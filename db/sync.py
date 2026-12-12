"""Синхронизация данных между локальной SQLite (data/nst.db) и серверным Postgres (Neon).

Команды:
  python db/sync.py init    — накат структуры (таблицы, вьюхи) из db/pg.py: schema() в Neon
  python db/sync.py push    — перенос всех данных из SQLite в Neon с обновлением последовательностей
  python db/sync.py status  — сверка содержимого SQLite и Neon (количества — справочно)
  python db/sync.py pull    — выгрузка правок из Neon в локальную базу
"""

import argparse
import contextlib
import sys
from pathlib import Path

import psycopg

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from db import acme_events, pg, store
from db.content_fingerprint import database_fingerprint
from portal.env_file import secret

TABLES_ORDER = (
    "disciplines",
    "tournaments",
    "stages",
    "series",
    "tournament_docs",
    "players",
    "player_aliases",
    "matches",
    "match_sides",
    "side_players",
    "match_links",
    "standings",
    "standing_rows",
    "standing_row_players",
    "incoming",
    "corrections",
    "publish_requests",
    "wiki_articles",
    "wiki_revisions",
)

IDENTITY_TABLES = (
    "disciplines",
    "tournaments",
    "stages",
    "series",
    "tournament_docs",
    "players",
    "player_aliases",
    "matches",
    "match_sides",
    "side_players",
    "match_links",
    "standings",
    "standing_rows",
    "standing_row_players",
    "incoming",
    "corrections",
    "publish_requests",
    "wiki_articles",
    "wiki_revisions",
)

# Журнал имеет серверную схему без id; её нельзя выдумывать в canonical DDL/init.
OPTIONAL_TABLES = (acme_events.TABLE,)


def get_pg_url(url=None):
    """Возвращает строку подключения к Postgres из аргумента или окружения."""
    res = url or secret("NST_POSTGRES_URL") or secret("DATABASE_URL")
    if not res:
        raise ValueError(
            "Не задан URL подключения к Postgres. "
            "Укажите NST_POSTGRES_URL в .env или передайте через --url."
        )
    return res


def init_pg(pg_con):
    """Применяет DDL-схему к Postgres."""
    ddl = pg.schema()
    with pg_con.cursor() as cur:
        cur.execute(ddl)
    pg_con.commit()
    print("OK: схема Postgres успешно применена")


def _expected_columns():
    reference = store.connect(":memory:")
    try:
        reference.executescript((ROOT / "db" / "schema.sql").read_text(encoding="utf-8"))
        return {table: [row[1] for row in reference.execute(f"PRAGMA table_info({table})")]
                for table in TABLES_ORDER}
    finally:
        reference.close()


def _check_local_schema(con):
    expected = _expected_columns()
    problems = []
    for table, columns in expected.items():
        actual = [row[1] for row in con.execute(f"PRAGMA table_info({table})")]
        if not actual:
            problems.append(f"нет таблицы {table}")
        elif actual != columns:
            missing = [column for column in columns if column not in actual]
            extra = [column for column in actual if column not in columns]
            if missing:
                problems.append(f"{table}: нет колонок {', '.join(missing)}")
            if extra:
                problems.append(f"{table}: лишние колонки {', '.join(extra)}")
            if not missing and not extra:
                problems.append(f"{table}: несовпадает порядок колонок")
    if problems:
        raise ValueError("Локальная схема не совпадает с db/schema.sql: " + "; ".join(problems))
    return expected


def _check_catalog(actual, expected, label):
    """Обязательны все canonical-таблицы; разрешено только именованное расширение."""
    missing = set(expected) - set(actual)
    extra = set(actual) - set(expected) - set(OPTIONAL_TABLES)
    problems = []
    if missing:
        problems.append("нет таблиц " + ", ".join(sorted(missing)))
    if extra:
        problems.append("неизвестные таблицы " + ", ".join(sorted(extra)))
    for table in set(expected) & set(actual):
        columns = [name for name, _ in actual[table]]
        if set(columns) != set(expected[table]) or len(columns) != len(expected[table]):
            problems.append(f"{table}: несовпадающие колонки")
    if problems:
        raise ValueError(f"Несовместимая схема {label}: " + "; ".join(problems))
    if acme_events.TABLE in actual:
        acme_events.check_columns(actual[acme_events.TABLE])


def push(sqlite_path=None, pg_url=None):
    """Переносит весь срез данных из SQLite в Postgres."""
    url = get_pg_url(pg_url)
    target = Path(sqlite_path or store.DB_PATH)
    if not target.is_file():
        raise FileNotFoundError(f"Нет локальной базы: {target}")
    with contextlib.closing(store.connect(target)) as sqlite_con:
        expected = _check_local_schema(sqlite_con)
        sqlite_con.execute("BEGIN")  # все таблицы читаются из одного среза
        local_columns = acme_events.table_columns(sqlite_con)
        _check_catalog(local_columns, expected, "SQLite")
        with psycopg.connect(url) as pg_con:
            remote_columns = acme_events.table_columns(pg_con)
            _check_catalog(remote_columns, expected, "Postgres")
            if (acme_events.TABLE in local_columns) != (acme_events.TABLE in remote_columns):
                raise ValueError("acme_editor_events есть только с одной стороны; push остановлен до очистки")
            tables = (*TABLES_ORDER, *(table for table in OPTIONAL_TABLES if table in remote_columns))
            # 1. Очистка таблиц в Postgres в безопасном режиме
            with pg_con.cursor() as cur:
                # Снимаем циклические внешние ключи на время массовой заливки
                cur.execute("ALTER TABLE matches DROP CONSTRAINT IF EXISTS matches_duplicate_of_fkey;")
                cur.execute("ALTER TABLE matches DROP CONSTRAINT IF EXISTS matches_hidden_by_fkey;")
                tables_list = ", ".join(f'"{t}"' for t in tables)
                cur.execute(f"TRUNCATE TABLE {tables_list} CASCADE;")
            # 2. Перенос данных по каждой таблице
            total_rows = 0
            for table in tables:
                columns = expected[table] if table in expected else acme_events.COLUMNS
                cols_sql = ", ".join(f'"{c}"' for c in columns)
                placeholders = ", ".join(["%s"] * len(columns))
                insert_sql = f'INSERT INTO "{table}" ({cols_sql}) VALUES ({placeholders})'

                rows = sqlite_con.execute(f"SELECT {cols_sql} FROM {table}").fetchall()
                if rows:
                    with pg_con.cursor() as cur:
                        cur.executemany(insert_sql, rows)
                    total_rows += len(rows)
                print(f"  {table:18s}: {len(rows):5d} строк перенесено")

            # 3. Восстановление циклических внешних ключей и последовательностей
            with pg_con.cursor() as cur:
                cur.execute("""
                    ALTER TABLE matches
                    ADD CONSTRAINT matches_duplicate_of_fkey FOREIGN KEY (duplicate_of) REFERENCES matches(id);
                """)
                cur.execute("""
                    ALTER TABLE matches
                    ADD CONSTRAINT matches_hidden_by_fkey FOREIGN KEY (hidden_by) REFERENCES matches(id);
                """)
                for table in IDENTITY_TABLES:
                    cur.execute(f"""
                        SELECT setval(
                            pg_get_serial_sequence('{table}', 'id'),
                            COALESCE((SELECT MAX(id) FROM "{table}"), 1),
                            (SELECT MAX(id) IS NOT NULL FROM "{table}")
                        );
                    """)
            pg_con.commit()

    print(f"OK: push завершён успешно, всего перенесено строк: {total_rows}")


def pull(sqlite_path=None, pg_url=None):
    """Заменить данные готовой SQLite-базы одним согласованным срезом Postgres.

    Схема должна быть подготовлена сборкой. При ошибке чтения, вставки или внешних ключей
    локальная транзакция откатывается целиком; схема и прежние данные сохраняются.
    """
    url = get_pg_url(pg_url)
    target = Path(sqlite_path or store.DB_PATH)
    if not target.is_file():
        raise FileNotFoundError(f"Нет локальной базы: {target}; сначала python build_all.py")
    total_rows = 0
    with contextlib.closing(store.connect(target)) as local, psycopg.connect(url) as remote:  # noqa: SIM117
        with remote.cursor() as cur:
            cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            expected = _check_local_schema(local)
            _check_catalog(acme_events.table_columns(local), expected, "SQLite")
            remote_columns = acme_events.table_columns(remote)
            _check_catalog(remote_columns, expected, "Postgres")
            local.execute("PRAGMA foreign_keys = OFF")
            with local:
                local.execute("BEGIN IMMEDIATE")
                for table in reversed(TABLES_ORDER):
                    local.execute(f'DELETE FROM "{table}"')
                for table in TABLES_ORDER:
                    columns = [row[1] for row in local.execute(f'PRAGMA table_info("{table}")')]
                    if not columns:
                        raise ValueError(f"Нет таблицы {table}; сначала обновите локальную схему")
                    cols_sql = ", ".join(f'"{column}"' for column in columns)
                    cur.execute(f'SELECT {cols_sql} FROM "{table}"')
                    rows = cur.fetchall()
                    placeholders = ", ".join("?" for _ in columns)
                    local.executemany(
                        f'INSERT INTO "{table}" ({cols_sql}) VALUES ({placeholders})', rows)
                    total_rows += len(rows)
                    print(f"  {table:18s}: {len(rows):5d} строк получено")
                events = acme_events.copy(remote, local, source_columns=remote_columns)
                total_rows += events
                print(f"  {acme_events.TABLE:18s}: {events:5d} строк получено (optional)")
                errors = local.execute("PRAGMA foreign_key_check").fetchall()
                if errors:
                    raise ValueError(f"Нарушены внешние ключи: {len(errors)}")
    print(f"OK: pull завершён успешно, всего получено строк: {total_rows}")


def status(sqlite_path=None, pg_url=None):
    """Сверить содержимое двух согласованных срезов; количества строк — только справка.

    Каждый движок читается в своём snapshot: общей распределённой транзакции нет.
    Недоступность Postgres или ошибка чтения не превращается в успешную сверку.
    """
    target = Path(sqlite_path or store.DB_PATH)
    if not target.is_file():
        raise FileNotFoundError(f"Нет локальной базы: {target}")
    url = get_pg_url(pg_url)
    with contextlib.closing(store.connect(target)) as local, psycopg.connect(url) as remote:
        sqlite_state = database_fingerprint(local)
        pg_state = database_fingerprint(remote)

    print("Сверка SHA-256 содержимого; количества строк приведены справочно.")
    print(f"{'Таблица':22s} {'SQLite':>8s} {'Postgres':>10s} {'Статус':>8s}")
    print("-" * 52)
    local_tables, remote_tables = sqlite_state["tables"], pg_state["tables"]
    extra = sorted((local_tables.keys() | remote_tables.keys()) - set(TABLES_ORDER))
    all_ok = True
    for table in (*TABLES_ORDER, *extra):
        left, right = local_tables.get(table), remote_tables.get(table)
        match = left is not None and right is not None and left == right
        all_ok = all_ok and match
        s_cnt = str(left["rows"]) if left is not None else "—"
        p_cnt = str(right["rows"]) if right is not None else "—"
        status_str = "OK" if match else "DIFF"
        print(f"{table:22s} {s_cnt:>8s} {p_cnt:>10s} {status_str:>8s}")
    print(f"SQLite SHA-256:   {sqlite_state['sha256']}")
    print(f"Postgres SHA-256: {pg_state['sha256']}")
    return 0 if all_ok else 1


def main(argv=None):
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Синхронизация SQLite <-> Postgres (Neon)")
    parser.add_argument("command", choices=["init", "push", "pull", "status"], help="Команда для выполнения")
    parser.add_argument("--url", help="Строка подключения к Postgres (по умолчанию из .env)")
    parser.add_argument("--sqlite", help="Путь к файлу SQLite (по умолчанию data/nst.db)")

    args = parser.parse_args(argv)
    if args.command == "init":
        with psycopg.connect(get_pg_url(args.url)) as con:
            init_pg(con)
    elif args.command == "push":
        push(args.sqlite, args.url)
    elif args.command == "pull":
        pull(args.sqlite, args.url)
    elif args.command == "status":
        sys.exit(status(args.sqlite, args.url))


if __name__ == "__main__":
    main()

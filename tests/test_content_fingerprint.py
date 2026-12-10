"""Смысловая сверка: локальная SQLite и явно поддельный PG, без внешнего сервера."""

import contextlib
import json
import re
import sqlite3
from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest
from psycopg.pq import TransactionStatus

from db import content_fingerprint as fingerprint
from db import pg, store


class FakePostgres:
    """Только тестовый DB-API: PG-метаданные/транзакции над отдельным SQLite-файлом.

    Не является доказательством работы настоящего PG. В частности, ::text здесь
    снимается, а преобразование драйверных типов задаёт явный callback convert.
    """

    def __init__(self, path, *, convert=None, column_types=None, fail_table=None,
                 after_table=None, autocommit=False, isolation=None, dictionary=False):
        self.con = sqlite3.connect(path)
        self.con.execute("PRAGMA query_only = ON")
        self.info = SimpleNamespace(transaction_status=TransactionStatus.IDLE)
        self.autocommit = autocommit
        self.isolation = isolation or "read committed"
        self.convert = convert or (lambda table, column, value: value)
        self.column_types = column_types or {}
        self.fail_table = fail_table
        self.after_table = after_table
        self.dictionary = dictionary
        self.statements = []
        self.rollbacks = 0
        self.closed = False
        if isolation:
            self.con.execute("BEGIN")
            self.info.transaction_status = TransactionStatus.INTRANS

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def cursor(self):
        return FakeCursor(self)

    def rollback(self):
        self.rollbacks += 1
        self.con.rollback()
        self.info.transaction_status = TransactionStatus.IDLE

    def close(self):
        self.closed = True
        self.con.close()

    def query(self, sql):
        self.statements.append(sql.strip())
        if sql.startswith(("SET TRANSACTION", "BEGIN ISOLATION")):
            self.con.execute("BEGIN")
            self.info.transaction_status = TransactionStatus.INTRANS
            self.isolation = "repeatable read"
            return [], []
        if sql == "SHOW transaction_isolation":
            return [(self.isolation,)], [("transaction_isolation",)]
        if "information_schema.columns" in sql:
            rows = []
            for (table,) in self.con.execute("SELECT name FROM sqlite_master WHERE type = 'table'"):
                if table.startswith("sqlite_"):
                    continue
                for column in self.con.execute(f'PRAGMA table_info("{table}")'):
                    declared = self.column_types.get((table, column[1]), column[2].lower())
                    rows.append((table, column[1], declared))
            return rows[::-1], [("table_name",), ("column_name",), ("data_type",)]
        table = re.search(r'FROM "((?:[^"]|"")+)"', sql)[1].replace('""', '"')
        if table == self.fail_table:
            raise RuntimeError("обрыв чтения PG")
        translated = re.sub(r'("(?:[^"]|"")+")::text AS \1', r"\1", sql)
        cursor = self.con.execute(translated)
        rows = [tuple(self.convert(table, column[0], value)
                      for column, value in zip(cursor.description, row)) for row in cursor.fetchall()]
        if self.after_table:
            self.after_table(table)
        return rows[::-1], cursor.description


class FakeCursor:
    """Отдельное закрытие курсора не закрывает соединение."""

    def __init__(self, connection):
        self.connection = connection
        self.description = None

    def execute(self, sql):
        self.rows, self.description = self.connection.query(sql)
        return self

    def fetchall(self):
        if self.connection.dictionary:
            return [dict(zip([column[0] for column in self.description], row)) for row in self.rows]
        return self.rows

    def close(self):
        pass


def sqlite_fingerprint(ddl, rows=()):
    """Малая самостоятельная БД без зависимости от общего футбольного fixture."""
    with contextlib.closing(sqlite3.connect(":memory:")) as con:
        con.executescript(ddl)
        if rows:
            con.executemany("INSERT INTO facts VALUES (?)", [(value,) for value in rows])
            con.commit()
        return fingerprint.database_fingerprint(con)


def value_fingerprint(value, declared="TEXT"):
    return sqlite_fingerprint(f"CREATE TABLE facts(value {declared})", [value])


def test_contract_is_versioned_complete_repeatable_and_json_serializable(db_path):
    with contextlib.closing(store.connect(db_path)) as con:
        before = con.total_changes
        result = fingerprint.database_fingerprint(con)
        assert result == fingerprint.database_fingerprint(con)
        assert result == json.loads(json.dumps(result))
        assert result["algorithm"] == fingerprint.ALGORITHM == "nst-content-sha256-v1"
        assert result["normalization_version"] == fingerprint.NORMALIZATION_VERSION == 1
        assert re.fullmatch("[0-9a-f]{64}", result["sha256"])
        expected = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert set(result["tables"]) == expected
        assert list(result["tables"]) == sorted(expected)
        for table, state in result["tables"].items():
            assert state["rows"] == con.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0]
            assert re.fullmatch("[0-9a-f]{64}", state["sha256"])
        assert con.total_changes == before
        assert not con.in_transaction


def test_normalization_v1_has_fixed_digest_contract():
    # Отпечатки входят во внешние release-манифесты: смена формата требует новой версии.
    result = sqlite_fingerprint("""
        CREATE TABLE facts(id INTEGER, text TEXT);
        INSERT INTO facts VALUES (1, ' Архив '), (2, NULL);
    """)
    assert result["normalization_version"] == 1
    assert result["sha256"] == "539e204a3a55eb3c17afc89050fc063e8e64ff5ba32e3bb6f949fdfbd562aae4"
    assert result["tables"]["facts"] == {
        "rows": 2, "sha256": "e64bc27f0951229c97566e67591c4fec4046f8db51d1e7e28ce7cb2f687e8210",
    }


def test_physical_row_and_column_order_do_not_change_fingerprint():
    left = sqlite_fingerprint("""
        CREATE TABLE facts(id INTEGER, name TEXT, score INTEGER);
        INSERT INTO facts VALUES (2, 'Я', 3), (1, 'а', 0), (1, 'а', 0);
        CREATE VIEW ignored AS SELECT * FROM facts;
    """)
    right = sqlite_fingerprint("""
        CREATE TABLE facts(score INTEGER, name TEXT, id INTEGER);
        INSERT INTO facts VALUES (0, 'а', 1), (0, 'а', 1), (3, 'Я', 2);
    """)
    assert left == right
    without_duplicate = sqlite_fingerprint("""
        CREATE TABLE facts(id INTEGER, name TEXT, score INTEGER);
        INSERT INTO facts VALUES (2, 'Я', 3), (1, 'а', 0);
    """)
    assert without_duplicate["sha256"] != left["sha256"]


def test_empty_tables_column_names_and_internal_tables_are_not_lost():
    empty = sqlite_fingerprint("CREATE TABLE facts(id INTEGER PRIMARY KEY AUTOINCREMENT, value TEXT)")
    renamed = sqlite_fingerprint("CREATE TABLE facts(id INTEGER PRIMARY KEY AUTOINCREMENT, other TEXT)")
    absent = sqlite_fingerprint("")
    assert set(empty["tables"]) == {"facts"}
    assert empty["tables"]["facts"]["rows"] == 0
    assert len({empty["sha256"], renamed["sha256"], absent["sha256"]}) == 3


@pytest.mark.parametrize("left,right", [
    (None, ""), ("", " "), ("ник", "Ник"), ("ник", "ник "),
    ("а  б", "а б"), ("а\r\nб", "а\nб"), ("ё", "е\u0308"),
    ('{"a":1,"b":2}', '{"b":2,"a":1}'), ("01", "1"),
    ("2026-12-08 10:00:00", "2026-12-08T10:00:00Z"),
    ("null", None), ("1", "1.0"),
])
def test_ordinary_text_is_never_semantically_folded(left, right):
    assert value_fingerprint(left)["sha256"] != value_fingerprint(right)["sha256"]


def test_json_is_canonical_only_for_declared_or_registered_json_columns():
    left = '{"b": [1,true,null,"  x "], "a": 1.00}'
    right = '{"a": 1, "b":[1.0,true,null,"  x "]}'
    assert value_fingerprint(left, "JSON") == value_fingerprint(right, "JSON")
    with contextlib.closing(sqlite3.connect(":memory:")) as con:
        con.execute("CREATE TABLE incoming(payload TEXT)")
        con.execute("INSERT INTO incoming VALUES (?)", (left,))
        before = fingerprint.database_fingerprint(con)
        con.execute("UPDATE incoming SET payload = ?", (right,))
        assert before == fingerprint.database_fingerprint(con)


@pytest.mark.parametrize("left,right", [
    ('[1,2]', '[2,1]'), ('{"a":true}', '{"a":1}'),
    ('{"a":" x "}', '{"a":"x"}'), (None, 'null'),
    ('{"a":1,"a":2}', '{"a":2}'), ('не JSON', ' не JSON'),
    ('{"v":12345678901234567890123456789.1}', '{"v":12345678901234567890123456789.2}'),
])
def test_json_keeps_array_order_scalar_types_null_and_exact_numbers(left, right):
    assert value_fingerprint(left, "JSON")["sha256"] != value_fingerprint(right, "JSON")["sha256"]


@pytest.mark.parametrize("left,right", [
    ("2026-12-08 10:00:00", "2026-12-08T13:00:00.000000+03:00"),
    ("2026-12-08 10:00:00.123456", "2026-12-08T10:00:00.123456Z"),
])
def test_datetime_equivalence_is_utc_and_preserves_microseconds(left, right):
    assert value_fingerprint(left, "TIMESTAMP") == value_fingerprint(right, "TIMESTAMP")


@pytest.mark.parametrize("left,right", [
    ("2026-12-08T10:00:00Z", "2026-12-08T10:00:00+01:00"),
    ("2026-12-08 10:00:00.123456", "2026-12-08 10:00:00.123457"),
    ("2026-12-08 10:00:00.1234567", "2026-12-08 10:00:00.123456"),
    ("не дата", " не дата"),
])
def test_datetime_does_not_discard_instant_precision_or_malformed_text(left, right):
    assert value_fingerprint(left, "TIMESTAMP")["sha256"] != value_fingerprint(right, "TIMESTAMP")["sha256"]


@pytest.mark.parametrize("wrapped,dictionary", [(False, False), (True, True)])
def test_fake_pg_driver_types_equal_local_sqlite(tmp_path, wrapped, dictionary):
    path = tmp_path / "typed.db"
    with contextlib.closing(sqlite3.connect(path)) as con:
        con.executescript("""
            CREATE TABLE incoming(id INTEGER, payload TEXT);
            INSERT INTO incoming VALUES (1, '{"z":[1,true],"a":null}');
            CREATE TABLE players(id INTEGER, nick TEXT, created_at TEXT);
            INSERT INTO players VALUES (1, ' Ник ', '2026-12-08 10:00:00');
            CREATE TABLE facts(flag INTEGER, amount NUMERIC, data BLOB, day DATE);
            INSERT INTO facts VALUES (1, 1.25, x'0001ff', '2026-12-08');
        """)
        local = fingerprint.database_fingerprint(con)

    def convert(table, column, value):
        if column == "payload":
            return {"a": None, "z": [Decimal("1.0"), True]}
        if column == "created_at":
            return datetime(2026, 12, 8, 10, tzinfo=UTC)
        if column == "flag":
            return True
        if column == "day":
            return date(2026, 12, 8)
        if isinstance(value, bytes):
            return memoryview(value)
        return Decimal(str(value)) if isinstance(value, (int, float)) else value

    with contextlib.closing(FakePostgres(path, convert=convert, dictionary=dictionary, column_types={
        ("incoming", "payload"): "jsonb", ("players", "created_at"): "timestamp with time zone",
        ("facts", "flag"): "boolean", ("facts", "amount"): "numeric", ("facts", "data"): "bytea",
    })) as remote:
        assert fingerprint.database_fingerprint(pg.PgConnection(remote) if wrapped else remote) == local
        assert remote.statements[0] == "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"
        assert remote.rollbacks == 1
        assert remote.info.transaction_status == TransactionStatus.IDLE


def test_sqlite_snapshot_survives_concurrent_commit_between_tables(tmp_path):
    path = tmp_path / "snapshot.db"
    with contextlib.closing(sqlite3.connect(path)) as reader, contextlib.closing(sqlite3.connect(path)) as writer:
        writer.execute("PRAGMA journal_mode = WAL")
        writer.executescript("CREATE TABLE a(value INTEGER); INSERT INTO a VALUES (1);"
                             "CREATE TABLE b(value INTEGER); INSERT INTO b VALUES (1);")
        expected = fingerprint.database_fingerprint(reader)
        changed = []

        def change_after_first_table(sql):
            if 'FROM "b"' in sql and not changed:
                writer.execute("UPDATE a SET value=2")
                writer.execute("UPDATE b SET value=2")
                writer.commit()
                changed.append(True)

        reader.set_trace_callback(change_after_first_table)
        assert fingerprint.database_fingerprint(reader) == expected
        assert changed == [True]
        assert not reader.in_transaction
        assert fingerprint.database_fingerprint(reader) != expected


def test_sqlite_caller_transaction_is_not_committed_or_rolled_back():
    with contextlib.closing(sqlite3.connect(":memory:")) as con:
        con.executescript("CREATE TABLE a(value INTEGER); INSERT INTO a VALUES (1);")
        before = fingerprint.database_fingerprint(con)
        con.execute("UPDATE a SET value = 2")
        assert fingerprint.database_fingerprint(con) != before
        assert con.in_transaction
        con.rollback()
        assert fingerprint.database_fingerprint(con) == before


def test_fake_pg_snapshot_survives_concurrent_commit_between_tables(tmp_path):
    path = tmp_path / "pg-snapshot.db"
    with contextlib.closing(sqlite3.connect(path)) as writer:
        writer.execute("PRAGMA journal_mode = WAL")
        writer.executescript("CREATE TABLE a(value INTEGER); INSERT INTO a VALUES (1);"
                             "CREATE TABLE b(value INTEGER); INSERT INTO b VALUES (1);")
        expected = fingerprint.database_fingerprint(writer)
        changed = []

        def change_after_first_table(table):
            if table == "a" and not changed:
                writer.execute("UPDATE a SET value=2")
                writer.execute("UPDATE b SET value=2")
                writer.commit()
                changed.append(True)

        with contextlib.closing(FakePostgres(path, after_table=change_after_first_table)) as remote:
            assert fingerprint.database_fingerprint(remote) == expected
            assert changed == [True]
            assert remote.rollbacks == 1
        assert fingerprint.database_fingerprint(writer) != expected


def test_release_readonly_connection_keeps_its_snapshot(tmp_path):
    path = tmp_path / "release.db"
    with contextlib.closing(sqlite3.connect(path)) as con:
        con.executescript("CREATE TABLE facts(value INTEGER); INSERT INTO facts VALUES (1);")
        expected = fingerprint.database_fingerprint(con)
    with contextlib.closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as con:
        con.execute("PRAGMA query_only = ON")
        con.execute("BEGIN")
        assert fingerprint.database_fingerprint(con) == expected
        assert con.in_transaction
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            con.execute("UPDATE facts SET value = 2")


def test_fingerprint_preserves_match_and_wiki_invariants_on_fixture(db_path):
    from fixture_db import close_connections

    from db import validate

    with contextlib.closing(store.connect(db_path)) as con:
        before = fingerprint.database_fingerprint(con)
        with close_connections():
            assert validate.run(db_path) == 0
        assert fingerprint.database_fingerprint(con) == before


@pytest.mark.parametrize("isolation", ["repeatable read", "serializable", "read committed"])
def test_pg_caller_transaction_requires_consistent_isolation_and_is_not_finished(tmp_path, isolation):
    path = tmp_path / "active.db"
    with contextlib.closing(sqlite3.connect(path)) as con:
        con.execute("CREATE TABLE facts(value INTEGER)")
    with contextlib.closing(FakePostgres(path, isolation=isolation)) as remote:
        if isolation == "read committed":
            with pytest.raises(ValueError, match="REPEATABLE READ"):
                fingerprint.database_fingerprint(remote)
            assert remote.statements == ["SHOW transaction_isolation"]
        else:
            fingerprint.database_fingerprint(remote)
            assert not any(sql.startswith("SET TRANSACTION") for sql in remote.statements)
        assert remote.rollbacks == 0
        assert remote.info.transaction_status == TransactionStatus.INTRANS


def test_pg_autocommit_snapshot_and_read_failure_are_rolled_back(tmp_path):
    path = tmp_path / "failed.db"
    with contextlib.closing(sqlite3.connect(path)) as con:
        con.execute("CREATE TABLE facts(value INTEGER)")
    with contextlib.closing(FakePostgres(path, autocommit=True, fail_table="facts")) as remote:
        with pytest.raises(RuntimeError, match="обрыв чтения PG"):
            fingerprint.database_fingerprint(remote)
        assert remote.statements[0] == "BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY"
        assert remote.rollbacks == 1
        assert remote.info.transaction_status == TransactionStatus.IDLE

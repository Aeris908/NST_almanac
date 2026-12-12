"""Перенос среза: успешное чтение и откат без доступа к облачной базе."""

import re
import shutil
import sqlite3
from contextlib import closing

import pytest
from test_content_fingerprint import FakeCursor, FakePostgres

from db import api, store, sync


class Remote:
    """Источник строк для pull; снимок берётся из отдельного SQLite-файла."""

    def __init__(self, path, fail_table=None, corrupt=False):
        self.con = store.connect(path)
        self.fail_table = fail_table
        self.corrupt = corrupt

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.con.close()

    def cursor(self):
        return self

    def execute(self, sql):
        if sql.startswith("SET TRANSACTION"):
            return
        if "information_schema.columns" in sql:
            tables = [row[0] for row in self.con.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
            self.rows = [(table, row[1], row[2].lower()) for table in tables
                         for row in self.con.execute(f'PRAGMA table_info("{table}")')]
            return
        table = re.search(r'FROM "(\w+)"', sql)[1]
        if table == self.fail_table:
            raise RuntimeError("обрыв чтения")
        self.rows = self.con.execute(sql).fetchall()
        if table == "player_aliases" and self.corrupt:
            self.rows = [(row[0], row[1], -999, row[3]) for row in self.rows]

    def fetchall(self):
        return self.rows

    def close(self):
        """Закрытие совмещённого курсора не закрывает соединение до __exit__."""


def contents(path):
    con = store.connect(path)
    try:
        return {table: con.execute(f'SELECT * FROM "{table}" ORDER BY id').fetchall()
                for table in sync.TABLES_ORDER}
    finally:
        con.close()


@pytest.mark.parametrize("fail_table,corrupt", [(None, False), ("match_sides", False), (None, True)])
def test_pull_preserves_complete_snapshot_or_rolls_back(db_path, tmp_path, monkeypatch,
                                                       fail_table, corrupt):
    remote_path = tmp_path / "remote.db"
    shutil.copy(db_path, remote_path)
    con = store.connect(remote_path)
    con.execute("UPDATE players SET nick = nick || ' (сервер)' WHERE id = (SELECT min(id) FROM players)")
    con.commit()
    con.close()
    before = contents(db_path)
    expected = contents(remote_path)
    monkeypatch.setattr(sync.psycopg, "connect",
                        lambda _: Remote(remote_path, fail_table, corrupt))
    if fail_table or corrupt:
        with pytest.raises((RuntimeError, ValueError)):
            sync.pull(db_path, "postgresql://test")
        assert contents(db_path) == before
    else:
        sync.pull(db_path, "postgresql://test")
        assert contents(db_path) == expected


@pytest.mark.parametrize("damage", ["missing_table", "missing_column"])
def test_push_checks_local_schema_before_touching_postgres(db_path, tmp_path, monkeypatch, damage):
    stale = tmp_path / "stale.db"
    shutil.copy(db_path, stale)
    con = store.connect(stale)
    if damage == "missing_table":
        con.execute("DROP TABLE wiki_revisions")
        con.execute("DROP TABLE wiki_articles")
    else:
        con.execute("ALTER TABLE wiki_revisions DROP COLUMN body_text")
    con.commit()
    con.close()
    touched = []

    def forbidden_connection(_):
        touched.append(True)
        raise AssertionError("Postgres затронут до проверки локальной схемы")

    monkeypatch.setattr(sync.psycopg, "connect", forbidden_connection)
    with pytest.raises(ValueError, match="wiki_"):
        sync.push(stale, "postgresql://test")
    assert touched == []


def test_push_does_not_commit_truncate_before_copy_finishes(db_path, monkeypatch):
    class BrokenDestination:
        commits = 0

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def cursor(self):
            return self

        def execute(self, sql):
            pass

        def fetchall(self):
            """Схема доступна до моделируемого обрыва первой вставки."""
            with closing(store.connect(db_path)) as con:
                return [(table, row[1], row[2].lower()) for table in sync.TABLES_ORDER
                        for row in con.execute(f'PRAGMA table_info("{table}")')]

        def close(self):
            """Закрытие тестового курсора не фиксирует соединение."""

        def executemany(self, sql, rows):
            raise RuntimeError("обрыв записи")

        def commit(self):
            self.commits += 1

    remote = BrokenDestination()
    monkeypatch.setattr(sync.psycopg, "connect", lambda _: remote)
    with pytest.raises(RuntimeError, match="обрыв записи"):
        sync.push(db_path, "postgresql://test")
    assert remote.commits == 0


def test_postgres_preview_clones_server_rows(db_path, tmp_path, monkeypatch):
    from collections import namedtuple
    from unittest.mock import Mock, call

    from db import pg

    Column = namedtuple("Column", "name")

    class PreviewCursor(FakeCursor):
        """PgCursor передаёт параметры optional-introspection отдельным аргументом."""

        def execute(self, sql, params=None):
            if "information_schema.columns" in sql and params is not None:
                self.connection.statements.append(sql.strip())
                self.rows = [(row[1], row[2].lower()) for row in self.connection.con.execute(
                    f'PRAGMA table_info("{params["p1"]}")')]
                self.description = [Column("column_name"), Column("data_type")]
                return self
            return super().execute(sql)

    class PreviewPostgres(FakePostgres):
        """Локальная адаптация двойника к настоящим PgConnection/PgCursor."""

        def cursor(self):
            return PreviewCursor(self)

        def query(self, sql):
            rows, description = super().query(
                re.sub(r"\bfrom\b", "FROM", sql, flags=re.IGNORECASE))
            return rows, [Column(column[0]) for column in description]

    remote_path = tmp_path / "remote.db"
    shutil.copy(db_path, remote_path)
    con = store.connect(remote_path)
    con.execute("UPDATE players SET nick = 'Серверный ник' WHERE id = (SELECT min(id) FROM players)")
    con.commit()
    con.close()
    remote = PreviewPostgres(remote_path)
    pg_url = "postgresql://test"
    missing_local = tmp_path / "not-present.db"
    connect = Mock(wraps=store.connect)
    driver_connect = Mock(return_value=remote)
    read_snapshot = Mock(wraps=api.transactions.read_snapshot)
    source_close = Mock(wraps=remote.close)
    pull = Mock(side_effect=AssertionError("Предпросмотр не должен вызывать sync.pull"))
    monkeypatch.setattr(store, "DB_PATH", missing_local)
    monkeypatch.setattr(store, "connect", connect)
    monkeypatch.setattr(sync.psycopg, "connect", driver_connect)
    monkeypatch.setattr(api.transactions, "read_snapshot", read_snapshot)
    monkeypatch.setattr(remote, "close", source_close)
    monkeypatch.setattr(sync, "pull", pull)
    before = contents(db_path)
    server_before = contents(remote_path)
    assert not missing_local.exists()
    with api._preview_db(pg_url) as clone:
        assert clone.is_file()
        assert contents(clone) == server_before
        assert contents(clone) != before
    source_calls = [attempt for attempt in connect.call_args_list
                    if attempt.args and store.is_pg(attempt.args[0])]
    assert source_calls == [call(pg_url)]
    driver_connect.assert_called_once_with(pg_url)
    read_snapshot.assert_called_once()
    source = read_snapshot.call_args.args[0]
    assert isinstance(source, pg.PgConnection)
    assert source._raw is remote
    snapshot_sql = "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"
    assert remote.statements[0] == snapshot_sql
    assert [sql for sql in remote.statements
            if sql.startswith(("SET TRANSACTION", "BEGIN"))] == [snapshot_sql]
    assert remote.rollbacks == 1
    source_close.assert_called_once_with()
    assert remote.closed
    pull.assert_not_called()
    assert contents(remote_path) == server_before
    assert contents(db_path) == before
    assert not clone.exists()
    assert not clone.parent.exists()
    assert not missing_local.exists()


def test_pull_cli_dispatches(monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(sync, "pull", lambda *args: calls.append(args))
    sync.main(["pull", "--sqlite", "local.db", "--url", "postgresql://test"])
    assert calls == [("local.db", "postgresql://test")]


def test_status_accepts_same_content_with_different_pg_row_order(db_path, monkeypatch, capsys):
    remote = FakePostgres(db_path)
    monkeypatch.setattr(sync.psycopg, "connect", lambda _: remote)
    assert sync.status(db_path, "postgresql://test") == 0
    output = capsys.readouterr().out
    assert "справочно" in output
    assert "DIFF" not in output
    assert "SQLite SHA-256:" in output
    assert remote.statements[0] == "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"
    assert remote.closed


def test_status_detects_changed_score_with_identical_row_counts(db_path, tmp_path, monkeypatch, capsys):
    path = tmp_path / "score.db"
    shutil.copy(db_path, path)
    con = store.connect(path)
    con.execute("UPDATE match_sides SET score = score + 1 WHERE id = "
                "(SELECT min(id) FROM match_sides WHERE score IS NOT NULL)")
    con.commit()
    con.close()
    assert {table: len(rows) for table, rows in contents(db_path).items()} == {
        table: len(rows) for table, rows in contents(path).items()}
    monkeypatch.setattr(sync.psycopg, "connect", lambda _: FakePostgres(path))
    assert sync.status(db_path, "postgresql://test") == 1
    output = capsys.readouterr().out
    assert re.search(r"^match_sides\s+(\d+)\s+\1\s+DIFF$", output, re.MULTILINE)
    assert re.search(r"^matches\s+(\d+)\s+\1\s+OK$", output, re.MULTILINE)


@pytest.mark.parametrize("ddl,table", [
    ("DROP TABLE wiki_revisions", "wiki_revisions"),
    ("CREATE TABLE extra_data(id INTEGER)", "extra_data"),
])
def test_status_detects_missing_or_extra_table(db_path, tmp_path, monkeypatch, capsys, ddl, table):
    path = tmp_path / "schema.db"
    shutil.copy(db_path, path)
    con = store.connect(path)
    con.execute(ddl)
    con.close()
    monkeypatch.setattr(sync.psycopg, "connect", lambda _: FakePostgres(path))
    assert sync.status(db_path, "postgresql://test") == 1
    assert re.search(rf"^{table}\s+.*DIFF$", capsys.readouterr().out, re.MULTILINE)


@pytest.mark.parametrize("failure", ["connect", "read"])
def test_status_propagates_unavailable_pg_and_closes_local(db_path, monkeypatch, failure):
    opened = []
    connect = store.connect

    def local(path):
        con = connect(path)
        opened.append(con)
        return con

    def remote(_):
        if failure == "connect":
            raise sync.psycopg.OperationalError("Postgres недоступен")
        return FakePostgres(db_path, fail_table="match_sides")

    monkeypatch.setattr(sync.store, "connect", local)
    monkeypatch.setattr(sync.psycopg, "connect", remote)
    with pytest.raises((sync.psycopg.OperationalError, RuntimeError)):
        sync.status(db_path, "postgresql://test")
    assert len(opened) == 1
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        opened[0].execute("SELECT 1")


def test_status_does_not_create_missing_local_database(tmp_path, monkeypatch):
    path = tmp_path / "missing.db"

    def forbidden(_):
        pytest.fail("При отсутствующей SQLite подключаться к PG нельзя")

    monkeypatch.setattr(sync.psycopg, "connect", forbidden)
    with pytest.raises(FileNotFoundError):
        sync.status(path, "postgresql://test")
    assert not path.exists()


def test_status_cli_propagates_content_difference(monkeypatch):
    calls = []
    monkeypatch.setattr(sync, "status", lambda *args: calls.append(args) or 1)
    with pytest.raises(SystemExit) as error:
        sync.main(["status", "--sqlite", "local.db", "--url", "postgresql://test"])
    assert error.value.code == 1
    assert calls == [("local.db", "postgresql://test")]

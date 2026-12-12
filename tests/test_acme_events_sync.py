"""Optional ACME-журнал переносится целиком; строгие canonical-проверки сохраняются."""

import re
import sqlite3
from collections import namedtuple
from contextlib import closing

import pytest

from db import acme_events, api, pg, store, sync, validate
from db.content_fingerprint import database_fingerprint
from portal import release

TABLE = "acme_editor_events"
COLUMNS = ("kind", "item_key", "version", "source_version", "value_json", "reason", "editor", "saved_at")
EVENTS = [
    ("nickname", "Ник", 1, "исходник-1", '{"player_id":1,"slug":"nick"}',
     "Протокол, строка 1\nПодтверждение", "Лоровед", "2026-12-01T13:44:59.207235+00:00"),
    ("nickname", "Ник", 2, "исходник-2", '{"player_id":2,"slug":"nick-2"}',
     "Повторное решение", "Другой редактор", "2026-12-02T13:44:59.207235+00:00"),
    ("nickname", "ник", 1, "исходник-3", ' { "player_id": 1, "slug": "nick" } ',
     "Отдельное написание", "Лоровед", "2026-12-01T13:44:59.207235+00:00"),
]
Column = namedtuple("Column", "name")


def create_database(path):
    """Только синтетическая canonical-база; рабочий файл и сервер не нужны."""
    with closing(store.connect(path)) as con:
        con.executescript((sync.ROOT / "db/schema.sql").read_text(encoding="utf-8"))
        con.execute("INSERT INTO players(id,slug,nick) VALUES (1,'nick','Ник')")
        con.commit()
    return path


def journal_rows(path):
    with closing(store.connect(path)) as con:
        return con.execute(f'SELECT * FROM "{TABLE}" ORDER BY kind,item_key,version').fetchall()


def add_journal(path, rows=EVENTS):
    """Синтетический DDL теста; production PK этим не предполагается."""
    with closing(store.connect(path)) as con:
        con.execute(f'''CREATE TABLE "{TABLE}" (
            kind TEXT NOT NULL CHECK (kind IN ('nickname','tournament','match')),
            item_key TEXT NOT NULL, version INTEGER NOT NULL CHECK (version > 0),
            source_version TEXT NOT NULL, value_json TEXT NOT NULL, reason TEXT NOT NULL,
            editor TEXT NOT NULL, saved_at TEXT NOT NULL, PRIMARY KEY (kind,item_key,version))''')
        con.executemany(f'INSERT INTO "{TABLE}" VALUES (?,?,?,?,?,?,?,?)', rows)
        con.commit()


def fingerprint(path):
    with closing(store.connect(path)) as con:
        return database_fingerprint(con)


class RemoteCursor:
    """Локальный DB-API двойник: каталог PG и SELECT над SQLite, без сети."""

    def __init__(self, remote):
        self.remote = remote
        self.rows = []
        self.description = None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def execute(self, statement, params=()):
        self.remote.statements.append(statement)
        if statement.startswith("SET TRANSACTION"):
            self.remote.con.execute("BEGIN")
            self.rows, self.description = [], None
            return self
        if "information_schema.columns" in statement:
            if self.remote.catalog_error:
                raise RuntimeError("Нет доступа к каталогу")
            tables = [row[0] for row in self.remote.con.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
            if params:
                values = list(params.values()) if isinstance(params, dict) else params
                tables = [table for table in tables if table in values]
            if "is_nullable" in statement:
                self.rows = [(row[1], row[2].lower(), "NO" if row[3] else "YES", row[4], None)
                             for row in self.remote.con.execute(f'PRAGMA table_info("{TABLE}")')]
                names = ("column_name", "data_type", "is_nullable", "column_default", "collation_name")
            elif "c.table_name" in statement:
                self.rows = [(table, row[1], row[2].lower()) for table in tables
                             for row in self.remote.con.execute(f'PRAGMA table_info("{table}")')]
                names = ("table_name", "column_name", "data_type")
            else:
                self.rows = [(row[1], row[2].lower()) for row in self.remote.con.execute(
                    f'PRAGMA table_info("{TABLE}")')]
                names = ("column_name", "data_type")
            self.description = [Column(name) for name in names]
            return self
        if "information_schema.tables" in statement:
            self.rows = self.remote.con.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall()
            self.description = [Column("table_name")]
            return self
        if self.remote.fail_table and f'FROM "{self.remote.fail_table}"' in statement:
            raise RuntimeError("Обрыв чтения событий")
        cursor = self.remote.con.execute(statement, params)
        self.rows = cursor.fetchall()
        self.description = [Column(item[0]) for item in cursor.description] if cursor.description else None
        return self

    def fetchall(self):
        return self.rows

    def close(self):
        pass


class Remote:
    """Read-only источник для pull и настоящего PgConnection предпросмотра."""

    def __init__(self, path, *, fail_table=None, catalog_error=False):
        self.con = store.connect(path)
        self.con.execute("PRAGMA query_only=ON")
        self.fail_table = fail_table
        self.catalog_error = catalog_error
        self.statements = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def cursor(self):
        return RemoteCursor(self)

    def rollback(self):
        self.con.rollback()

    def close(self):
        self.con.close()


class DestinationCursor(RemoteCursor):
    """Запись PG full-snapshot проверяется на отдельном локальном SQLite-файле."""

    def execute(self, statement, params=()):
        if "information_schema." in statement:
            return super().execute(statement, params)
        self.remote.statements.append(statement)
        if statement.startswith("ALTER TABLE") or statement.lstrip().startswith(("ALTER TABLE", "SELECT setval")):
            return self
        if statement.startswith("TRUNCATE TABLE"):
            self.remote.con.execute("BEGIN")
            for table in re.findall(r'"(\w+)"', statement):
                self.remote.con.execute(f'DELETE FROM "{table}"')
            return self
        raise AssertionError(statement)

    def executemany(self, statement, rows):
        if self.remote.fail_table and f'"{self.remote.fail_table}"' in statement:
            raise RuntimeError("Обрыв записи событий")
        self.remote.con.executemany(statement.replace("%s", "?"), rows)


class Destination(Remote):
    """Тестовый commit/rollback; отсутствие записи до проверки схемы видно в statements."""

    def __init__(self, path, *, fail_table=None):
        super().__init__(path, fail_table=fail_table)
        self.con.execute("PRAGMA query_only=OFF")
        self.con.execute("PRAGMA foreign_keys=OFF")
        self.commits = 0

    def cursor(self):
        return DestinationCursor(self)

    def commit(self):
        self.commits += 1
        self.con.commit()

    def __exit__(self, exc_type, *args):
        if exc_type is not None:
            self.con.rollback()
        self.close()


def test_build_backup_preserves_optional_journal_with_no_id(tmp_path):
    """Backup сохраняет неизвестные ограничения/повторы, не реконструируя серверный DDL."""
    source = create_database(tmp_path / "source.db")
    # Произвольная схема проверяет сам backup API; это не предполагаемый production DDL.
    with closing(store.connect(source)) as con:
        con.execute(f'CREATE TABLE "{TABLE}" (' + ", ".join(
            f'"{column}" {"INTEGER" if column == "version" else "TEXT"}' for column in COLUMNS) + ")")
        con.executemany(f'INSERT INTO "{TABLE}" VALUES (?,?,?,?,?,?,?,?)', [*EVENTS, EVENTS[0]])
        con.commit()
    before = fingerprint(source)
    target = tmp_path / "build-snapshot.db"
    release.snapshot_database(source, target)
    assert fingerprint(target) == before
    assert journal_rows(target) == journal_rows(source)
    assert fingerprint(source) == before


def test_canonical_registry_and_lock_remain_nineteen_tables(tmp_path):
    from db import transactions

    source = create_database(tmp_path / "canonical.db")
    assert set(fingerprint(source)["tables"]) == set(sync.TABLES_ORDER) == set(transactions.LOCK_TABLES)
    assert len(sync.TABLES_ORDER) == 19
    assert TABLE not in sync.IDENTITY_TABLES


@pytest.mark.parametrize("source_state", ["absent", "empty", "versions"])
@pytest.mark.parametrize("destination_has_journal", [False, True])
@pytest.mark.parametrize("transport", ["sqlite", "postgres", "pull"])
def test_optional_transfer_preserves_all_versions_and_source(tmp_path, monkeypatch,
                                                            source_state, destination_has_journal, transport):
    source = create_database(tmp_path / "source.db")
    target = create_database(tmp_path / "target.db")
    if source_state != "absent":
        add_journal(source, EVENTS if source_state == "versions" else [])
    if destination_has_journal:
        add_journal(target, [EVENTS[0]])
    before = fingerprint(source)
    if transport == "pull":
        remote = Remote(source)
        monkeypatch.setattr(sync.psycopg, "connect", lambda _: remote)
        sync.pull(target, "postgresql://synthetic")
        assert remote.statements[0] == "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"
    elif transport == "postgres":
        with Remote(source) as raw:
            api._copy_connection(pg.PgConnection(raw), target)
    else:
        with closing(store.connect(source)) as con:
            api._copy_connection(con, target)
    result = fingerprint(target)
    for table in sync.TABLES_ORDER:
        assert result["tables"][table] == before["tables"][table]
    if source_state == "absent":
        assert result["tables"].get(TABLE, {"rows": 0})["rows"] == 0
        with closing(store.connect(target)) as con:
            assert acme_events.read(con) == []
    else:
        assert result == before
        assert journal_rows(target) == journal_rows(source)
        with closing(store.connect(target)) as con:
            assert [tuple(row.values()) for row in acme_events.read(con)] == journal_rows(source)
            assert [row[1] for row in con.execute(f'PRAGMA table_info("{TABLE}")') if row[5]] == [
                "kind", "item_key", "version"]
            with pytest.raises(sqlite3.IntegrityError):
                con.execute(f'INSERT INTO "{TABLE}" VALUES (?,?,?,?,?,?,?,?)', EVENTS[0])
                con.execute(f'INSERT INTO "{TABLE}" VALUES (?,?,?,?,?,?,?,?)', EVENTS[0])
    assert fingerprint(source) == before


@pytest.mark.parametrize("damage", ["missing_canonical", "extra", "extra_column", "wrong_type",
                                   "read", "catalog", "invalid_kind", "invalid_version"])
@pytest.mark.parametrize("destination_has_journal", [False, True])
def test_pull_errors_roll_back_every_table_and_optional_ddl(tmp_path, monkeypatch, damage,
                                                          destination_has_journal):
    source = create_database(tmp_path / "source.db")
    target = create_database(tmp_path / "target.db")
    add_journal(source)
    if destination_has_journal:
        add_journal(target, [EVENTS[0]])
    with closing(store.connect(source)) as con:
        con.execute("UPDATE players SET nick='Серверный ник'")
        if damage == "missing_canonical":
            con.execute("DROP TABLE standings")
        elif damage == "extra":
            con.execute("CREATE TABLE unknown_extra(value TEXT)")
        elif damage == "extra_column":
            con.execute(f'ALTER TABLE "{TABLE}" ADD COLUMN unknown TEXT')
        elif damage == "wrong_type":
            con.execute(f'ALTER TABLE "{TABLE}" RENAME COLUMN version TO previous_version')
            con.execute(f'ALTER TABLE "{TABLE}" ADD COLUMN version TEXT')
        elif damage in {"invalid_kind", "invalid_version"}:
            con.execute("PRAGMA ignore_check_constraints=ON")
            column, value = ("kind", "unknown") if damage == "invalid_kind" else ("version", 0)
            con.execute(f'UPDATE "{TABLE}" SET "{column}"=? WHERE item_key=? AND version=1', (value, "ник"))
        con.commit()
    before = fingerprint(target)
    source_before = fingerprint(source)
    remote = Remote(source, fail_table=TABLE if damage == "read" else None,
                    catalog_error=damage == "catalog")
    monkeypatch.setattr(sync.psycopg, "connect", lambda _: remote)
    with pytest.raises((RuntimeError, ValueError, sqlite3.IntegrityError)):
        sync.pull(target, "postgresql://synthetic")
    assert fingerprint(target) == before
    assert fingerprint(source) == source_before


def test_copy_sees_uncommitted_events_without_committing_source(tmp_path):
    source = create_database(tmp_path / "source.db")
    add_journal(source, [EVENTS[0]])
    before = fingerprint(source)
    with closing(store.connect(source)) as con:
        con.execute(f'INSERT INTO "{TABLE}" VALUES (?,?,?,?,?,?,?,?)', EVENTS[1])
        target = tmp_path / "preview.db"
        api._copy_connection(con, target)
        assert len(journal_rows(target)) == 2
        assert con.in_transaction
        assert fingerprint(source) == before
        con.rollback()
    assert fingerprint(source) == before


def test_validator_after_pull_keeps_full_canonical_fixture(db_path, tmp_path, monkeypatch):
    """Валидатор и полный fingerprint соседних срезов относятся к новой копии."""
    import shutil

    source = tmp_path / "remote.db"
    shutil.copyfile(db_path, source)
    add_journal(source)
    before = fingerprint(source)
    monkeypatch.setattr(sync.psycopg, "connect", lambda _: Remote(source))
    sync.pull(db_path, "postgresql://synthetic")
    assert fingerprint(db_path) == before
    assert validate.run(db_path) == 0
    with closing(store.connect(db_path)) as con:
        assert con.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert con.execute("PRAGMA foreign_key_check").fetchall() == []


@pytest.mark.parametrize("failure", [False, True])
def test_push_copies_optional_versions_or_rolls_back_with_canonical(tmp_path, monkeypatch, failure):
    source = create_database(tmp_path / "local.db")
    target = create_database(tmp_path / "remote.db")
    add_journal(source)
    add_journal(target, [EVENTS[0]])
    source_before, before = fingerprint(source), fingerprint(target)
    remote = Destination(target, fail_table=TABLE if failure else None)
    monkeypatch.setattr(sync.psycopg, "connect", lambda _: remote)
    if failure:
        with pytest.raises(RuntimeError, match="Обрыв записи"):
            sync.push(source, "postgresql://synthetic")
        assert fingerprint(target) == before
        assert remote.commits == 0
    else:
        sync.push(source, "postgresql://synthetic")
        assert fingerprint(target) == source_before
        assert remote.commits == 1
        assert any(TABLE in sql for sql in remote.statements if sql.startswith("TRUNCATE TABLE"))
        assert not any(TABLE in sql for sql in remote.statements if "setval" in sql)
    assert fingerprint(source) == source_before


@pytest.mark.parametrize("side", ["source", "destination"])
def test_push_refuses_optional_presence_mismatch_before_clearing_anything(tmp_path, monkeypatch, side):
    source = create_database(tmp_path / "local.db")
    target = create_database(tmp_path / "remote.db")
    add_journal(source if side == "source" else target)
    before, source_before = fingerprint(target), fingerprint(source)
    remote = Destination(target)
    monkeypatch.setattr(sync.psycopg, "connect", lambda _: remote)
    with pytest.raises(ValueError, match="до очистки"):
        sync.push(source, "postgresql://synthetic")
    assert not any(sql.startswith(("ALTER TABLE", "TRUNCATE")) for sql in remote.statements)
    assert fingerprint(target) == before
    assert fingerprint(source) == source_before


def test_status_keeps_optional_absent_and_empty_different(tmp_path, monkeypatch, capsys):
    from test_content_fingerprint import FakePostgres

    source = create_database(tmp_path / "local.db")
    target = create_database(tmp_path / "remote.db")
    add_journal(target, [])
    monkeypatch.setattr(sync.psycopg, "connect", lambda _: FakePostgres(target))
    assert sync.status(source, "postgresql://synthetic") == 1
    assert re.search(r"^acme_editor_events\s+—\s+0\s+DIFF$", capsys.readouterr().out, re.M)


def test_confirmed_optional_schema_keeps_primary_key_not_null_and_checks(tmp_path):
    path = tmp_path / "journal.db"
    with closing(store.connect(path)) as con:
        acme_events.ensure_schema(con)
        info = con.execute(f'PRAGMA table_info("{TABLE}")').fetchall()
        assert [row[1] for row in info] == list(COLUMNS)
        assert all(row[3] == 1 and row[4] is None for row in info)
        assert [(row[1], row[5]) for row in info if row[5]] == [("kind", 1), ("item_key", 2), ("version", 3)]
        for kind in ("nickname", "tournament", "match"):
            row = (kind, *EVENTS[0][1:])
            con.execute(f'INSERT INTO "{TABLE}" VALUES (?,?,?,?,?,?,?,?)', row)
        for index, value in [(0, "unknown"), (2, 0), (2, -1), *[(index, None) for index in range(8)]]:
            row = list(EVENTS[0])
            row[1] = "Другая подпись"
            row[index] = value
            with pytest.raises(sqlite3.IntegrityError):
                con.execute(f'INSERT INTO "{TABLE}" VALUES (?,?,?,?,?,?,?,?)', row)


@pytest.mark.parametrize("ddl_fragment", [
    ("PRIMARY KEY (kind,item_key,version)", "PRIMARY KEY (kind,item_key)"),
    ("CHECK (version > 0)", ""),
    ("reason TEXT NOT NULL", "reason TEXT"),
    ("reason TEXT NOT NULL", "reason TEXT NOT NULL DEFAULT ''"),
])
def test_copy_refuses_incompatible_existing_optional_constraints(tmp_path, ddl_fragment):
    source = create_database(tmp_path / "source.db")
    target = create_database(tmp_path / "target.db")
    add_journal(source)
    old, new = ddl_fragment
    ddl = acme_events.DDL.replace("kind, item_key, version", "kind,item_key,version")
    assert old in ddl
    with closing(store.connect(target)) as con:
        con.execute(ddl.replace(old, new))
        con.commit()
    before = fingerprint(target)
    with closing(store.connect(source)) as con, pytest.raises(ValueError, match="Несовместимые"):
        api._copy_connection(con, target)
    assert fingerprint(target) == before


@pytest.mark.parametrize("failure", ["catalog", "read"])
def test_optional_read_propagates_errors_and_never_writes(tmp_path, failure):
    source = create_database(tmp_path / "source.db")
    add_journal(source)
    before = fingerprint(source)
    with Remote(source, catalog_error=failure == "catalog", fail_table=TABLE if failure == "read" else None) as raw:
        with pytest.raises(RuntimeError):
            acme_events.read(pg.PgConnection(raw))
        assert not any(sql.startswith(("CREATE", "DELETE", "INSERT", "ALTER", "TRUNCATE")) for sql in raw.statements)
    assert fingerprint(source) == before


def test_api_preview_preserves_journal_at_each_recalculation(db_path, monkeypatch):
    """Настоящий API preview считает оба payload по копиям с теми же событиями."""
    add_journal(db_path)
    before = fingerprint(db_path)
    original = api.snapshot
    captured = []

    def snapshot(path):
        with closing(store.connect(path)) as con:
            captured.append(acme_events.read(con))
        return original(path)

    monkeypatch.setattr(api, "snapshot", snapshot)
    with closing(store.connect(db_path)) as con:
        mid = con.execute("SELECT id FROM matches WHERE status='played' AND hidden_by IS NULL LIMIT 1").fetchone()[0]
        events = acme_events.read(con)
    result = api.mutate("set-provenance", {"match_id": mid, "source_text": "Проверка предпросмотра"},
                        "Лоровед", persist=False, db_path=db_path)
    assert result["persisted"] is False
    assert len(captured) == 2 and all(rows == events for rows in captured)
    assert fingerprint(db_path) == before

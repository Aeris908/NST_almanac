"""Независимые проверки R2: ACME после правок и переносимые отпечатки без сети."""

import copy
import re
import sqlite3
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from psycopg.pq import TransactionStatus

from db import edit, pg, store, sync
from db.acme import acme_from_db
from db.content_fingerprint import database_fingerprint
from portal.acme_archive import build_archive, effective_scores
from portal.acme_stats import build_statistics

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def independent_acme(tmp_path):
    """Задать неполный состав непосредственно схемой, без импортёра и рабочей БД."""
    path = tmp_path / "independent.db"
    with closing(sqlite3.connect(path)) as con:
        con.executescript((ROOT / "db/schema.sql").read_text(encoding="utf-8"))
        con.executescript("""
            INSERT INTO disciplines VALUES (1,'soccer','Футбол'),(2,'basketball','Баскетбол');
            INSERT INTO tournaments(id,discipline_id,season,kind,name)
                VALUES (1,2,'Season 1','league','Независимый ACME');
            INSERT INTO stages VALUES (1,1,'Регулярный сезон',0);
            INSERT INTO players(id,slug,nick) VALUES (1,'known','Known'),(2,'other','Other');
            INSERT INTO matches(id,tournament_id,stage_id,source,source_ref,source_locator,
                                source_page,source_text,note,order_in_source)
                VALUES (11,1,1,'acme_basketball','independent:1','topic#post1',
                        'topic','Исходный протокол','80:80 (1:9 ОТ)',1);
            INSERT INTO match_sides(id,match_id,side_index,score,outcome,label)
                VALUES (21,11,0,70,'loss','Unknown first & Known'),
                       (22,11,1,90,'win','Other & Unknown last');
            INSERT INTO side_players(side_id,player_id,seat_index) VALUES (21,1,0),(22,2,0);
            INSERT INTO match_links(match_id,kind,url)
                VALUES (11,'wiki','https://example.invalid/old');
        """)
    metadata = {"version": 1, "matches": [{
        "ref": "independent:1", "tournament": "Независимый ACME", "season": "Season 1",
        "kind": "league", "stage": "Регулярный сезон", "format": "2x2",
        "sides": [["Unknown first", "Known"], ["Other", "Unknown last"]],
        "scores": [70, 90], "phase": "regular", "technical": False,
        "note": "80:80 (1:9 ОТ)", "overtime_score": [1, 9],
        "source_text": "Исходный протокол", "source_page": "topic",
        "source_locator": "topic#post1", "links": [["wiki", "https://example.invalid/old"]],
    }], "standings": []}
    return path, metadata


def test_independent_partial_and_shifted_names_survive_score_phase_and_source_edits(independent_acme):
    from build_acme_basketball_page import load_data

    path, metadata = independent_acme
    original = copy.deepcopy(metadata)
    with closing(edit.connect(path)) as con:
        edit.set_phase(con, 11, "независимый тест", phase="overtime")
        edit.set_score(con, 11, 25, 25, "независимый тест")
        edit.set_source(con, 11, "независимый тест", links=[["wiki", "https://example.invalid/new"]])
    current = load_data(path, metadata)
    row = current["matches"][0]
    assert row["sides"] == original["matches"][0]["sides"]
    assert row["scores_final"] is True
    assert effective_scores(row) == (25, 25)
    assert row["phase"] == "overtime"
    assert row["links"] == [["wiki", "https://example.invalid/new"]]
    assert row["source_text"] == "Исходный протокол"
    assert build_statistics(current)["summary"]["total_points"] == 50
    assert {p["player"] for p in build_archive(current)["players"]} == {
        "Unknown first", "Known", "Other", "Unknown last",
    }
    assert metadata == original


def test_independent_editor_can_remove_unknowns_without_changing_known_players(independent_acme):
    """Равенство неполного JOIN и нового ввода ещё не означает отсутствие правки."""
    path, metadata = independent_acme
    with closing(edit.connect(path)) as con:
        edit.set_players(con, 11, ["Known", "Other"], "независимый тест")
    row = acme_from_db(path, metadata)["matches"][0]
    assert row["sides"] == [["Known"], ["Other"]]
    assert row["format"] == "1x1"


@pytest.mark.parametrize("unknown_only", [False, True])
def test_independent_grouped_undo_keeps_unknowns_when_an_earlier_score_edit_remains(
    independent_acme, unknown_only,
):
    """Откат состава не должен забывать неизвестных из полной исходной подписи."""
    path, metadata = independent_acme
    if unknown_only:
        with closing(sqlite3.connect(path)) as con:
            con.execute("DELETE FROM side_players WHERE side_id=21")
            con.execute("UPDATE match_sides SET label='Only unknown' WHERE id=21")
            con.commit()
        metadata["matches"][0]["sides"][0] = ["Only unknown"]
    with closing(edit.connect(path)) as con:
        edit.set_score(con, 11, 71, 90, "независимый тест")
        operation = edit.set_players(con, 11, ["Other", "Known"], "независимый тест")
        edit.undo(con, "op:" + operation["op"])
    row = acme_from_db(path, metadata)["matches"][0]
    assert row["scores"] == [71, 90]
    assert row["sides"] == metadata["matches"][0]["sides"]


@pytest.mark.parametrize("field,value,visible", [
    ("status", "void", False), ("status", "scheduled", False),
    ("hidden_by", 11, False), ("duplicate_of", 11, True),
])
def test_independent_public_filter_and_provenance(independent_acme, field, value, visible):
    path, metadata = independent_acme
    with closing(sqlite3.connect(path)) as con:
        con.execute(f"UPDATE matches SET {field}=? WHERE id=11", (value,))
        con.commit()
    data = acme_from_db(path, metadata)
    assert len(data["matches"]) == int(visible)
    if visible:
        row = data["matches"][0]
        assert (row["source"], row["source_ref"], row["ref"]) == (
            "acme_basketball", "independent:1", "independent:1",
        )
    else:
        assert data["parity"]["missing_keys"] == [
            {"source": "acme_basketball", "source_ref": "independent:1"},
        ]


def test_independent_distinct_source_keys_cannot_collide_after_ref_prefixing(independent_acme):
    path, metadata = independent_acme
    with closing(sqlite3.connect(path)) as con:
        for match_id, source, ref in (
            (12, "editor", "independent:1"),
            (13, "acme_basketball", "editor:independent:1"),
        ):
            con.execute("""INSERT INTO matches(id,tournament_id,stage_id,source,source_ref)
                           VALUES (?,1,1,?,?)""", (match_id, source, ref))
            con.execute("""INSERT INTO match_sides(match_id,side_index,score,outcome,label)
                           SELECT ?,side_index,score,outcome,label FROM match_sides WHERE match_id=11""",
                        (match_id,))
        con.commit()
    rows = acme_from_db(path, metadata)["matches"]
    assert len(rows) == len({(row["source"], row["source_ref"]) for row in rows}) == 3
    assert len({row["ref"] for row in rows}) == len(rows)


def test_independent_acme_reader_observes_one_atomic_database_state(independent_acme, monkeypatch):
    """Одна фиксация между SELECT не должна смешать старую фазу с новым счётом."""
    path, metadata = independent_acme
    writer = sqlite3.connect(path)
    writer.execute("PRAGMA journal_mode=WAL")
    reader = sqlite3.connect(path)
    reader.execute("PRAGMA query_only=ON")
    fired = []

    def commit_between_queries(sql):
        if "from match_sides s join matches m" in sql.lower() and not fired:
            fired.append(True)
            with writer:
                writer.execute("UPDATE matches SET phase='overtime' WHERE id=11")
                writer.execute("UPDATE match_sides SET score=score+10 WHERE match_id=11")

    reader.set_trace_callback(commit_between_queries)
    monkeypatch.setattr(store, "connect", lambda target: reader)
    try:
        row = acme_from_db(path, metadata)["matches"][0]
    finally:
        writer.close()
        reader.close()
    assert fired == [True]
    assert (row["phase"], row["scores"]) in [
        ("regular", [70, 90]), ("overtime", [80, 100]),
    ]


class IndependentPostgres:
    """Статический DB-API double: реальные PG-типы, но ни сервера, ни сети."""

    def __init__(self, schema, rows):
        self.schema, self.rows = schema, rows
        self.info = SimpleNamespace(transaction_status=TransactionStatus.IDLE)
        self.autocommit = True
        self.statements = []
        self.rollbacks = 0
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.closed = True

    def cursor(self):
        connection = self

        class Cursor:
            description = None

            def execute(self, sql):
                connection.statements.append(sql)
                if sql.startswith("BEGIN ISOLATION"):
                    connection.info.transaction_status = TransactionStatus.INTRANS
                    self.rows = []
                    return
                if "information_schema.columns" in sql:
                    self.description = [("table_name",), ("column_name",), ("data_type",)]
                    self.rows = [(table, column, kind) for table, columns in connection.schema.items()
                                 for column, kind in reversed(list(columns.items()))]
                    return
                table = re.search(r'FROM "([^"]+)"', sql)[1]
                columns = sorted(connection.schema[table])
                for column, kind in connection.schema[table].items():
                    if kind == "jsonb":
                        assert f'"{column}"::text AS "{column}"' in sql
                self.description = [(column,) for column in columns]
                self.rows = [{column: row[column] for column in columns}
                             for row in reversed(connection.rows[table])]

            def fetchall(self):
                return self.rows

            def close(self):
                pass

        return Cursor()

    def rollback(self):
        self.rollbacks += 1
        self.info.transaction_status = TransactionStatus.IDLE


@pytest.mark.parametrize("wrapped", [False, True])
def test_independent_cross_engine_normalization_is_exact_and_typed(wrapped):
    with closing(sqlite3.connect(":memory:")) as con:
        con.executescript("""
            CREATE TABLE incoming(payload TEXT, fetched_at TEXT, id INTEGER);
            INSERT INTO incoming VALUES
                ('{"n":12345678901234567890123456789.2,"v":[true,null,"  ё  "]}',
                 '2026-12-09 10:11:12.123456',1),
                ('null',NULL,2),(NULL,NULL,3);
            CREATE TABLE matches(played_on TEXT, id INTEGER);
            INSERT INTO matches VALUES ('2026-12-09',1152921504606847013);
            CREATE TABLE facts(data BLOB, flag INTEGER, amount NUMERIC, label TEXT);
            INSERT INTO facts VALUES (x'00feff',1,1.25,'  01  ');
        """)
        local = database_fingerprint(con)
    schema = {
        "incoming": {"id": "bigint", "payload": "jsonb", "fetched_at": "timestamp with time zone"},
        "matches": {"id": "bigint", "played_on": "date"},
        "facts": {"label": "character varying", "flag": "boolean", "data": "bytea", "amount": "numeric"},
    }
    rows = {
        "incoming": [
            {"id": Decimal(1), "payload": '{"v":[true,null,"  ё  "],"n":12345678901234567890123456789.20}',
             "fetched_at": datetime(2026, 12, 9, 13, 11, 12, 123456, timezone(timedelta(hours=3)))},
            {"id": Decimal(2), "payload": "null", "fetched_at": None},
            {"id": Decimal(3), "payload": None, "fetched_at": None},
        ],
        "matches": [{"id": Decimal(1152921504606847013), "played_on": date(2026, 12, 9)}],
        "facts": [{"flag": True, "data": memoryview(b"\x00\xfe\xff"),
                   "amount": Decimal("1.2500"), "label": "  01  "}],
    }
    remote = IndependentPostgres(schema, rows)
    assert database_fingerprint(pg.PgConnection(remote) if wrapped else remote) == local
    assert remote.rollbacks == 1
    assert remote.info.transaction_status == TransactionStatus.IDLE
    rows["incoming"][0]["payload"] = '{"v":[1,null,"  ё  "],"n":12345678901234567890123456789.20}'
    assert database_fingerprint(remote)["sha256"] != local["sha256"]


@pytest.mark.parametrize("sql,table", [
    ("UPDATE match_sides SET score=score+1 WHERE id=21", "match_sides"),
    ("UPDATE matches SET phase='overtime' WHERE id=11", "matches"),
    ("UPDATE matches SET status='technical' WHERE id=11", "matches"),
    ("UPDATE matches SET source_ref='другой' WHERE id=11", "matches"),
    ("UPDATE match_sides SET label=label||' ' WHERE id=21", "match_sides"),
    ("UPDATE matches SET updated_at='2026-12-09 10:11:12.000001' WHERE id=11", "matches"),
])
def test_independent_sync_detects_content_changes_without_count_changes(
    independent_acme, monkeypatch, capsys, sql, table,
):
    path, _ = independent_acme
    with closing(sqlite3.connect(path)) as con:
        schema, rows = {}, {}
        for (name,) in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
            columns = [row[1:3] for row in con.execute(f'PRAGMA table_info("{name}")')]
            schema[name] = {column: declared.lower() for column, declared in columns}
            rows[name] = [dict(zip([column for column, _ in columns], row))
                          for row in con.execute(f'SELECT * FROM "{name}"')]
        remote = IndependentPostgres(schema, rows)
        monkeypatch.setattr(sync.psycopg, "connect", lambda dsn: remote)
        assert sync.status(path, "postgresql://independent.invalid/test") == 0
        capsys.readouterr()
        con.execute(sql)
        con.commit()
        assert sync.status(path, "postgresql://independent.invalid/test") == 1
        output = capsys.readouterr().out
        assert re.search(rf"^{table}\s+(\d+)\s+\1\s+DIFF$", output, re.MULTILINE)


@pytest.mark.parametrize("left,right", [
    ('{"a":true}', '{"a":1}'), ('null', None),
    ('[1,2]', '[2,1]'), ('{"v":0.10000000000000000001}', '{"v":0.10000000000000000002}'),
])
def test_independent_json_changes_are_not_hidden_by_normalization(left, right):
    with closing(sqlite3.connect(":memory:")) as con:
        con.execute("CREATE TABLE incoming(payload TEXT)")
        con.execute("INSERT INTO incoming VALUES (?)", (left,))
        before = database_fingerprint(con)
        con.execute("UPDATE incoming SET payload=?", (right,))
        after = database_fingerprint(con)
        assert before["tables"]["incoming"]["rows"] == after["tables"]["incoming"]["rows"] == 1
        assert before["sha256"] != after["sha256"]

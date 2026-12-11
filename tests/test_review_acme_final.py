"""Независимая финальная приёмка ACME: журнал составов, rollback и единый снимок."""

import json
import re
import sqlite3
from collections import namedtuple
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import pytest

from db import edit, pg, store
from db.acme import SOURCE, acme_from_db

ROOT = Path(__file__).resolve().parents[1]
STATE_TABLES = ("matches", "match_sides", "side_players", "players", "player_aliases",
                "match_links", "corrections", "standings", "standing_rows")
Column = namedtuple("Column", "name")


@pytest.fixture
def review_acme(tmp_path):
    """Срез задаётся только SQL: неподтверждённые имена не получают карточек."""
    path = tmp_path / "проверка состава.db"
    with closing(sqlite3.connect(path)) as con:
        con.executescript((ROOT / "db/schema.sql").read_text(encoding="utf-8"))
        con.executescript("""
            INSERT INTO disciplines VALUES (1,'soccer','Футбол'),(2,'basketball','Баскетбол');
            INSERT INTO tournaments(id,discipline_id,season,kind,name) VALUES
                (1,2,'Season 1','league','Независимый ACME'),
                (2,1,'Season 1','league','Независимый футбол');
            INSERT INTO stages VALUES (1,1,'Группа',0),(2,2,'Группа',0);
            INSERT INTO players(id,slug,nick) VALUES
                (1,'alpha','Alpha'),(2,'beta','Beta'),(3,'zeta','Zeta'),(4,'gamma','Gamma');
            INSERT INTO player_aliases(id,alias,player_id,source)
                VALUES (1,'Прежний Alpha',1,'независимый источник');
            INSERT INTO matches(id,tournament_id,stage_id,source,source_ref,source_locator,
                                source_page,source_text,note,order_in_source) VALUES
                (11,1,1,'acme_basketball','исходный:1','тема#1','тема','Старый протокол','70:90',1),
                (12,2,2,'проверка-футбола','футбол:1','тема#2','тема','Футбольный протокол','2:0',2);
            INSERT INTO match_sides(id,match_id,side_index,score,outcome,label) VALUES
                (21,11,0,70,'loss','Неизвестный слева & Прежний Alpha'),
                (22,11,1,90,'win','Beta & Неизвестный справа'),
                (23,12,0,2,'win','Alpha'),(24,12,1,0,'loss','Beta');
            INSERT INTO side_players(id,side_id,player_id,seat_index) VALUES
                (1,21,1,0),(2,22,2,0),(3,23,1,0),(4,24,2,0);
            INSERT INTO match_links(id,match_id,kind,url)
                VALUES (31,11,'wiki','https://example.invalid/старый-протокол');
            INSERT INTO standings(id,tournament_id,stage,source,source_ref,source_hash)
                VALUES (41,1,'Группа','acme_basketball','таблица:1','исходный-хеш');
            INSERT INTO standing_rows(id,standings_id,participant_key,participant_label,points)
                VALUES (51,41,'alpha','Прежний Alpha',4);
        """)
    return path


def state(con):
    """Полное состояние для отказов; id и часы не исключаются из атомарной проверки."""
    return {table: list(map(tuple, con.execute(f"select * from {table} order by id")))
            for table in STATE_TABLES}


def linked(con):
    """При одинаковых местах важен порядок связей, но не их пересоздаваемые id."""
    return list(map(tuple, con.execute(
        "select side_id,player_id,seat_index from side_players order by side_id,seat_index,id")))


def provenance(con):
    """Исходное написание, ключи, протоколы, алиасы и соседняя дисциплина неизменны."""
    return {
        "matches": list(map(tuple, con.execute(
            "select id,source,source_ref,source_text,source_page,source_locator,note from matches order by id"))),
        "labels": list(map(tuple, con.execute("select id,label from match_sides order by id"))),
        "aliases": list(map(tuple, con.execute("select * from player_aliases order by id"))),
        "people": list(map(tuple, con.execute("select * from players order by id"))),
        "links": list(map(tuple, con.execute("select * from match_links order by id"))),
        "soccer": list(map(tuple, con.execute("select * from matches where id=12"))),
    }


@pytest.mark.parametrize("what", ["op", "last"])
@pytest.mark.parametrize("caption", ["Неизвестный слева & Прежний Alpha", "Полностью неизвестный"])
def test_review_grouped_undo_preserves_prior_score_history_and_unknowns(review_acme, what, caption):
    with closing(edit.connect(review_acme)) as con:
        con.execute("update match_sides set label=? where id=21", (caption,))
        if caption == "Полностью неизвестный":
            con.execute("delete from side_players where side_id=21")
        con.commit()
        before, old_links = provenance(con), linked(con)
        original = acme_from_db(review_acme)
        score = edit.set_score(con, 11, 71, 90, "независимая проверка")
        score_rows = list(map(tuple, con.execute("select * from corrections order by id")))
        trace = []
        con.set_trace_callback(trace.append)
        saved = edit.set_players(con, 11, ["Beta", "Alpha"], "независимая проверка")
        fields = {row[1] for row in con.execute("pragma table_info(match_sides)")}
        assert "roster_links" not in fields
        entries = con.execute("select * from corrections where op=? order by id", (saved["op"],)).fetchall()
        assert {row["field"] for row in entries} == {"roster", "roster_links"}
        assert all(row["old_value"] is None for row in entries if row["field"] == "roster")
        assert [row["id"] for row in entries] == saved["journal"]
        snapshots = {row["row_id"]: json.loads(row["old_value"]) for row in entries
                     if row["field"] == "roster_links"}
        assert snapshots[21] == ([] if caption == "Полностью неизвестный" else [[1, 0]])
        assert saved["created"] == []
        restored = edit.undo(con, "op:" + saved["op"] if what == "op" else "last")
        assert {row["id"] for row in restored["entries"]} == set(saved["journal"])
        assert not any(re.search(r"update\s+\w+\s+set\s+roster_links\b", sql, re.IGNORECASE) for sql in trace)
        assert linked(con) == old_links
        assert provenance(con) == before
        assert list(map(tuple, con.execute("select * from corrections where op=? order by id",
                                         (score["op"],)))) == score_rows
        assert con.execute("select manual from matches where id=11").fetchone()[0] == 1
        assert {row[0] for row in con.execute("select op from corrections where reverted_at is null")} == {score["op"]}
        assert con.execute("select count(*) from corrections where op=? and reverted_at is not null",
                           (saved["op"],)).fetchone()[0] == len(saved["journal"])
    current = acme_from_db(review_acme)
    assert current["matches"][0]["sides"] == original["matches"][0]["sides"]
    assert current["matches"][0]["scores"] == [71, 90]
    assert current["parity"]["roster_coverage"] == original["parity"]["roster_coverage"]


@pytest.mark.parametrize("field", ["roster", "roster_links"])
def test_review_numeric_undo_is_partial_then_group_finishes_without_sql_pseudocolumn(review_acme, field):
    with closing(edit.connect(review_acme)) as con:
        old_links, before = linked(con), provenance(con)
        saved = edit.set_players(con, 11, ["Beta", "Alpha"], "независимая проверка")
        entry_id = con.execute("select id from corrections where op=? and row_id=21 and field=?",
                               (saved["op"], field)).fetchone()[0]
        undone = edit.undo(con, str(entry_id))
        assert [entry["id"] for entry in undone["entries"]] == [entry_id]
        assert con.execute("select count(*) from corrections where op=? and reverted_at is null",
                           (saved["op"],)).fetchone()[0] == len(saved["journal"]) - 1
        assert con.execute("select manual from matches where id=11").fetchone()[0] == 1
        assert con.execute("select roster from match_sides where id=22").fetchone()[0] == "Alpha"
        remaining = edit.undo(con, "op:" + saved["op"])
        assert {row["id"] for row in remaining["entries"]} == set(saved["journal"]) - {entry_id}
        assert linked(con) == old_links
        assert provenance(con) == before
        assert con.execute("select manual from matches where id=11").fetchone()[0] == 0


@pytest.mark.parametrize("caption", [None, ""])
def test_review_same_seat_order_survives_grouped_undo_without_label(review_acme, caption):
    with closing(edit.connect(review_acme)) as con:
        con.execute("update match_sides set label=? where id=21", (caption,))
        con.execute("delete from side_players where side_id=21")
        con.execute("insert into side_players(id,side_id,player_id,seat_index) values (101,21,3,7),(102,21,1,7)")
        con.commit()
        assert acme_from_db(review_acme)["matches"][0]["sides"][0] == ["Zeta", "Alpha"]
        before = linked(con)
        edit.set_score(con, 11, 71, 90, "независимая проверка")
        operation = edit.set_players(con, 11, ["Gamma", "Beta"], "независимая проверка")
        edit.undo(con, "op:" + operation["op"])
        assert linked(con) == before
    assert acme_from_db(review_acme)["matches"][0]["sides"][0] == ["Zeta", "Alpha"]


@pytest.mark.parametrize("source", [SOURCE, "editor"])
def test_review_unknown_removal_and_repeat_are_idempotent_for_acme_and_standings_only(review_acme, source):
    with closing(edit.connect(review_acme)) as con:
        con.execute("update matches set source=? where id=11", (source,))
        con.commit()
        before = provenance(con)
        old_links = linked(con)
        saved = edit.set_players(con, 11, ["Alpha", "Beta"], "независимая проверка")
        assert saved["journal"]
        assert all(change[2] == "roster" for change in saved["changes"])
        after = state(con)
        for _ in range(3):
            noop = edit.set_players(con, 11, ["Alpha", "Beta"], "независимая проверка")
            assert noop["journal"] == noop["changes"] == noop["created"] == []
            assert state(con) == after
        assert acme_from_db(review_acme)["matches"][0]["sides"] == [["Alpha"], ["Beta"]]
        edit.undo(con, "op:" + saved["op"])
        assert linked(con) == old_links
        assert provenance(con) == before


@pytest.mark.parametrize("during", ["set", "undo"])
def test_review_journal_or_restore_failure_rolls_back_every_table(review_acme, monkeypatch, during):
    with closing(edit.connect(review_acme)) as con:
        edit.set_score(con, 11, 71, 90, "независимая проверка")
        if during == "set":
            con.execute("""create trigger review_journal_fault before insert on corrections
                           when new.field='roster_links'
                           begin select raise(ABORT,'Независимый обрыв журнала'); end""")
            con.commit()
            before = state(con)
            with pytest.raises(sqlite3.IntegrityError, match="Независимый обрыв журнала"):
                edit.set_players(con, 11, ["Новая карточка", "Alpha"], "независимая проверка")
        else:
            saved = edit.set_players(con, 11, ["Beta", "Alpha"], "независимая проверка")
            before = state(con)
            restore = edit._restore_roster_links

            def failing_restore(connection, entries):
                restore(connection, entries[:1])
                raise RuntimeError("Независимый обрыв восстановления")

            monkeypatch.setattr(edit, "_restore_roster_links", failing_restore)
            with pytest.raises(RuntimeError, match="Независимый обрыв восстановления"):
                edit.undo(con, "op:" + saved["op"])
        assert not con.in_transaction
        con.commit()
        assert state(con) == before
    with closing(edit.connect(review_acme)) as reopened:
        assert state(reopened) == before


def test_review_literal_refs_do_not_collide_with_prefix_or_long_fallback_chain(review_acme):
    records = [(100, "editor", "исходный:1"), (101, "editor", None), (102, "editor", None),
               (103, "review", "исходный:1"), (104, SOURCE, "editor:исходный:1"),
               (105, "review", "review:исходный:1"), (106, SOURCE, ""),
               (107, "review", "")]
    records += [(200 + index, SOURCE if index % 2 else "literal", f"db:100{suffix}")
                for index, suffix in enumerate(["", ":1", ":2", ":3", ":4", ":5"])]
    records += [(220, SOURCE, "db:101"), (221, SOURCE, "db:102"), (222, "literal", "editor:")]
    with closing(sqlite3.connect(review_acme)) as con:
        for match_id, source, ref in records:
            con.execute("insert into matches(id,tournament_id,stage_id,source,source_ref) values (?,1,1,?,?)",
                        (match_id, source, ref))
            con.execute("""insert into match_sides(match_id,side_index,score,outcome,label)
                           select ?,side_index,score,outcome,label from match_sides where match_id=11""",
                        (match_id,))
        con.commit()
        before = acme_from_db(review_acme)["matches"]
        by_id = {row["id"]: row for row in before}
        assert len({row["ref"] for row in before}) == len(before) == len(records) + 1
        for match_id, source, ref in records:
            assert (by_id[match_id]["source"], by_id[match_id]["source_ref"]) == (source, ref)
            if source == SOURCE or (ref is not None and sum(value == ref for _, _, value in records) == 1):
                assert by_id[match_id]["ref"] == ref
        con.execute("update matches set order_in_source=1000-id")
        con.commit()
    assert {row["id"]: row["ref"] for row in acme_from_db(review_acme)["matches"]} == {
        row["id"]: row["ref"] for row in before}


class ReaderProbe:
    """Отказ на любом SELECT: реальные SQLite-строки и проверка rollback/close."""

    def __init__(self, path, fail_at):
        self.backend = sqlite3.connect(path)
        self.backend.execute("pragma query_only=on")
        self.fail_at, self.selects, self.commands = fail_at, 0, []

    def execute(self, sql, params=()):
        self.commands.append(sql)
        if sql.lstrip().lower().startswith("select"):
            self.selects += 1
            if self.selects == self.fail_at:
                raise RuntimeError("Независимый обрыв SELECT")
        return self.backend.execute(sql, params)

    def rollback(self):
        self.commands.append("ROLLBACK")
        self.backend.rollback()

    def close(self):
        self.commands.append("CLOSE")
        self.backend.close()


class RawPgProbe:
    """Настоящий PgConnection/переводчик над офлайн-двойником, а не сетевой сервер."""

    def __init__(self, path, fail_at):
        self.reader = ReaderProbe(path, fail_at)

    def cursor(self):
        reader = self.reader

        class Cursor:
            def execute(self, sql, params=None):
                assert "?" not in sql
                if sql == "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY":
                    reader.commands.append(sql)
                    self.cursor = reader.backend.execute("BEGIN")
                else:
                    assert sql.lstrip().lower().startswith("select")
                    self.cursor = reader.execute(re.sub(r"%\((p\d+)\)s", r":\1", sql), params or {})

            @property
            def description(self):
                return [Column(column[0]) for column in self.cursor.description]

            def __iter__(self):
                return iter(self.cursor)

        return Cursor()

    def rollback(self):
        self.reader.rollback()

    def close(self):
        self.reader.close()


@pytest.mark.parametrize("backend", ["sqlite", "pg-double"])
@pytest.mark.parametrize("fail_at", [None, 1, 2, 3, 4, 5, 6, 7])
def test_review_snapshot_uses_seven_selects_and_releases_on_every_failure(
    review_acme, monkeypatch, backend, fail_at,
):
    expected = acme_from_db(review_acme)
    if backend == "sqlite":
        reader = connection = ReaderProbe(review_acme, fail_at)
        target = review_acme
        begin = "BEGIN"
    else:
        raw = RawPgProbe(review_acme, fail_at)
        connection, reader = pg.PgConnection(raw), raw.reader
        target = "postgresql://review.invalid/offline-only"
        begin = "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"

    def connect(path):
        assert path == target
        return connection

    monkeypatch.setattr(store, "connect", connect)
    if fail_at is None:
        assert acme_from_db(target) == expected
        assert reader.selects == 7
    else:
        with pytest.raises(RuntimeError, match="Независимый обрыв SELECT"):
            acme_from_db(target)
        assert reader.selects == fail_at
    assert reader.commands[0] == begin
    assert reader.commands[-2:] == ["ROLLBACK", "CLOSE"]
    assert not any(sql.lstrip().upper().startswith(("COMMIT", "UPDATE", "INSERT", "DELETE"))
                   for sql in reader.commands)
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        reader.backend.execute("select 1")


@pytest.mark.parametrize("boundary", [2, 3, 4, 5, 6, 7])
def test_review_every_select_boundary_observes_same_initial_wal_snapshot(review_acme, monkeypatch, boundary):
    before = acme_from_db(review_acme)
    with closing(sqlite3.connect(review_acme)) as writer:
        writer.execute("pragma journal_mode=wal")
        reader = ReaderProbe(review_acme, None)
        original_execute = reader.execute
        fired = []

        def execute(sql, params=()):
            if sql.lstrip().lower().startswith("select") and reader.selects + 1 == boundary:
                with writer:
                    writer.execute("update matches set phase='overtime' where id=11")
                    writer.execute("update match_sides set score=score+10 where match_id=11")
                    writer.execute("update players set nick='Новый Alpha' where id=1")
                    writer.execute("update match_links set url='https://example.invalid/новый'")
                    writer.execute("update standing_rows set points=99")
                    writer.execute("update standings set source_locator='Новая таблица'")
                    writer.execute("update player_aliases set alias='Новый алиас'")
                fired.append(boundary)
            return original_execute(sql, params)

        reader.execute = execute
        with monkeypatch.context() as local:
            local.setattr(store, "connect", lambda target: reader)
            assert acme_from_db(review_acme) == before
        assert fired == [boundary]
        assert reader.selects == 7
        assert reader.commands[-2:] == ["ROLLBACK", "CLOSE"]
    after = acme_from_db(review_acme)
    assert after["matches"][0]["scores"] == [80, 100]
    assert after["matches"][0]["phase"] == "overtime"
    assert after["standings"][0]["rows"][0]["points"] == 99
    assert after["player_aliases"] == {"Новый Alpha": ["Новый алиас"]}


def test_review_full_fixture_validation_verify_and_soccer_elo_survive_roster_cycle(db_path):
    """Полная fixture допустима лишь после успешной подготовки штатным guard."""
    from fixture_db import close_connections

    from db import verify_db
    from db.catalog import catalog_from_db
    from db.pool import pool_from_db
    from db.validate import run as validate
    from portal.master_table import build_payload

    with close_connections(), patch.object(store, "DB_PATH", db_path):
        assert validate(db_path) == 0
        assert verify_db.main() == 0
        pool, soccer = pool_from_db(db_path), catalog_from_db(db_path)
        elo = build_payload(pool)
        with closing(edit.connect(db_path)) as con:
            row = con.execute("""
                select m.id from matches m
                join match_sides a on a.match_id=m.id and a.side_index=0
                where m.source='acme_basketball' and m.phase='regular' and m.status='played'
                    and a.label is not null and not exists(select 1 from side_players where side_id=a.id)
                order by m.id limit 1
            """).fetchone()
            assert row is not None
            match_id = row[0]
            old = next(row for row in acme_from_db(db_path)["matches"] if row["id"] == match_id)
            score = edit.set_score(con, match_id, 71, 90, "независимая проверка")
            saved = edit.set_players(con, match_id, ["Sokol", "ectoPower"], "независимая проверка")
            for undo in [False, True]:
                if undo:
                    edit.undo(con, "op:" + saved["op"])
                assert validate(db_path) == 0
                assert verify_db.main() == 0
                assert pool_from_db(db_path) == pool
                assert catalog_from_db(db_path) == soccer
                assert build_payload(pool_from_db(db_path)) == elo
            current = next(row for row in acme_from_db(db_path)["matches"] if row["id"] == match_id)
            assert current["sides"] == old["sides"]
            assert current["scores"] == [71, 90]
            assert current["manual"] == 1
            assert {row[0] for row in con.execute("select op from corrections where reverted_at is null")} == {score["op"]}

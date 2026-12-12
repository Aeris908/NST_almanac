"""Ранний ACME-source и подтверждения ников читаются без изменения базы."""

import hashlib
import json
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path

import pytest

from db import pg, store
from db.acme import acme_from_db
from portal.acme_archive import build_archive
from portal.acme_stats import build_statistics

ROOT = Path(__file__).resolve().parents[1]
LEGACY_SOURCE = "acme_pixel_fighters_xlsx"
EVENT_COLUMNS = ("kind", "item_key", "version", "source_version", "value_json",
                 "reason", "editor", "saved_at")


@pytest.fixture
def legacy_db(tmp_path):
    """Синтетическая схема с отдельными ранним, поздним и чужими турнирами."""
    path = tmp_path / "legacy.db"
    with closing(store.connect(path)) as con:
        con.executescript((ROOT / "db/schema.sql").read_text(encoding="utf-8"))
        # Этот свежий synthetic-файл изображает старую SQLite без optional-журнала.
        con.execute("drop table if exists acme_editor_events")
        con.executescript("""
            INSERT INTO disciplines VALUES (1,'soccer','Футбол'),(2,'basketball','Баскетбол');
            INSERT INTO players(id,slug,nick) VALUES
                (1,'known','Known'),(2,'other','Other'),(3,'third','Third');
            INSERT INTO tournaments(id,discipline_id,season,kind,name) VALUES
                (1,2,'Season 1','league','ACME Season 1'),
                (2,2,'Season 4','league','ACME Season 4'),
                (3,2,'Демо','league','ACME-подобный чужой баскетбол'),
                (4,1,'Season 1','league','Футбол'),
                (5,2,'Season 2','league','ACME Season 2'),
                (6,2,'Season 3','league','ACME Season 3'),
                (7,2,'Team Season 2','team','ACME Team Season 2');
            INSERT INTO stages(id,tournament_id,name,order_index)
                SELECT id,id,'Группа',0 FROM tournaments;
        """)
        add_match(con, 1, 1, LEGACY_SOURCE, "early:1", label="Archive name")
        add_match(con, 2, 2, "acme_basketball", "late:1", label="Archive name")
        con.commit()
    return path


def add_match(con, match_id, tournament_id, source, ref=None, *, label="Known", status="played"):
    """Создать матч с полными сторонами, чтобы чужую строку не скрыла ошибка состава."""
    con.execute("""insert into matches(id,tournament_id,stage_id,source,source_ref,status,order_in_source)
                   values (?,?,?,?,?,?,?)""",
                (match_id, tournament_id, tournament_id, source, ref, status, match_id))
    con.executemany("""insert into match_sides(match_id,side_index,score,outcome,label)
                       values (?,?,?,?,?)""",
                    [(match_id, 0, 90, "win", label), (match_id, 1, 70, "loss", "Other")])


def add_events(path, events):
    """Контракт восьми колонок взят из нового разрешённого production-снимка."""
    with closing(store.connect(path)) as con:
        con.execute("""create table if not exists acme_editor_events (
            kind text, item_key text, version integer, source_version text, value_json text,
            reason text, editor text, saved_at text)""")
        con.executemany("insert into acme_editor_events values (?,?,?,?,?,?,?,?)",
                        [tuple(event[column] for column in EVENT_COLUMNS) for event in events])
        con.commit()


def nickname(label="Archive name", player_id=1, version=1, **extra):
    """Полное явное решение; ни подпись, ни сходство ников не заменяют player_id."""
    slugs = {1: "known", 2: "other", 3: "third"}
    event = {"kind": "nickname", "item_key": label, "version": version,
             "source_version": f"source-{version}",
             "value_json": json.dumps({"player_id": player_id, "slug": slugs.get(player_id, "missing")}),
             "reason": "Подтверждено архивным протоколом", "editor": "Лоровед",
             "saved_at": "2026-12-01T13:44:59.207235+00:00"}
    event.update(extra)
    return event


def test_early_and_late_sources_include_editor_neighbors_but_not_other_basketball(legacy_db):
    with closing(store.connect(legacy_db)) as con:
        add_match(con, 3, 1, "editor")
        add_match(con, 4, 2, "editor")
        add_match(con, 5, 3, "demo")
        add_match(con, 6, 3, LEGACY_SOURCE + "_unconfirmed")
        add_match(con, 7, 4, LEGACY_SOURCE)
        add_match(con, 8, 1, LEGACY_SOURCE, "early:technical", status="technical")
        add_match(con, 9, 1, LEGACY_SOURCE, "early:void", status="void")
        add_match(con, 10, 1, LEGACY_SOURCE, "early:scheduled", status="scheduled")
        add_match(con, 11, 1, LEGACY_SOURCE, "early:hidden")
        con.execute("update matches set hidden_by=1 where id=11")
        con.execute("update matches set duplicate_of=2 where id=1")
        con.commit()
    data = acme_from_db(legacy_db)
    assert [row["id"] for row in data["matches"]] == [1, 2, 3, 4, 8]
    assert {(row["source"], row["source_ref"]) for row in data["matches"]} == {
        (LEGACY_SOURCE, "early:1"), ("acme_basketball", "late:1"),
        ("editor", None), (LEGACY_SOURCE, "early:technical"),
    }
    assert data["matches"][0]["sides"] == [["Archive name"], ["Other"]]


def test_synthetic_256_early_plus_742_late_matches_reach_statistics_and_archive(legacy_db):
    with closing(store.connect(legacy_db)) as con:
        match_id = 3
        for tournament_id, count in ((5, 118), (1, 39), (6, 86), (7, 12), (2, 741)):
            source = "acme_basketball" if tournament_id == 2 else LEGACY_SOURCE
            for _ in range(count):
                add_match(con, match_id, tournament_id, source, f"synthetic:{match_id}")
                match_id += 1
        con.commit()
    data = acme_from_db(legacy_db)
    assert Counter(row["source"] for row in data["matches"]) == {
        LEGACY_SOURCE: 256, "acme_basketball": 742,
    }
    assert len({row["ref"] for row in data["matches"]}) == 998
    assert build_statistics(data)["summary"]["matches"] == 998
    archive = build_archive(data)
    assert sum(len(row["match_refs"]) for row in archive["tournaments"]) == 998
    assert {row["season"] for row in archive["tournaments"]} == {
        "Season 1", "Season 2", "Season 3", "Team Season 2", "Season 4",
    }


def test_legacy_standings_anchor_editor_matches_and_keep_their_source(legacy_db):
    with closing(store.connect(legacy_db)) as con:
        con.execute("""insert into standings(id,tournament_id,stage,source,source_ref,source_hash)
                       values (1,5,'Группа',?,'early:table','fixture-hash')""", (LEGACY_SOURCE,))
        con.execute("""insert into standing_rows(standings_id,participant_key,participant_label,points)
                       values (1,'known','Known',9)""")
        add_match(con, 3, 5, "editor")
        add_match(con, 4, 3, "editor")
        con.commit()
    data = acme_from_db(legacy_db)
    assert [row["id"] for row in data["matches"]] == [1, 2, 3]
    assert len(data["standings"]) == 1
    table = data["standings"][0]
    assert table["source"] == LEGACY_SOURCE and table["source_ref"] == "early:table"
    assert table["rows"] == [{"label": "Known", "points": 9}]


def test_confirmed_player_ids_extend_aliases_and_dossier_without_losing_metadata(legacy_db):
    with closing(store.connect(legacy_db)) as con:
        con.execute("insert into player_aliases(alias,player_id,source) values ('Existing alias',1,'fixture')")
        con.commit()
    events = [nickname(), nickname("ARCHIVE NAME"), nickname("Third", 3)]
    add_events(legacy_db, events)
    before = hashlib.sha256(legacy_db.read_bytes()).hexdigest()
    data = acme_from_db(legacy_db)
    assert data["player_aliases"] == {
        "Known": ["Existing alias", "ARCHIVE NAME", "Archive name"], "Third": ["Third"],
    }
    assert data["editor_events"] == sorted(events, key=lambda row: row["item_key"])
    assert set(data["nickname_decisions"]) == {row["item_key"] for row in events}
    for event in events:
        current = data["nickname_decisions"][event["item_key"]]
        assert {key: current[key] for key in EVENT_COLUMNS} == event
        assert current["player_id"] == json.loads(event["value_json"])["player_id"]
        assert current["canonical_player"] == ("Third" if event["item_key"] == "Third" else "Known")
    dossier = next(row for row in build_archive(data)["players"] if row["player"] == "Archive name")
    assert dossier["canonical_player"] == "Known"
    assert dossier["identity_status"] == "связан с каталогом"
    assert dossier["aliases"] == ["Existing alias", "ARCHIVE NAME"]
    assert acme_from_db(legacy_db) == data
    assert hashlib.sha256(legacy_db.read_bytes()).hexdigest() == before
    with closing(sqlite3.connect(legacy_db)) as con:
        assert con.execute("select alias,player_id,source from player_aliases").fetchall() == [
            ("Existing alias", 1, "fixture"),
        ]
        assert con.execute("pragma integrity_check").fetchone()[0] == "ok"
        assert con.execute("pragma foreign_key_check").fetchall() == []


@pytest.mark.parametrize("reverse", [False, True])
def test_highest_numeric_version_wins_regardless_of_timestamp_or_row_order(legacy_db, reverse):
    events = [nickname(player_id=2, version=2, saved_at="2026-12-10T12:00:00+00:00"),
              nickname(player_id=1, version=10, saved_at="2026-12-01T12:00:00+00:00")]
    add_events(legacy_db, events[::-1] if reverse else events)
    data = acme_from_db(legacy_db)
    assert data["player_aliases"] == {"Known": ["Archive name"]}
    decision = data["nickname_decisions"]["Archive name"]
    assert decision["version"] == 10 and decision["player_id"] == 1
    assert decision["source_version"] == "source-10"
    assert data["editor_events"] == events


def test_optional_events_table_is_not_created_and_catalog_name_alone_is_not_confirmation(legacy_db):
    with closing(store.connect(legacy_db)) as con:
        con.execute("update match_sides set label='Known' where match_id=1 and side_index=0")
        con.commit()
    before = legacy_db.read_bytes()
    data = acme_from_db(legacy_db)
    assert data["editor_events"] == [] and data["nickname_decisions"] == {}
    assert data["player_aliases"] == {}
    assert all(row["canonical_player"] is None for row in build_archive(data)["players"])
    assert legacy_db.read_bytes() == before
    with closing(sqlite3.connect(legacy_db)) as con:
        assert con.execute("select name from sqlite_master where name='acme_editor_events'").fetchall() == []


@pytest.mark.parametrize("extra", [
    {"value_json": "{"}, {"value_json": "null"}, {"value_json": "[]"},
    {"value_json": '{"slug":"known"}'},
    {"value_json": '{"player_id":true,"slug":"known"}'},
    {"value_json": '{"player_id":"1","slug":"known"}'},
    {"value_json": '{"player_id":999,"slug":"missing"}'},
    {"value_json": '{"player_id":1,"slug":"other"}'},
    {"version": 0}, {"version": "bad"}, {"item_key": " "},
    {"reason": ""}, {"editor": None}, {"source_version": ""}, {"saved_at": None},
])
def test_invalid_nickname_decision_fails_explicitly(legacy_db, extra):
    add_events(legacy_db, [nickname(**extra)])
    before = legacy_db.read_bytes()
    with pytest.raises(ValueError, match="ACME.*nickname"):
        acme_from_db(legacy_db)
    assert legacy_db.read_bytes() == before


def test_invalid_latest_decision_cannot_fall_back_to_an_older_valid_version(legacy_db):
    add_events(legacy_db, [nickname(), nickname(version=2, value_json="null")])
    with pytest.raises(ValueError, match="ACME.*nickname"):
        acme_from_db(legacy_db)


def test_invalid_old_decision_is_not_discarded_when_a_new_version_is_valid(legacy_db):
    add_events(legacy_db, [nickname(value_json="null"), nickname(version=2)])
    with pytest.raises(ValueError, match="ACME.*nickname"):
        acme_from_db(legacy_db)


@pytest.mark.parametrize("conflict", ["alias", "catalog_name", "case_variant", "same_version"])
def test_conflicting_confirmations_do_not_silently_replace_existing_identity(legacy_db, conflict):
    events = [nickname()]
    with closing(store.connect(legacy_db)) as con:
        if conflict == "alias":
            con.execute("insert into player_aliases(alias,player_id,source) values ('archive NAME',2,'fixture')")
        elif conflict == "catalog_name":
            con.execute("update players set nick='Archive name' where id=2")
        elif conflict == "case_variant":
            events.append(nickname("ARCHIVE NAME", 2))
        else:
            events.append(nickname(player_id=2))
        con.commit()
    add_events(legacy_db, events)
    before = legacy_db.read_bytes()
    with pytest.raises(ValueError, match="ACME.*nickname.*[Кк]онфликт"):
        acme_from_db(legacy_db)
    assert legacy_db.read_bytes() == before


def test_existing_casefold_alias_conflict_is_preserved_without_a_new_decision(legacy_db):
    with closing(store.connect(legacy_db)) as con:
        con.execute("insert into player_aliases(alias,player_id) values ('Alias',1),('ALIAS',2)")
        con.commit()
    data = acme_from_db(legacy_db)
    assert data["player_aliases"] == {"Known": ["Alias"], "Other": ["ALIAS"]}


def test_other_known_event_kind_is_retained_without_guessing_its_meaning(legacy_db):
    event = nickname(kind="tournament", value_json='{"unknown":"contract"}')
    add_events(legacy_db, [event])
    data = acme_from_db(legacy_db)
    assert data["editor_events"] == [event]
    assert data["nickname_decisions"] == {} and data["player_aliases"] == {}


def test_malformed_optional_table_is_not_mistaken_for_an_absent_one(legacy_db):
    with closing(store.connect(legacy_db)) as con:
        con.execute("create table acme_editor_events (kind text, item_key text, version integer)")
        con.commit()
    with pytest.raises(sqlite3.OperationalError, match="no such column"):
        acme_from_db(legacy_db)


def test_optional_table_read_error_propagates_and_closes_snapshot(legacy_db, monkeypatch):
    backend = sqlite3.connect(legacy_db)
    statements = []
    backend.set_trace_callback(statements.append)

    class Connection:
        def __getattr__(self, name):
            return getattr(backend, name)

        def execute(self, sql, params=()):
            if "from acme_editor_events" in sql.lower():
                raise sqlite3.OperationalError("database is locked")
            return backend.execute(sql, params)

        def close(self):
            backend.close()
            statements.append("CLOSE")

    monkeypatch.setattr(store, "connect", lambda target: Connection())
    with pytest.raises(sqlite3.OperationalError, match="database is locked"):
        acme_from_db(legacy_db)
    assert statements[-2:] == ["ROLLBACK", "CLOSE"]


@pytest.mark.parametrize("sqlstate", ["42P01", "42501", "42703", "XX001"])
def test_pg_only_missing_optional_relation_is_allowed(legacy_db, monkeypatch, sqlstate):
    backend = sqlite3.connect(legacy_db)
    statements = []

    class DatabaseError(RuntimeError):
        pass

    class Connection:
        _raw = object()

        def execute(self, sql, params=()):
            if sql.startswith("SET TRANSACTION"):
                return backend.execute("BEGIN")
            if "from acme_editor_events" in sql.lower():
                error = DatabaseError("Сбой optional-таблицы")
                error.sqlstate = sqlstate
                raise error
            return backend.execute(sql, params)

        def rollback(self):
            backend.rollback()
            statements.append("ROLLBACK")

        def close(self):
            backend.close()
            statements.append("CLOSE")

    monkeypatch.setattr(store, "connect", lambda target: Connection())
    if sqlstate == "42P01":
        data = acme_from_db(legacy_db)
        assert data["editor_events"] == [] and data["nickname_decisions"] == {}
    else:
        with pytest.raises(DatabaseError, match="Сбой optional-таблицы"):
            acme_from_db(legacy_db)
    assert statements == ["ROLLBACK", "CLOSE"]


def test_events_are_read_in_one_snapshot_and_no_reader_statement_writes(legacy_db, monkeypatch):
    add_events(legacy_db, [nickname()])
    before = legacy_db.read_bytes()
    with closing(sqlite3.connect(legacy_db)) as reader:
        statements = []
        reader.set_trace_callback(statements.append)
        monkeypatch.setattr(store, "connect", lambda target: reader)
        assert acme_from_db(legacy_db)["nickname_decisions"]["Archive name"]["player_id"] == 1
    assert statements[0] == "BEGIN" and statements[-1] == "ROLLBACK"
    assert all(sql.lstrip().lower().startswith(("select", "begin", "rollback")) for sql in statements)
    assert legacy_db.read_bytes() == before


def test_events_and_catalog_share_initial_wal_snapshot(legacy_db, monkeypatch):
    add_events(legacy_db, [nickname()])
    before = acme_from_db(legacy_db)
    with closing(sqlite3.connect(legacy_db)) as writer, closing(sqlite3.connect(legacy_db)) as reader:
        writer.execute("pragma journal_mode=WAL")
        fired = []

        def edit_after_matches(sql):
            if "from match_sides s join matches m" in sql.lower() and not fired:
                fired.append(True)
                with writer:
                    writer.execute("update acme_editor_events set version=2,reason='Новая версия'")
                    writer.execute("update players set nick='Known now' where id=1")

        reader.set_trace_callback(edit_after_matches)
        with monkeypatch.context() as patch:
            patch.setattr(store, "connect", lambda target: reader)
            assert acme_from_db(legacy_db) == before
        assert fired == [True]
    after = acme_from_db(legacy_db)
    decision = after["nickname_decisions"]["Archive name"]
    assert decision["version"] == 2 and decision["reason"] == "Новая версия"
    assert decision["canonical_player"] == "Known now"


@pytest.mark.parametrize("events_present", [False, True])
def test_pg_adapter_reads_legacy_scope_and_optional_events(legacy_db, monkeypatch, events_present):
    if events_present:
        add_events(legacy_db, [nickname()])
    expected = acme_from_db(legacy_db)
    backend = sqlite3.connect(legacy_db)
    statements = []

    class Cursor:
        def __init__(self, cursor):
            self.description = cursor.description
            names = [column[0] for column in self.description]
            self.rows = [pg.PgRow(tuple(row), names) for row in cursor]

        def __iter__(self):
            return iter(self.rows)

    class Connection:
        _raw = object()

        def execute(self, sql, params=()):
            if sql.startswith("SET TRANSACTION"):
                statements.append(sql)
                return backend.execute("BEGIN")
            translated, _ = pg.bind(sql, params)
            assert translated.lower().startswith("select") and "?" not in translated
            statements.append(translated)
            return Cursor(backend.execute(sql, params))

        def rollback(self):
            backend.rollback()
            statements.append("ROLLBACK")

        def close(self):
            backend.close()
            statements.append("CLOSE")

    dsn = "postgresql://test-only.invalid/acme"

    def connect(target):
        assert target == dsn
        return Connection()

    monkeypatch.setattr(store, "connect", connect)
    assert acme_from_db(dsn) == expected
    assert statements[0] == "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"
    assert statements[-2:] == ["ROLLBACK", "CLOSE"]

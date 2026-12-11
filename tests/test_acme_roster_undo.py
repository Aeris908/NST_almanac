"""Состав ACME: явные удаления, точный откат известных связей и сохранность источника."""

from contextlib import closing
from pathlib import Path

import pytest

from db import edit, store
from db.acme import acme_from_db
from db.catalog import catalog_from_db
from db.pool import pool_from_db
from db.validate import run as validate_db

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def roster_db(tmp_path):
    """Независимый synthetic-срез с алиасом, неизвестными и соседним футбольным матчем."""
    path = tmp_path / "roster.db"
    with closing(store.connect(path)) as con:
        con.executescript((ROOT / "db/schema.sql").read_text(encoding="utf-8"))
        con.executescript("""
            INSERT INTO disciplines VALUES (1,'soccer','Футбол'),(2,'basketball','Баскетбол');
            INSERT INTO tournaments(id,discipline_id,season,kind,name)
                VALUES (1,2,'Season 1','league','ACME-состав'),(2,1,'Season 1','league','Футбол');
            INSERT INTO stages VALUES (1,1,'Группа',0),(2,2,'Группа',0);
            INSERT INTO players(id,slug,nick) VALUES (1,'known','Known'),(2,'other','Other');
            INSERT INTO player_aliases(alias,player_id,source) VALUES ('AliasKnown',1,'fixture');
            INSERT INTO matches(id,tournament_id,stage_id,source,source_ref,source_text,note)
                VALUES (11,1,1,'acme_basketball','roster:1','Исходный протокол','70:90'),
                       (12,2,2,'fixture-soccer','soccer:1','Футбольный протокол','2:0');
            INSERT INTO match_sides(id,match_id,side_index,score,outcome,label)
                VALUES (21,11,0,70,'loss','Unknown first & AliasKnown'),
                       (22,11,1,90,'win','Other & Unknown last'),
                       (23,12,0,2,'win','Known'),(24,12,1,0,'loss','Other');
            INSERT INTO side_players(side_id,player_id,seat_index)
                VALUES (21,1,0),(22,2,0),(23,1,0),(24,2,0);
            INSERT INTO match_links(match_id,kind,url) VALUES (11,'wiki','https://example.invalid/source');
        """)
    return path


def known_links(con):
    """Производные id могут меняться; участники и их места обязаны вернуться точно."""
    return list(map(tuple, con.execute(
        "select side_id,player_id,seat_index from side_players order by side_id,seat_index,player_id")))


def source_rows(con):
    """Протокол, исходные подписи и соседний матч не принадлежат правке ACME-состава."""
    return {
        "source": list(map(tuple, con.execute(
            "select id,source,source_ref,source_text,note from matches order by id"))),
        "labels": list(map(tuple, con.execute("select id,label from match_sides order by id"))),
        "links": list(map(tuple, con.execute("select * from match_links order by id"))),
        "soccer": list(map(tuple, con.execute("select * from matches where id=12"))),
    }


def test_explicit_removal_of_unknowns_is_not_a_noop_and_repeated_input_is(roster_db):
    with closing(edit.connect(roster_db)) as con:
        before, links = source_rows(con), known_links(con)
        saved = edit.set_players(con, 11, ["Known", "Other"], "тест")
        assert saved["journal"] and saved["created"] == []
        assert source_rows(con) == before
        assert known_links(con) == links
        assert con.execute("select manual from matches where id=11").fetchone()[0] == 1
        again = edit.set_players(con, 11, ["Known", "Other"], "тест")
        assert again["journal"] == again["changes"] == []
        row = acme_from_db(roster_db)["matches"][0]
        assert row["sides"] == [["Known"], ["Other"]]
        assert row["format"] == "1x1"
        edit.undo(con, "op:" + saved["op"])
    assert acme_from_db(roster_db)["matches"][0]["sides"] == [
        ["Unknown first", "AliasKnown"], ["Other", "Unknown last"],
    ]


@pytest.mark.parametrize("caption", ["Unknown first & AliasKnown", "AliasKnown & Unknown last", "Only unknown"])
@pytest.mark.parametrize("earlier_score", [False, True])
def test_grouped_undo_restores_unknowns_aliases_and_exact_known_subset(roster_db, caption, earlier_score):
    with closing(edit.connect(roster_db)) as con:
        con.execute("update match_sides set label=? where id=21", (caption,))
        if caption == "Only unknown":
            con.execute("delete from side_players where side_id=21")
        con.commit()
        original = acme_from_db(roster_db)
        before, links = source_rows(con), known_links(con)
        people = list(map(tuple, con.execute("select * from players order by id")))
        score = edit.set_score(con, 11, 71, 90, "тест") if earlier_score else None
        saved = edit.set_players(con, 11, ["Other", "Known"], "тест")
        assert saved["created"] == []
        assert con.execute("select count(*) from corrections where op=? and field=?",
                           (saved["op"], edit.ROSTER_LINKS)).fetchone()[0] == 2
        back = edit.undo(con, "op:" + saved["op"])
        assert {entry["id"] for entry in back["entries"]} == set(saved["journal"])
        assert source_rows(con) == before
        assert known_links(con) == links
        assert list(map(tuple, con.execute("select * from players order by id"))) == people
        assert list(map(tuple, con.execute("select roster from match_sides where match_id=11"))) == [(None,), (None,)]
        assert con.execute("select manual from matches where id=11").fetchone()[0] == int(earlier_score)
        active_ops = {row[0] for row in con.execute("select op from corrections where reverted_at is null")}
        assert active_ops == ({score["op"]} if score else set())
    current = acme_from_db(roster_db)
    assert current["matches"][0]["sides"] == original["matches"][0]["sides"]
    assert current["matches"][0]["scores"] == ([71, 90] if earlier_score else [70, 90])
    assert current["parity"]["roster_coverage"] == original["parity"]["roster_coverage"]


def test_successive_roster_edits_undo_to_prior_manual_roster_then_source(roster_db):
    original = acme_from_db(roster_db)["matches"][0]["sides"]
    with closing(edit.connect(roster_db)) as con:
        before = known_links(con)
        first = edit.set_players(con, 11, ["Other", "Known"], "тест")
        manual_links = known_links(con)
        second = edit.set_players(con, 11, ["Known", "Other"], "тест")
        edit.undo(con, "op:" + second["op"])
        assert acme_from_db(roster_db)["matches"][0]["sides"] == [["Other"], ["Known"]]
        assert known_links(con) == manual_links
        assert con.execute("select manual from matches where id=11").fetchone()[0] == 1
        edit.undo(con, "op:" + first["op"])
        assert known_links(con) == before
    assert acme_from_db(roster_db)["matches"][0]["sides"] == original


def test_undo_keeps_fallback_order_when_original_seats_are_tied(roster_db):
    """Без подписи reader разбирает равные seat_index по прежнему порядку связей."""
    with closing(edit.connect(roster_db)) as con:
        con.execute("insert into players(id,slug,nick) values (3,'third','Third')")
        con.execute("update match_sides set label=null where id=21")
        con.execute("delete from side_players where side_id=21")
        con.execute("insert into side_players(id,side_id,player_id,seat_index) values (10,21,3,0),(11,21,1,0)")
        con.commit()
        assert acme_from_db(roster_db)["matches"][0]["sides"][0] == ["Third", "Known"]
        saved = edit.set_players(con, 11, ["Known", "Other"], "тест")
        edit.undo(con, "op:" + saved["op"])
    assert acme_from_db(roster_db)["matches"][0]["sides"][0] == ["Third", "Known"]


def test_link_snapshot_journal_failure_rolls_back_roster_and_partial_journal(roster_db, monkeypatch):
    with closing(edit.connect(roster_db)) as con:
        tables = ("matches", "match_sides", "side_players", "players", "corrections")

        def snapshot():
            return {table: list(map(tuple, con.execute(f"select * from {table} order by id"))) for table in tables}

        before = snapshot()
        journal = edit.journal

        def fail_links(connection, editor, changes, match_ids, op=""):
            if any(change[2] == edit.ROSTER_LINKS for change in changes):
                journal(connection, editor, changes[:1], match_ids, op)
                raise RuntimeError("Обрыв журнала связей состава")
            return journal(connection, editor, changes, match_ids, op)

        monkeypatch.setattr(edit, "journal", fail_links)
        with pytest.raises(RuntimeError, match="Обрыв журнала связей"):
            edit.set_players(con, 11, ["Other", "Known"], "тест")
        con.commit()
        assert snapshot() == before


def test_legacy_text_roster_corrections_remain_undoable(roster_db):
    """Старый журнал без снимка связей сохраняет прежний путь восстановления."""
    with closing(edit.connect(roster_db)) as con:
        edit.journal(con, "тест", [("match_sides", 21, "roster", "Known", "Other")], [11], "legacy")
        edit.resync_rosters(con, [11])
        con.commit()
        edit.undo(con, "op:legacy")
        assert edit.roster_of(con, 21) == "Known"
        assert con.execute("select count(*) from corrections where reverted_at is null").fetchone()[0] == 0


def test_full_fixture_validates_and_keeps_soccer_and_elo_after_roster_undo(db_path):
    """Валидатор и соседние публичные срезы проверяются на полной защищённой fixture."""
    assert validate_db(db_path) == 0
    pool, catalog = pool_from_db(db_path), catalog_from_db(db_path)
    with closing(edit.connect(db_path)) as con:
        match_id, nick_a, nick_b = con.execute("""
            select m.id,pa.nick,pb.nick from matches m
            join match_sides a on a.match_id=m.id and a.side_index=0
            join match_sides b on b.match_id=m.id and b.side_index=1
            join side_players sa on sa.side_id=a.id join players pa on pa.id=sa.player_id
            join side_players sb on sb.side_id=b.id join players pb on pb.id=sb.player_id
            where m.source='acme_basketball' and m.phase='regular' and m.status='played'
              and pa.id<>pb.id
              and (select count(*) from side_players where side_id=a.id)=1
              and (select count(*) from side_players where side_id=b.id)=1
            order by m.id limit 1
        """).fetchone()
        before = {row["id"]: row for row in acme_from_db(db_path)["matches"]}[match_id]
        edit.set_score(con, match_id, 71, 90, "тест")
        saved = edit.set_players(con, match_id, [nick_b, nick_a], "тест")
        assert saved["journal"]
        assert validate_db(db_path) == 0
        assert pool_from_db(db_path) == pool
        assert catalog_from_db(db_path) == catalog
        edit.undo(con, "op:" + saved["op"])
        assert validate_db(db_path) == 0
        assert pool_from_db(db_path) == pool
        assert catalog_from_db(db_path) == catalog
    after = {row["id"]: row for row in acme_from_db(db_path)["matches"]}[match_id]
    assert after["sides"] == before["sides"]
    assert after["scores"] == [71, 90]
    assert after["manual"] == 1

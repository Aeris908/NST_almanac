"""Канонический ACME-читатель: parity, неизвестные составы и редакторские правки."""

import copy
import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from db import build_db, edit, pg, store
from db.acme import SOURCE, acme_from_db
from db.import_acme_basketball import _player_index, import_carrier
from portal.acme_archive import build_archive, effective_scores
from portal.acme_stats import build_statistics
from portal.names import clean_alias

ROOT = Path(__file__).resolve().parent.parent
PARITY_FIELDS = ("tournament", "season", "kind", "stage", "league", "tour", "sides", "phase",
                 "technical", "series_ref", "game_index", "source_text", "source_locator",
                 "source_page", "note", "played_on", "links", "format", "overtime_score")


def match(ref="g1", **extra):
    row = {"ref": ref, "tournament": "ACME Test Cup", "season": "Season 1", "kind": "cup",
           "format": "1x1", "stage": "Регулярный сезон", "league": "Top", "tour": "1 тур",
           "sides": [["Known"], ["Other"]], "scores": [100, 30], "phase": "regular",
           "technical": False, "overtime_score": None, "series_ref": None, "game_index": None,
           "source_locator": "topic-1#post2", "source_page": "topic-1",
           "source_text": "Known vs Other 100:30", "note": "100:30", "played_on": None,
           "links": [["vk_post", "https://vk.com/topic-66162180_1#post2"]]}
    row.update(extra)
    return row


@pytest.fixture
def acme_db(tmp_path):
    path = tmp_path / "acme.db"
    con = build_db.open_db(path)
    con.execute("insert into disciplines(id,slug,name) values (2,'basketball','Баскетбол')")
    con.execute("insert into players(slug,nick) values ('known','Known'),('other','Other')")
    con.execute("insert into player_aliases(alias,player_id,source) values ('Alias',1,'test')")
    data = {"version": 1, "matches": [
        match(format="2x2", sides=[["UnknownFirst", "Alias"], ["Other", "UnknownLast"]]),
        match("final:1", stage="Финал", series_ref="final", game_index=1, scores=[90, 80]),
        match("final:2", stage="Финал", series_ref="final", game_index=2, scores=[91, 81]),
        match("review", review="source_conflict"),
    ], "standings": [{
        "ref": "table", "tournament": "ACME Test Cup", "season": "Season 1", "kind": "cup",
        "stage": "Регулярный сезон", "league": "Top", "source_page": "p1.html",
        "source_locator": "Top", "source_text": "Исходная таблица",
        "rows": [{"rank": "1", "label": "UnknownFirst & Alias", "games": "10", "wins": "7",
                  "losses": "3", "point_diff": "780-530", "points": "21"}],
    }], "report": [{"status": "imported", "ref": "topic-1"}]}
    import_carrier(con, data)
    con.commit()
    con.close()
    return path, data


@pytest.fixture
def real_acme_copy(tmp_path, source_db):
    path = tmp_path / "parity.db"
    source = sqlite3.connect(f"{source_db.as_uri()}?mode=ro", uri=True)
    target = sqlite3.connect(path)
    try:
        source.backup(target)
    finally:
        source.close()
        target.close()
    metadata = json.loads((ROOT / "data/acme_basketball.json").read_text(encoding="utf-8"))
    metadata["report"] = json.loads((ROOT / "data/acme_basketball_report.json").read_text(encoding="utf-8"))
    return path, metadata


def test_real_database_parity_by_source_and_source_ref_is_read_only(real_acme_copy):
    path, metadata = real_acme_copy
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    original = copy.deepcopy(metadata)
    actual = acme_from_db(path, metadata)
    expected = {(SOURCE, row["ref"]): row for row in metadata["matches"] if not row.get("review")}
    observed = {(row["source"], row["source_ref"]): row for row in actual["matches"]}
    assert len(expected) == len(observed) == len(actual["matches"]) == 742
    assert expected.keys() == observed.keys(), "Потерян или добавлен матч относительно носителя"
    corrected_metadata = copy.deepcopy(metadata)
    corrected_matches = {row["ref"]: row for row in corrected_metadata["matches"]}
    discrepancies = []
    for key, old in expected.items():
        current = observed[key]
        assert current["ref"] == old["ref"]
        assert current["scores_final"] is True
        if tuple(current["scores"]) != effective_scores(old):
            # Исходный рабочий срез содержит эту ошибку импорта, свежий fixture
            # уже нет. Никакое другое расхождение не объявляется допустимым.
            assert key == (SOURCE, "a49cd26cc30d4695ad2d:5")
            assert current["scores"] == [78, 78]
            assert current["outcomes"] == ["draw", "draw"]
            assert effective_scores(old) == (90, 102)
            discrepancies.append(key)
            corrected_matches[old["ref"]].update(scores=current["scores"], scores_final=True)
        for field in PARITY_FIELDS:
            assert current.get(field) == old.get(field), (key, field)
    expected_tables = {row["ref"]: row for row in metadata["standings"]}
    actual_tables = {row["ref"]: row for row in actual["standings"]}
    assert len(actual_tables) == 6
    assert sum(len(row["rows"]) for row in actual_tables.values()) == 34
    for ref, old in expected_tables.items():
        for field, value in old.items():
            assert actual_tables[ref][field] == value, (ref, field)
    parity = actual["parity"]
    assert parity["matched_keys"] == 742
    assert parity["missing_keys"] == parity["extra_keys"] == []
    assert parity["duplicate_carrier_keys"] == parity["duplicate_database_keys"] == []
    assert len(parity["score_discrepancies"]) == len(discrepancies)
    corrected_metadata["player_aliases"] = actual["player_aliases"]
    archive = build_archive(actual)
    assert archive == build_archive(corrected_metadata)
    assert len(archive["tournaments"]) == 14
    assert len(archive["players"]) == 108
    assert len(archive["series"]) == 88
    assert sum(row["source_type"] == "series" for row in archive["series"]) == 79
    for field in ("summary", "tournaments", "seasons", "formats", "leaders", "sources", "review"):
        assert build_statistics(actual)[field] == build_statistics(corrected_metadata)[field], field
    assert metadata == original
    assert acme_from_db(path, metadata) == actual
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before


def test_real_partial_roster_baseline_is_preserved_without_seat_guessing(real_acme_copy):
    path, metadata = real_acme_copy
    actual = acme_from_db(path, metadata)
    assert actual["parity"]["roster_coverage"] == {
        "incomplete_sides": 695, "incomplete_matches": 526,
        "missing_player_slots": 746, "partial_sides": 124,
    }
    con = store.connect(path)
    try:
        people = _player_index(con)
        shifted = 0
        for side_id, label in con.execute(
            "select s.id,s.label from match_sides s join matches m on m.id=s.match_id where m.source=?", (SOURCE,)
        ):
            source_seats = {people.get(store.fold(clean_alias(name.strip()))): index
                            for index, name in enumerate(label.split("&"))}
            for player_id, seat in con.execute("select player_id,seat_index from side_players where side_id=?", (side_id,)):
                shifted += source_seats.get(player_id) != seat
        assert shifted == 71
    finally:
        con.close()
    originals = {row["ref"]: row for row in metadata["matches"] if not row.get("review")}
    assert all(row["sides"] == originals[row["ref"]]["sides"] for row in actual["matches"])


def test_real_reader_without_carrier_retains_matches_protocols_links_and_tables(real_acme_copy):
    path, metadata = real_acme_copy
    with_metadata = acme_from_db(path, metadata)
    without_metadata = acme_from_db(path)
    for left, right in zip(with_metadata["matches"], without_metadata["matches"]):
        for field in ("source", "source_ref", "ref", "sides", "scores", "note", "source_text", "links"):
            assert left[field] == right[field]
    assert len(without_metadata["matches"]) == 742
    assert len(without_metadata["standings"]) == 6
    assert sum(len(row["rows"]) for row in without_metadata["standings"]) == 34
    assert len({row["series_ref"] for row in without_metadata["matches"] if row["series_ref"]}) == 37
    assert without_metadata["report"] == without_metadata["review_matches"] == []


def test_missing_database_is_not_created_or_replaced_by_json(tmp_path):
    missing = tmp_path / "missing.db"
    with pytest.raises(FileNotFoundError, match="Нет базы ACME"):
        acme_from_db(missing, {"matches": [match()]})
    assert not missing.exists()


def test_unknown_names_and_alias_spelling_survive_partial_side_players(acme_db):
    path, metadata = acme_db
    original = copy.deepcopy(metadata)
    data = acme_from_db(path, metadata)
    current = next(row for row in data["matches"] if row["ref"] == "g1")
    assert current["sides"] == [["UnknownFirst", "Alias"], ["Other", "UnknownLast"]]
    assert current["format"] == "2x2"
    assert current["scores"] == [100, 30]
    assert current["links"] == metadata["matches"][0]["links"]
    assert current["source_text"] == metadata["matches"][0]["source_text"]
    players = {row["player"]: row for row in build_archive(data)["players"]}
    assert players["UnknownFirst"]["identity_status"] == "ник не подтверждён"
    assert players["Alias"]["canonical_player"] == "Known"
    assert len(data["review_matches"]) == 1
    assert all(not row.get("review") for row in data["matches"])
    assert build_statistics(data)["review"]["matches"] == 1
    assert metadata == original


def test_carrier_cannot_override_current_match_or_resurrect_absent_match(acme_db):
    path, metadata = acme_db
    poisoned = copy.deepcopy(metadata)
    poisoned["matches"][0].update(scores=[999, 0], sides=[["Ghost"], ["Ghost 2"]],
                                  tournament="Чужой турнир", phase="overtime", technical=True,
                                  note="999:0", source_text="Подмена", links=[])
    poisoned["matches"].append(match("absent"))
    current = acme_from_db(path, poisoned)["matches"]
    assert len(current) == 3
    assert current[0]["scores"] == [100, 30]
    assert current[0]["sides"] == metadata["matches"][0]["sides"]
    for key in ("tournament", "phase", "technical", "note", "source_text", "links"):
        assert current[0][key] == metadata["matches"][0][key]


def test_editor_score_roster_and_links_replace_live_values_not_protocol(acme_db):
    path, metadata = acme_db
    row = acme_from_db(path, metadata)["matches"][0]
    con = edit.connect(path)
    try:
        edit.set_score(con, row["id"], 55, 99, "тест")
        edit.set_players(con, row["id"], ["Other", "Known"], "тест")
        edit.set_source(con, row["id"], "тест", links=[["wiki", "https://example.com/protocol"]])
    finally:
        con.close()
    current = acme_from_db(path, metadata)["matches"][0]
    assert current["scores"] == [55, 99]
    assert current["outcomes"] == ["loss", "win"]
    assert current["sides"] == [["Other"], ["Known"]]
    assert current["format"] == "1x1"
    assert current["links"] == [["wiki", "https://example.com/protocol"]]
    assert current["source_text"] == row["source_text"]
    assert (current["source"], current["source_ref"]) == (SOURCE, "g1")


def test_db_standings_keep_raw_appearance_but_do_not_ignore_current_values(acme_db):
    path, metadata = acme_db
    table = acme_from_db(path, metadata)["standings"][0]
    assert table["rows"] == metadata["standings"][0]["rows"]
    con = store.connect(path)
    con.execute("update standing_rows set points=25,point_diff=250")
    con.commit()
    con.close()
    current = acme_from_db(path, metadata)["standings"][0]
    assert current["rows"][0]["points"] == 25
    assert current["rows"][0]["point_diff"] == 250
    assert current["rows"][0]["label"] == "UnknownFirst & Alias"
    assert current["source_text"] == "Исходная таблица"
    assert current["source_url"] == "https://vk.com/page-66162180_p1"


def test_hidden_void_and_scheduled_are_excluded_but_duplicate_of_is_not(acme_db):
    path, metadata = acme_db
    con = store.connect(path)
    ids = dict(con.execute("select source_ref,id from matches"))
    con.execute("update matches set hidden_by=? where id=?", (ids["g1"], ids["final:1"]))
    con.execute("update matches set status='void' where id=?", (ids["final:2"],))
    con.execute("update matches set duplicate_of=? where id=?", (ids["final:2"], ids["g1"]))
    con.commit()
    assert [row["ref"] for row in acme_from_db(path, metadata)["matches"]] == ["g1"]
    con.execute("update matches set status='scheduled' where id=?", (ids["g1"],))
    con.commit()
    con.close()
    assert acme_from_db(path, metadata)["matches"] == []


def test_unlinked_labels_are_kept_and_broken_sides_fail_without_json_fallback(acme_db):
    path, metadata = acme_db
    con = store.connect(path)
    con.execute("delete from side_players")
    con.commit()
    assert acme_from_db(path, metadata)["matches"][0]["sides"] == metadata["matches"][0]["sides"]
    con.execute("delete from match_sides where side_index=1")
    con.commit()
    con.close()
    with pytest.raises(ValueError, match="нужны стороны 0 и 1"):
        acme_from_db(path, metadata)


def test_missing_labels_fall_back_to_linked_players_and_roster_has_priority(acme_db):
    path, metadata = acme_db
    con = store.connect(path)
    con.execute("update match_sides set label=null where match_id=(select id from matches where source_ref='final:1')")
    con.execute("update match_sides set roster='Новый & Неизвестный' where match_id=(select id from matches where source_ref='g1') and side_index=0")
    con.commit()
    con.close()
    rows = {row["ref"]: row for row in acme_from_db(path, metadata)["matches"]}
    assert rows["final:1"]["sides"] == [["Known"], ["Other"]]
    assert rows["g1"]["sides"][0] == ["Новый", "Неизвестный"]


def test_editor_rows_in_acme_tournament_are_visible_and_unrelated_basketball_is_not(acme_db):
    path, metadata = acme_db
    con = store.connect(path)
    original_id = con.execute("select id from matches where source_ref='g1'").fetchone()[0]
    con.execute("""insert into matches(tournament_id,stage_id,source,row_set,order_in_source,manual)
                   select tournament_id,stage_id,'editor',row_set,100,1 from matches where id=?""", (original_id,))
    fresh = con.execute("select last_insert_rowid()").fetchone()[0]
    con.execute("""insert into match_sides(match_id,side_index,score,outcome,label)
                   select ?,side_index,score,outcome,label from match_sides where match_id=?""", (fresh, original_id))
    con.execute("insert into tournaments(discipline_id,season,kind,name) values (2,'Демо','league','Демо')")
    demo = con.execute("select last_insert_rowid()").fetchone()[0]
    con.execute("insert into stages(tournament_id,name,order_index) values (?,'Демо',0)", (demo,))
    stage = con.execute("select last_insert_rowid()").fetchone()[0]
    con.execute("insert into matches(tournament_id,stage_id,source) values (?,?,'demo')", (demo, stage))
    con.commit()
    con.close()
    current = acme_from_db(path, metadata)["matches"]
    assert len(current) == 4
    assert (current[-1]["source"], current[-1]["source_ref"], current[-1]["ref"]) == ("editor", None, f"db:{fresh}")


def test_changed_series_membership_cannot_restore_old_grouping_from_metadata(acme_db):
    path, metadata = acme_db
    con = store.connect(path)
    con.execute("insert into series(tournament_id,name) select tournament_id,'Новая серия' from matches where source_ref='final:2'")
    fresh = con.execute("select last_insert_rowid()").fetchone()[0]
    con.execute("update matches set series_id=? where source_ref='final:2'", (fresh,))
    con.commit()
    con.close()
    finals = [row for row in acme_from_db(path, metadata)["matches"] if row["stage"] == "Финал"]
    assert len({row["series_ref"] for row in finals}) == 2
    assert all(row["series_ref"].startswith("db-series:") for row in finals)


def test_legacy_overtime_discrepancy_is_reported_without_reinterpreting_database(acme_db):
    path, metadata = acme_db
    con = store.connect(path)
    match_id = con.execute("select id from matches where source_ref='final:2'").fetchone()[0]
    con.execute("update matches set phase='overtime',note='78:78 (12:24 ОТ)' where id=?", (match_id,))
    con.execute("update match_sides set score=78,outcome='draw' where match_id=?", (match_id,))
    con.commit()
    con.close()
    metadata["matches"][2].update(scores=[78, 78], phase="overtime", note="78:78 (12:24 ОТ)")
    data = acme_from_db(path, metadata)
    row = next(row for row in data["matches"] if row["id"] == match_id)
    assert row["scores"] == [78, 78]
    assert row["outcomes"] == ["draw", "draw"]
    assert row["score_origin"] == "db_sides"
    assert effective_scores(row) == (78, 78)
    discrepancy = data["parity"]["score_discrepancies"][0]
    assert discrepancy["match_id"] == match_id
    assert discrepancy["source_ref"] == "final:2"
    assert discrepancy["database_scores"] == [78, 78]
    assert discrepancy["database_outcomes"] == ["draw", "draw"]
    assert discrepancy["source_scores"] == [78, 78]
    assert discrepancy["source_effective_scores"] == [90, 102]
    assert discrepancy["source_note"] == discrepancy["database_note"] == "78:78 (12:24 ОТ)"
    assert discrepancy["manual"] is False
    con = edit.connect(path)
    edit.set_score(con, match_id, 70, 70, "тест")
    con.close()
    row = next(row for row in acme_from_db(path, metadata)["matches"] if row["id"] == match_id)
    assert row["scores"] == [70, 70]
    assert effective_scores(row) == (70, 70)
    assert row["score_origin"] == "db_sides"


def test_pg_path_is_passed_to_store_and_portable_queries_accept_pg_rows(acme_db, monkeypatch):
    path, metadata = acme_db
    expected = acme_from_db(path, metadata)
    backend = sqlite3.connect(path)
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
        closed = False

        def execute(self, sql, params=()):
            if sql.startswith("SET TRANSACTION"):
                assert sql == "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"
                statements.append((sql, {}))
                return backend.execute("BEGIN")
            translated, named = pg.bind(sql, params)
            assert translated.lower().startswith("select")
            assert "?" not in translated
            statements.append((translated, named))
            return Cursor(backend.execute(sql, params))

        def rollback(self):
            statements.append(("ROLLBACK", {}))
            backend.rollback()

        def close(self):
            self.closed = True
            backend.close()

    connection = Connection()
    dsn = "postgresql://test-only.invalid/acme"

    def connect(target):
        assert target == dsn
        return connection

    monkeypatch.setattr(store, "connect", connect)
    assert acme_from_db(dsn, metadata) == expected
    assert statements[0][0] == "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"
    assert len([sql for sql, _ in statements if sql.lower().startswith("select")]) == 7
    assert statements[-1][0] == "ROLLBACK"
    assert connection.closed


def test_public_refs_do_not_shadow_source_prefixes_or_db_fallbacks(acme_db):
    """Префикс не защищает от исходного ключа, уже содержащего такой же префикс."""
    path, metadata = acme_db
    added = [(10001, "editor", "g1"), (10002, SOURCE, "editor:g1"),
             (10003, SOURCE, "db:10001"), (10004, SOURCE, "db:10001:1"),
             (10005, "editor", None), (10006, SOURCE, "db:10005")]
    with closing(store.connect(path)) as con:
        for match_id, source, ref in added:
            con.execute("""insert into matches(id,tournament_id,stage_id,source,source_ref)
                           select ?,tournament_id,stage_id,?,? from matches where source=? and source_ref='g1'""",
                        (match_id, source, ref, SOURCE))
            con.execute("""insert into match_sides(match_id,side_index,score,outcome,label)
                           select ?,side_index,score,outcome,label from match_sides
                           where match_id=(select id from matches where source=? and source_ref='g1')""",
                        (match_id, SOURCE))
        con.commit()
        rows = acme_from_db(path, metadata)["matches"]
        refs = {row["id"]: row["ref"] for row in rows}
        assert len(set(refs.values())) == len(refs) == 9
        for match_id, source, ref in added:
            if source == SOURCE:
                assert refs[match_id] == ref
        con.execute("update matches set order_in_source=-id")
        con.commit()
    assert {row["id"]: row["ref"] for row in acme_from_db(path, metadata)["matches"]} == refs


def test_all_reader_queries_share_the_initial_wal_snapshot(acme_db, monkeypatch):
    """Матчи, ссылки, таблицы и алиасы не смешиваются с commit другого соединения."""
    path, metadata = acme_db
    before = acme_from_db(path, metadata)
    with closing(sqlite3.connect(path)) as writer, closing(sqlite3.connect(path)) as reader:
        writer.execute("PRAGMA journal_mode=WAL")
        fired = []

        def update_after_matches(sql):
            if "from match_sides s join matches m" in sql.lower() and not fired:
                fired.append(True)
                with writer:
                    writer.execute("update matches set phase='overtime'")
                    writer.execute("update match_sides set score=score+10")
                    writer.execute("update match_links set url='https://example.invalid/new'")
                    writer.execute("update standing_rows set points=99")
                    writer.execute("update player_aliases set alias='Новый алиас'")

        reader.set_trace_callback(update_after_matches)
        with monkeypatch.context() as patch:
            patch.setattr(store, "connect", lambda target: reader)
            assert acme_from_db(path, metadata) == before
        assert fired == [True]
    after = acme_from_db(path, metadata)
    assert after["matches"][0]["phase"] == "overtime"
    assert after["matches"][0]["scores"] == [110, 40]
    assert after["standings"][0]["rows"][0]["points"] == 99
    assert after["player_aliases"] == {"Known": ["Новый алиас"]}


def test_reader_failure_rolls_back_and_closes_its_snapshot(acme_db, monkeypatch):
    """Сбой проверки состава тоже освобождает читающую транзакцию без commit."""
    path, metadata = acme_db
    with closing(store.connect(path)) as con:
        con.execute("delete from match_sides where side_index=1")
        con.commit()
    backend = sqlite3.connect(path)
    statements = []
    backend.set_trace_callback(statements.append)

    class Connection:
        def __getattr__(self, name):
            return getattr(backend, name)

        def close(self):
            backend.close()
            statements.append("CLOSE")

    monkeypatch.setattr(store, "connect", lambda target: Connection())
    with pytest.raises(ValueError, match="нужны стороны 0 и 1"):
        acme_from_db(path, metadata)
    assert statements[0] == "BEGIN"
    assert statements[-2:] == ["ROLLBACK", "CLOSE"]
    assert not any(sql.upper().startswith(("COMMIT", "INSERT", "UPDATE", "DELETE")) for sql in statements)

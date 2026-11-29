import json
import subprocess
import sys
from pathlib import Path

from db import build_db, store
from db.import_acme_basketball import BATCH, import_carrier


def game(ref="g1", sides=None, scores=(100, 30), **extra):
    value = {
        "ref": ref, "tournament": "ACME Test Cup", "season": "Test Season", "kind": "cup",
        "format": "1x1", "stage": "Регулярный сезон", "league": "Top", "tour": "1 тур",
        "sides": sides or [["Known"], ["Other"]], "scores": scores, "phase": "regular",
        "technical": False, "overtime_score": None, "series_ref": None, "game_index": None,
        "source_locator": "topic-1#post2", "source_page": "topic-1", "source_text": "Known vs Other 100:30",
        "note": "", "played_on": None, "links": [("vk_post", "https://vk.com/topic-66162180_1#post2")],
    }
    value.update(extra)
    return value


def carrier(matches=None, standings=None):
    return {"version": 1, "matches": matches or [], "standings": standings or [], "report": []}


def seed(con):
    con.execute("insert into disciplines(id,slug,name) values (2,'basketball','Баскетбол')")
    con.execute("insert into players(slug,nick) values ('known','Known'),('other','Other')")
    con.execute("insert into player_aliases(alias,player_id,source) values ('Alias',1,'name_tables')")
    con.commit()


def counts(con):
    return {
        "matches": con.execute("select count(*) from matches").fetchone()[0],
        "standings": con.execute("select count(*) from standings").fetchone()[0],
        "rows": con.execute("select count(*) from standing_rows").fetchone()[0],
        "links": con.execute("select count(*) from match_links").fetchone()[0],
    }


def test_direct_cli_dry_run_imports_project_and_leaves_database_empty(tmp_path):
    path = tmp_path / "nst.db"
    con = build_db.open_db(path)
    seed(con)
    con.close()
    data = tmp_path / "carrier.json"
    data.write_text(json.dumps(carrier([game()]), ensure_ascii=False), encoding="utf-8")
    root = Path(__file__).resolve().parent.parent
    run = subprocess.run([sys.executable, str(root / "db/import_acme_basketball.py"),
                          "--db", str(path), "--carrier", str(data), "--dry-run"],
                         cwd=root, capture_output=True, text=True, encoding="utf-8")
    assert run.returncode == 0, run.stderr
    assert "ACME dry-run: new 1" in run.stdout
    con = store.connect(path)
    assert counts(con) == {"matches": 0, "standings": 0, "rows": 0, "links": 0}
    con.close()


def test_import_writes_team_match_and_standings_without_changing_elo(tmp_path):
    path = tmp_path / "nst.db"
    con = build_db.open_db(path)
    seed(con)
    standing = {"ref": "s1", "tournament": "ACME Test Cup", "season": "Test Season", "kind": "cup",
                "stage": "Регулярный сезон", "league": "Top", "source_page": "wiki/test.html",
                "source_locator": "Top", "source_text": "table", "rows": [
                    {"rank": "1", "label": "Known & Other", "games": "2", "wins": "2", "losses": "0", "points": "4"},
                    {"rank": "2", "label": "Third & Fourth", "games": "2", "wins": "0", "losses": "2", "points": "0"},
                ]}
    result = import_carrier(con, carrier([game(format="2x2", sides=[["Known", "Other"], ["Third", "Fourth"]])], [standing]))
    con.commit()
    assert result["new"] == 1
    assert counts(con) == {"matches": 1, "standings": 1, "rows": 2, "links": 1}
    row = con.execute("select t.discipline_id,m.in_rating_pool,m.source_ref from matches m join tournaments t on t.id=m.tournament_id").fetchone()
    assert tuple(row) == (2, 0, "g1")
    labels = con.execute("select label from match_sides order by side_index").fetchall()
    assert [r[0] for r in labels] == ["Known & Other", "Third & Fourth"]
    seats = con.execute("select seat_index from side_players order by seat_index").fetchall()
    assert [r[0] for r in seats] == [0, 1]
    composed = con.execute("select count(*) from standing_row_players").fetchone()[0]
    assert composed == 2


def test_technical_result_marks_withdrawn_side_as_not_counted(tmp_path):
    path = tmp_path / "nst.db"
    con = build_db.open_db(path)
    seed(con)
    import_carrier(con, carrier([game(sides=[["Known"], ["Other"]], scores=(0, 100), technical=True)]))
    con.commit()
    outcomes = con.execute("select outcome from match_sides order by side_index").fetchall()
    assert [row[0] for row in outcomes] == ["none", "win"]
    status = con.execute("select status from matches").fetchone()[0]
    assert status == "technical"


def test_unknown_player_keeps_label_and_does_not_create_card(tmp_path):
    path = tmp_path / "nst.db"
    con = build_db.open_db(path)
    seed(con)
    before = con.execute("select count(*) from players").fetchone()[0]
    import_carrier(con, carrier([game(sides=[["Unknown_ACME"], ["Other"]])]))
    con.commit()
    assert con.execute("select count(*) from players").fetchone()[0] == before
    side = con.execute("select label,score from match_sides where side_index=0").fetchone()
    assert tuple(side) == ("Unknown_ACME", 100)
    queued = con.execute("select count(*) from incoming where batch=? and source_ref like 'unknown-player:%'", (BATCH,)).fetchone()[0]
    assert queued == 1


def test_alias_resolves_to_existing_player(tmp_path):
    path = tmp_path / "nst.db"
    con = build_db.open_db(path)
    seed(con)
    import_carrier(con, carrier([game(sides=[["Alias"], ["Other"]])]))
    con.commit()
    player_id = con.execute("select player_id from side_players sp join match_sides s on s.id=sp.side_id where s.side_index=0").fetchone()[0]
    assert player_id == 1


def test_second_import_is_idempotent_and_keeps_stable_refs(tmp_path):
    path = tmp_path / "nst.db"
    con = build_db.open_db(path)
    seed(con)
    data = carrier([game()])
    first = import_carrier(con, data)
    con.commit()
    second = import_carrier(con, data)
    con.commit()
    assert first == second == {"new": 1, "matched": 0, "changed": 0, "skipped": 0,
                               "duplicates": 0, "ambiguous": 0, "standings": 0, "review": 0}
    assert counts(con)["matches"] == 1
    assert con.execute("select count(*) from incoming").fetchone()[0] == 0


def test_second_import_removes_children_even_when_sqlite_foreign_keys_are_off(tmp_path):
    path = tmp_path / "nst.db"
    con = build_db.open_db(path)
    seed(con)
    con.execute("pragma foreign_keys=off")
    data = carrier([game()])
    import_carrier(con, data)
    con.commit()
    second = import_carrier(con, data)
    con.commit()
    assert second["new"] == 1
    assert counts(con) == {"matches": 1, "standings": 0, "rows": 0, "links": 1}
    assert con.execute("select count(*) from match_sides").fetchone()[0] == 2
    assert con.execute("select count(*) from side_players").fetchone()[0] == 2


def test_manual_match_survives_and_different_source_score_goes_to_incoming(tmp_path):
    path = tmp_path / "nst.db"
    con = build_db.open_db(path)
    seed(con)
    import_carrier(con, carrier([game()]))
    con.commit()
    con.execute("update matches set manual=1,note='ручная правка'")
    con.commit()
    result = import_carrier(con, carrier([game(scores=(99, 31), source_text="источник спорит")]))
    con.commit()
    assert result["ambiguous"] == 1
    assert con.execute("select note from matches").fetchone()[0] == "ручная правка"
    conflict = con.execute("select verdict,payload from incoming where batch=?", (BATCH,)).fetchone()
    assert conflict[0] == "conflict"
    assert "99:31" in conflict[1]


def test_overtime_import_stores_final_scores_and_uses_them_for_outcomes(tmp_path):
    cases = [
        ((78, 78), None, "78:78 (12:24 ОТ)"),
        ((78, 78), (12, 24), "78:78 (12:24 ОТ)"),
        ((100, 96), (81, 81), "100:96 OT (81:81)"),
    ]
    for index, (scores, overtime_score, note) in enumerate(cases):
        path = tmp_path / f"nst-{index}.db"
        con = build_db.open_db(path)
        seed(con)
        match = game(
            ref=f"ot-{index}", scores=scores, overtime_score=overtime_score,
            phase="overtime", note=note, source_text=note,
            series_ref=f"ot-series-{index}", game_index=1,
        )
        import_carrier(con, carrier([match]))
        con.commit()
        stored = con.execute(
            "select score,outcome from match_sides order by side_index"
        ).fetchall()
        assert [tuple(row) for row in stored] == [
            (90 if index < 2 else 100, "loss" if index < 2 else "win"),
            (102 if index < 2 else 96, "win" if index < 2 else "loss"),
        ]
        detail = con.execute("select series_detail from matches").fetchone()[0]
        assert detail == ("90:102" if index < 2 else "100:96")
        con.close()


def test_unresolved_overtime_is_queued_instead_of_writing_an_invalid_draw(tmp_path):
    path = tmp_path / "nst.db"
    con = build_db.open_db(path)
    seed(con)
    match = game(
        scores=(78, 78), phase="overtime", note="78:78", source_text="78:78"
    )
    result = import_carrier(con, carrier([match]))
    con.commit()
    assert result["new"] == 0
    assert result["ambiguous"] == 1
    assert counts(con)["matches"] == 0
    queued = con.execute(
        "select verdict,payload from incoming where batch=? and source_ref=?", (BATCH, "g1")
    ).fetchone()
    assert queued[0] == "conflict"
    assert "overtime" in queued[1]
    con.close()


def test_two_series_keep_their_own_leg_details(tmp_path):
    path = tmp_path / "nst.db"
    con = build_db.open_db(path)
    seed(con)
    games = [
        game(ref="a1", series_ref="series-a", game_index=1, scores=(75, 70)),
        game(ref="a2", series_ref="series-a", game_index=2, scores=(80, 78)),
        game(ref="b1", series_ref="series-b", game_index=1, scores=(60, 55)),
    ]
    import_carrier(con, carrier(games))
    con.commit()
    details = dict(con.execute("select source_ref,series_detail from matches").fetchall())
    assert details == {"a1": "75:70, 80:78", "a2": "75:70, 80:78", "b1": "60:55"}


def test_dry_run_rolls_back_every_write(tmp_path):
    path = tmp_path / "nst.db"
    con = build_db.open_db(path)
    seed(con)
    before = counts(con)
    result = import_carrier(con, carrier([game()]), dry_run=True)
    assert result["new"] == 1
    assert counts(con) == before
    assert con.execute("select count(*) from tournaments").fetchone()[0] == 0


def test_source_conflict_is_not_written_as_fact(tmp_path):
    path = tmp_path / "nst.db"
    con = build_db.open_db(path)
    seed(con)
    result = import_carrier(con, carrier([game(review="source_conflict")]))
    con.commit()
    assert result["ambiguous"] == 1
    assert counts(con)["matches"] == 0
    payload = json.loads(con.execute("select payload from incoming where batch=?", (BATCH,)).fetchone()[0])
    assert payload["reason"] == "source_conflict"

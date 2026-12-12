import json
from pathlib import Path

import portal.acme_archive as acme_archive
from portal.acme_archive import build_archive
from portal.acme_stats import build_statistics

ROOT = Path(__file__).resolve().parent.parent


def game(ref, tournament, season, stage, sides, scores, **extra):
    value = {
        "ref": ref, "tournament": tournament, "season": season,
        "kind": "league", "format": f"{len(sides[0])}x{len(sides[0])}",
        "stage": stage, "league": None, "tour": None, "sides": sides,
        "scores": scores, "phase": "regular", "technical": False,
        "overtime_score": None, "series_ref": None, "game_index": None,
        "source_page": "topic-1", "source_locator": f"topic-1#{ref}",
        "source_text": "protocol", "note": "", "played_on": None,
        "links": [["vk_post", "https://vk.com/topic-66162180_1"]],
    }
    value.update(extra)
    return value


def series(ref, tournament, stage, left, right, wins, scores):
    legs = ", ".join(f"{own}:{other}" for own, other in scores)
    return [
        game(f"{ref}:{index}", tournament, "Season 1", stage, [[left], [right]], score,
             series_ref=ref, game_index=index,
             note=f"{left} vs {right} - {wins[0]}:{wins[1]} ({legs})")
        for index, score in enumerate(scores, start=1)
    ]


def complete_carrier():
    matches = [
        game("regular", "ACME Cup", "Season 1", "Регулярный сезон", [["A"], ["E"]], (80, 70)),
        *series("q1", "ACME Cup", "1/4 финала", "A", "B", (2, 1), [(90, 80), (70, 80), (100, 90)]),
        *series("q2", "ACME Cup", "1/4 финала", "C", "D", (2, 0), [(91, 81), (92, 82)]),
        *series("s1", "ACME Cup", "1/2 финала", "A", "C", (2, 1), [(90, 80), (70, 80), (100, 90)]),
        *series("f1", "ACME Cup", "Финал", "A", "E", (2, 0), [(95, 85), (96, 86)]),
    ]
    # Финал намеренно разорван: E не вышел из полуфинала.
    return {"version": 1, "matches": matches, "standings": [], "report": []}


def test_archive_groups_every_public_match_under_stable_tournament():
    data = complete_carrier()
    archive = build_archive(data)
    assert len(archive["tournaments"]) == 1
    tournament = archive["tournaments"][0]
    assert tournament["id"] == build_archive(data)["tournaments"][0]["id"]
    assert len(tournament["match_refs"]) == 11
    assert tournament["match_refs"][0] == "regular"
    assert tournament["facts"] == [
        {"label": "Матчей", "value": 11},
        {"label": "Формат", "value": "1×1"},
        {"label": "Серий", "value": 4},
        {"label": "Таблиц", "value": 0},
        {"label": "Даты", "value": "не указаны"},
    ]
    assert "11 проверенных матчей" in tournament["description"]
    assert "1×1" in tournament["description"]
    assert tournament["source_pages"] == ["topic-1"]


def test_series_ref_does_not_turn_regular_matches_into_playoff_series():
    regular = game(
        "regular:1", "ACME Cup", "Season 1", "Регулярный сезон", [["A"], ["B"]], (90, 80),
        series_ref="invalid-regular-series", game_index=1,
    )
    archive = build_archive({"matches": [regular]})
    assert archive["series"] == []
    assert archive["tournaments"][0]["match_refs"] == ["regular:1"]
    assert archive["tournaments"][0]["facts"][2] == {"label": "Серий", "value": 0}


def test_series_preserve_ordered_legs_and_only_recorded_winner():
    archive = build_archive(complete_carrier())
    quarter = next(row for row in archive["series"] if row["ref"] == "q1")
    assert quarter["legs"] == [
        {"index": 1, "ref": "q1:1", "scores": [90, 80]},
        {"index": 2, "ref": "q1:2", "scores": [70, 80]},
        {"index": 3, "ref": "q1:3", "scores": [100, 90]},
    ]
    assert quarter["aggregate"] == [2, 1]
    assert quarter["wins"] == [2, 1]
    assert quarter["winner"] == {"side": 0, "names": ["A"]}
    assert quarter["complete"] is True
    assert quarter["tournament_id"] == archive["tournaments"][0]["id"]


def test_bracket_preserves_rounds_without_inferring_winner_progression():
    data = complete_carrier()
    data["matches"] = [row for row in data["matches"] if row["ref"] != "regular"
                       and row.get("series_ref") not in ("s1", "f1")]
    data["matches"].extend(series("f1", "ACME Cup", "Финал", "A", "C", (2, 0), [(95, 85), (96, 86)]))
    bracket = build_archive(data)["tournaments"][0]["brackets"][0]
    assert [row["name"] for row in bracket["rounds"]] == ["1/4 финала", "Финал"]
    assert bracket["edges"] == []


def test_bracket_falls_back_to_series_when_progression_is_incomplete():
    bracket = build_archive(complete_carrier())["tournaments"][0]["brackets"][0]
    assert bracket["edges"] == []
    assert {ref for round_ in bracket["rounds"] for ref in round_["series"]} == {"q1", "q2", "s1", "f1"}


def test_player_dossiers_keep_aliases_unknown_identity_and_match_history():
    data = complete_carrier()
    data["matches"].append(game("alias", "ACME Cup", "Season 1", "Регулярный сезон", [["a"], ["B"]], (75, 65)))
    data["player_aliases"] = {"Alpha": ["a", "A"], "Beta": ["B"]}
    archive = build_archive(data)
    alpha = next(row for row in archive["players"] if row["player"] == "A")
    beta = next(row for row in archive["players"] if row["player"] == "B")
    assert alpha["aliases"] == ["a"]
    assert alpha["identity_status"] == "связан с каталогом"
    assert alpha["canonical_player"] == "Alpha"
    assert alpha["stats"]["matches"] == 9
    assert len(alpha["match_refs"]) == 9
    assert alpha["tournament_ids"] == [archive["tournaments"][0]["id"]]
    beta_rival = next(row for row in alpha["rivals"] if row["player"] == "B")
    assert beta_rival["matches"] == 3 and beta_rival["wins"] == 2
    assert beta["identity_status"] == "связан с каталогом"
    assert all(row["identity_status"] == "ник не подтверждён" for row in archive["players"]
               if row["player"] not in ("A", "B", "a"))


def test_wiki_leg_scores_are_not_misreported_as_series_aggregate():
    legs = [
        game("wiki:1", "Wiki Cup", "Season 1", "Финал", [["A"], ["B"]], (3, 0),
             series_ref="wiki", game_index=1, source_page="p1.html", note="3:0"),
        game("wiki:2", "Wiki Cup", "Season 1", "Финал", [["A"], ["B"]], (3, 1),
             series_ref="wiki", game_index=2, source_page="p1.html", note="3:1"),
        game("wiki:3", "Wiki Cup", "Season 1", "Финал", [["A"], ["B"]], (3, 2),
             series_ref="wiki", game_index=3, source_page="p1.html", note="3:2"),
    ]
    row = build_archive({"matches": legs})["series"][0]
    assert row["aggregate"] is None
    assert row["wins"] == [3, 0]
    assert row["winner"] == {"side": 0, "names": ["A"]}
    assert row["complete"] is True


def test_third_place_matches_are_first_class_playoff_entries():
    match = game("third", "ACME Cup", "Season 1", "матч за 3-е место", [["A"], ["B"]], (90, 80))
    row = build_archive({"matches": [match]})["series"][0]
    assert row["source_type"] == "match"
    assert row["round"] == "Серия за 3-е место"
    assert row["winner"] == {"side": 0, "names": ["A"]}


def test_bracket_and_rivals_do_not_merge_case_distinct_source_names():
    data = complete_carrier()
    data["matches"] = [row for row in data["matches"] if row.get("series_ref") not in ("s1", "f1")]
    data["matches"].extend(series("f1", "ACME Cup", "Финал", "a", "C", (2, 0), [(95, 85), (96, 86)]))
    data["matches"].append(game("case", "ACME Cup", "Season 1", "Регулярный сезон", [["A"], ["a"]], (70, 60)))
    archive = build_archive(data)
    assert archive["tournaments"][0]["brackets"][0]["edges"] == []
    alpha = next(row for row in archive["players"] if row["player"] == "A")
    lower = next(row for row in archive["players"] if row["player"] == "a")
    assert next(row for row in alpha["rivals"] if row["player"] == "a")["matches"] == 1
    assert next(row for row in lower["rivals"] if row["player"] == "A")["matches"] == 1


def test_bracket_does_not_infer_edges_from_confirmed_aliases():
    data = complete_carrier()
    data["matches"] = [row for row in data["matches"] if row.get("series_ref") not in ("s1", "f1")]
    data["matches"].extend(series("f1", "ACME Cup", "Финал", "a", "C", (2, 0), [(95, 85), (96, 86)]))
    data["player_aliases"] = {"Alpha": ["A", "a"]}
    bracket = build_archive(data)["tournaments"][0]["brackets"][0]
    assert bracket["edges"] == []


def test_source_block_reconstructs_series_and_normalizes_alternating_sides():
    legs = [
        game("source:1", "ACME Cup", "Season 1", "Финал", [["A"], ["B"]], (90, 80),
             source_locator="topic-1#post-1", note="A vs B - 90:80"),
        game("source:2", "ACME Cup", "Season 1", "Финал", [["B"], ["A"]], (70, 80),
             source_locator="topic-1#post-1", note="B vs A - 70:80"),
        game("source:3", "ACME Cup", "Season 1", "Финал", [["A"], ["B"]], (100, 90),
             source_locator="topic-1#post-1", note="A vs B - 100:90"),
    ]
    archive = build_archive({"matches": legs})
    assert len(archive["series"]) == 1
    row = archive["series"][0]
    assert row["match_refs"] == ["source:1", "source:2", "source:3"]
    assert row["legs"] == [
        {"index": 1, "ref": "source:1", "scores": [90, 80]},
        {"index": 2, "ref": "source:2", "scores": [80, 70]},
        {"index": 3, "ref": "source:3", "scores": [100, 90]},
    ]
    assert row["aggregate"] is None
    assert row["wins"] == [3, 0]
    assert row["winner"] == {"side": 0, "names": ["A"]}
    assert row["complete"] is True
    assert archive["tournaments"][0]["series_refs"] == [row["ref"]]
    assert build_statistics({"matches": legs})["summary"]["series"] == 1


def test_overtime_note_resolves_tied_regulation_score():
    match = game("ot", "ACME Cup", "Season 1", "Регулярный сезон", [["A"], ["B"]], (78, 78),
                 phase="overtime", note="78:78 (12:24 ОТ)")
    assert acme_archive.effective_scores(match) == (90, 102)
    archive = build_archive({"matches": [match]})
    assert all(row["stats"]["draws"] == 0 for row in archive["players"])
    assert next(row for row in archive["players"] if row["player"] == "B")["stats"]["wins"] == 1
    stats = build_statistics({"matches": [match]})
    assert stats["summary"]["total_points"] == 192
    assert stats["leaders"][0]["player"] == "B"
    assert stats["leaders"][0]["points_for"] == 102


def test_overtime_period_score_is_added_and_displayed_in_series_legs():
    match = game("ot-period", "ACME Cup", "Season 1", "Финал", [["A"], ["B"]], (78, 78),
                 phase="overtime", overtime_score=(12, 24), note="78:78 (12:24 ОТ)")
    assert acme_archive.effective_scores(match) == (90, 102)
    assert build_statistics({"matches": [match]})["summary"]["total_points"] == 192
    singleton = build_archive({"matches": [match]})["series"][0]
    assert singleton["legs"] == [{"index": 1, "ref": "ot-period", "scores": [90, 102]}]
    match.update(series_ref="ot-series", game_index=1)
    series = build_archive({"matches": [match]})["series"][0]
    assert series["legs"] == [{"index": 1, "ref": "ot-period", "scores": [90, 102]}]
    assert series["winner"] == {"side": 1, "names": ["B"]}


def test_final_database_scores_do_not_reapply_archival_overtime_to_manual_draw():
    match = game("manual-ot", "ACME Cup", "Season 1", "Финал", [["A"], ["B"]], (70, 70),
                 scores_final=True, phase="overtime", overtime_score=(12, 24),
                 note="78:78 (12:24 ОТ)")
    assert acme_archive.effective_scores(match) == (70, 70)
    assert build_statistics({"matches": [match]})["summary"]["total_points"] == 140
    archive = build_archive({"matches": [match]})
    assert archive["series"][0]["legs"][0]["scores"] == [70, 70]
    assert archive["series"][0]["winner"] is None
    assert all(row["stats"]["draws"] == 1 for row in archive["players"])


def test_real_carrier_builds_all_tournaments_matches_and_player_cards():
    carrier = json.loads((ROOT / "data/acme_basketball.json").read_text(encoding="utf-8"))
    carrier["player_aliases"] = {"Taeda": ["Таёда"]}
    archive = build_archive(carrier)
    assert len(archive["tournaments"]) == 14
    assert sum(len(row["match_refs"]) for row in archive["tournaments"]) == 742
    assert len(archive["players"]) == 108
    assert len(archive["series"]) == 88
    assert sum(row["source_type"] == "series" for row in archive["series"]) == 79
    covered = [ref for row in archive["series"] for ref in row["match_refs"]]
    playoffs = {game["ref"] for game in carrier["matches"]
                if not game.get("review") and acme_archive._is_playoff(game.get("stage"))}
    assert len(covered) == len(set(covered)) == len(playoffs)
    assert set(covered) == playoffs
    series_by_ref = {row["ref"]: row for row in archive["series"]}
    locators = {game["ref"]: game["source_locator"] for game in carrier["matches"]}
    def locator(ref):
        return locators[series_by_ref[ref]["match_refs"][0]]
    edges = {(locator(edge["from"]), locator(edge["to"]), edge["side"])
             for tournament in archive["tournaments"] for bracket in tournament["brackets"]
             for edge in bracket["edges"]}
    assert edges == {
        ("topic-33381890#post5105", "topic-33381890#post5106", 0),
        ("topic-33381890#post4930", "topic-33381890#post5106", 1),
        ("topic-49760776#post29710", "topic-49760776#post29728", 0),
        ("topic-49760776#post29691", "topic-49760776#post29728", 1),
        ("topic-40367869#post20386", "topic-40367869#post20598", 0),
        ("topic-40367869#post20424", "topic-40367869#post20598", 1),
    }
    wiki_series = [row for row in archive["series"] if row["source_type"] == "series"
                   and source_page_for_series(row, carrier).endswith(".html")]
    assert wiki_series and all(row["aggregate"] is None for row in wiki_series)
    final = [game for game in carrier["matches"]
             if game["tournament"] == "Tiny Toon/ACME All-Stars Season 7"
             and game.get("stage") == "высшая лига, финал"
             and {tuple(side) for side in game["sides"]} == {("Blade",), ("IMPACT",)}]
    final_refs = {game["ref"] for game in final}
    final_series = next(row for row in archive["series"] if final_refs <= set(row["match_refs"]))
    assert len(final) == len(final_series["match_refs"]) == 5
    assert final_series["wins"] == [2, 3]
    assert final_series["winner"] == {"side": 1, "names": ["IMPACT"]}
    assert final_series["complete"] is True


def source_page_for_series(row, carrier):
    match = next(game for game in carrier["matches"] if game["ref"] == row["match_refs"][0])
    return match.get("source_page") or ""


def test_removing_one_protocol_only_removes_its_reviewed_edge():
    carrier = json.loads((ROOT / "data/acme_basketball.json").read_text(encoding="utf-8"))
    carrier["matches"] = [game for game in carrier["matches"]
                          if game["source_locator"] != "topic-33381890#post4930"]
    cup = next(row for row in build_archive(carrier)["tournaments"] if row["name"] == "Two Bunnies, One Cup")
    assert len(cup["brackets"][0]["edges"]) == 1
    assert cup["brackets"][0]["edges"][0]["side"] == 0

"""Независимая приёмка №5: одна выборка, неизвестный счёт и сохранность фактов.

Тестовые БД создаются с нуля по schema.sql. Рабочий срез и источники турниров
не используются; подменяется только внешний сборщик профилей каталога игроков.
"""

import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from db import docs
from portal import elo, league_analytics, master_table, player_profiles, players_dataset
from portal import statistics_rules as rules

ROOT = Path(__file__).resolve().parents[1]


def sample_database(tmp_path, *, teams=False, status="played", phase="regular",
                    source=None, scores=(4, 2), outcomes=("win", "loss"),
                    series_detail=None, note=None, title="Контрольный турнир",
                    match_field="matches"):
    """Один вымышленный матч; метаданные задаются явно, не угадываются по счёту."""
    path = tmp_path / "контрольная.db"
    kind = "team" if teams else "special"
    source = source or f"{kind}_data"
    frame = {"id": "review_statistics", "title": title, match_field: []}
    keys = ["t1", "t2", "score"] if teams else ["p1", "p2", "score"]
    with sqlite3.connect(path) as con:
        con.executescript((ROOT / "db/schema.sql").read_text(encoding="utf-8"))
        con.execute("insert into disciplines(id,slug,name) values (1,'soccer','Футбол')")
        con.execute("insert into tournaments(id,discipline_id,season,kind,name) values (1,1,'Season 9',?,?)",
                    (kind, title))
        con.execute("insert into stages(id,tournament_id,name,order_index) values (1,1,'Контроль',0)")
        con.execute("insert into tournament_docs(id,kind,doc_key,title,payload,match_field,match_keys) "
                    "values (1,?,'review_statistics',?,?,?,?)",
                    (kind, title, json.dumps(frame, ensure_ascii=False), match_field, json.dumps(keys)))
        con.execute("insert into matches(id,tournament_id,stage_id,row_set,doc_id,status,phase,source,"
                    "source_ref,series_detail,note) values (1,1,1,?,1,?,?,?,?,?,?)",
                    (kind, status, phase, source, "review:one", series_detail,
                     note if note is not None else f"{scores[0]}:{scores[1]}"))
        members = (("A", "C"), ("B", "D")) if teams else (("A",), ("B",))
        for index, names in enumerate(members):
            side_id = index + 1
            con.execute("insert into match_sides(id,match_id,side_index,outcome,score,label) values (?,1,?,?,?,?)",
                        (side_id, index, outcomes[index], scores[index], " & ".join(names)))
            for seat, name in enumerate(names):
                player_id = con.execute("insert into players(slug,nick) values (?,?)", (name.lower(), name)).lastrowid
                con.execute("insert into side_players(side_id,player_id,seat_index) values (?,?,?)",
                            (side_id, player_id, seat))
    return path


def document_histories(path):
    """Настоящие читатели документов и перенос фактов, без compose_payload/сборки."""
    data = SimpleNamespace(special_tournaments=docs.special_from_db(path),
                           team_tournaments=docs.team_from_db(path), vk_sources_lookup={})
    rules.attach_database_facts(path, [], [], data)
    histories, _ = rules.build_player_records(data, [])
    return data, histories


@pytest.mark.parametrize("fields", [
    pytest.param({"status": "technical", "scores": (5, 0), "outcomes": ("win", "none")}, id="technical"),
    pytest.param({"series_detail": "4:2, 1:2, 3:0", "scores": (2, 1)}, id="series"),
    pytest.param({"title": "Контрольный турнир пенальти", "scores": (7, 6)}, id="penalties"),
    pytest.param({"note": "Победа A", "scores": (1, 0)}, id="unknown-goal-score"),
])
def test_catalog_does_not_publish_non_goal_scores_as_goals(tmp_path, monkeypatch, fields):
    """Тот же единственный футбольный результат не становится голами в другом каталоге."""
    path = sample_database(tmp_path, **fields)
    monkeypatch.setattr(players_dataset, "compose_payload", lambda _: {"profiles": []})
    dataset = players_dataset.build_players_dataset(path)
    card = next(player for player in dataset["players"] if player["nick"] == "A")
    totals = [card["career"], card["disciplines"][0], card["tournaments"][0]]
    assert [(row["goals_for"], row["goals_against"]) for row in totals] == [(0, 0)] * 3


def test_catalog_does_not_treat_a_scheduled_row_as_a_career_result(tmp_path, monkeypatch):
    """Расписание не понижает процент побед и не увеличивает число состоявшихся результатов."""
    path = sample_database(tmp_path, status="scheduled", scores=(None, None), outcomes=("none", "none"))
    monkeypatch.setattr(players_dataset, "compose_payload", lambda _: {"profiles": []})
    dataset = players_dataset.build_players_dataset(path)
    card = next(player for player in dataset["players"] if player["nick"] == "A")
    assert card["career"]["matches"] == 0


@pytest.mark.parametrize("scores", [(0, 0), (None, None)])
def test_technical_none_is_a_formal_loss_not_a_draw_or_missing_result(scores):
    """Технический none обозначает ТП стороны даже без выигравшего соперника."""
    assert players_dataset.get_match_result(*scores, "none", "technical") == ("ТП (ПОРАЖЕНИЕ)", "loss")


@pytest.mark.parametrize("teams", [False, True], ids=["special", "team"])
@pytest.mark.parametrize("status,note,scores", [
    pytest.param("played", "Победа A", (None, None), id="known-winner-unknown-goals"),
    pytest.param("technical", "ТП", (5, 0), id="technical-text"),
])
def test_known_document_result_survives_a_non_numeric_score(tmp_path, teams, status, note, scores):
    """Доказанный исход без счёта остаётся результатом, но никогда не даёт голов."""
    path = sample_database(tmp_path, teams=teams, status=status, note=note, scores=scores)
    _, histories = document_histories(path)
    assert len(histories["A"]) == 1
    assert len(histories["B"]) == 1
    stats = player_profiles.career_stats(histories["A"], {})
    assert (stats["total"], stats["wins"], stats["scored"], stats["goals_for"]) == (1, 1, 0, 0)


@pytest.mark.parametrize("teams", [False, True], ids=["special", "team"])
@pytest.mark.parametrize("phase,expected", [
    ("overtime", (True, False)), ("penalties", (False, True)),
    ("overtime_penalties", (True, True)),
])
def test_document_history_preserves_explicit_database_phase(tmp_path, teams, phase, expected):
    """OT/PK — факты строки БД, а не наличие второй пары чисел в старом тексте."""
    path = sample_database(tmp_path, teams=teams, phase=phase)
    _, histories = document_histories(path)
    assert len(histories["A"]) == 1
    row = histories["A"][0]
    assert (row["ot"], row["pk"]) == expected
    stats = player_profiles.career_stats(histories["A"], {})
    assert stats["clutch_wins"] == stats["clutch_total"] == 1


def test_headline_and_team_history_use_the_same_current_score(tmp_path):
    """После правки составной ячейки шапка и история читают одни актуальные голы."""
    path = sample_database(tmp_path, teams=True, match_field="playoff_matches", scores=(3, 2),
                           note="1:1 (PK 2:3)")
    data, histories = document_histories(path)
    assert [(m["score_for"], m["score_against"]) for m in histories["A"]] == [(3, 2)]
    payload = {"seasons": [], "profiles": [], "metadata": {}, "headline": {},
               "special_matches": [], "team_tournaments": data.team_tournaments}
    rules.apply_public_statistics(payload)
    assert payload["headline"]["goals"] == 5


def test_known_cup_conflict_is_not_reintroduced_as_a_numeric_hof_fact():
    """Числа наград не должны противоречить собственному статусу «неизвестно»."""
    profile = {"player": "RVD (МГБ)"}
    player_profiles.apply_status_badges(profile, profile["player"], False, True)
    payload = {"profiles": [profile], "statistics_policy": {}, "seasons": [
        {"name": "Season 5", "cup_winner": "RVD (МГБ)"},
        {"name": "Season 7", "cup_winner": "RVD (МГБ)", "podium": {"cup_winner": "ectoPower"}},
    ]}
    rules.apply_known_achievements(payload)
    assert profile["cup_titles"] == 1
    assert payload["statistics_policy"]["achievement_conflicts"]
    assert "двукратный обладатель Кубка Лиги (S5 и S7)" not in profile["hof_reason"]


def test_identical_canonical_and_profile_samples_have_identical_goal_math():
    """Положительный контроль: рейтинг, карьера и сезон при совпавшем охвате согласованы."""
    matches = []
    for index, fields in enumerate([
        {"s1": 4, "s2": 2, "outcome": ["win", "loss"]},
        {"s1": 0, "s2": 0, "outcome": ["draw", "draw"]},
        {"s1": 3, "s2": 0, "outcome": ["win", "loss"], "is_series": True},
        {"s1": 1, "s2": 1, "outcome": ["loss", "win"], "ot": True, "pk": True},
    ]):
        matches.append({"p1": "A", "p2": "B", "season": "Season 9", "status": "played",
                        "league": "Средняя", "tournament": "Контроль", "order_in_source": index,
                        **fields, "outcome_a": fields["outcome"][0], "outcome_b": fields["outcome"][1]})
    data = SimpleNamespace(special_tournaments=[], team_tournaments=[], vk_sources_lookup={})
    histories, _ = rules.build_player_records(data, matches)
    stats = player_profiles.career_stats(histories["A"], {})
    master = master_table.build_payload(matches)
    profile = next(row for row in master["power_rankings"] if row["player"] == "A")
    assert (stats["total"], stats["scored"], stats["wins"], stats["losses"], stats["draws"]) == (4, 3, 2, 1, 1)
    assert (stats["goals_for"], stats["goals_against"], stats["clean_sheets"]) == (5, 3, 1)
    assert (profile["goals_for"], profile["goals_against"], profile["clean_sheets"]) == (5, 3, 1)
    assert master["metadata"]["total_goals_recorded"] == 8
    seasonal = {"player": "A", "avatar": "favicon.svg", "match_history": histories["A"]}
    assert league_analytics.top_scorers([seasonal])[0]["goals_for"] == 5
    assert league_analytics.clean_sheet_leaders([seasonal]) == []  # 0:0 не сухая победа.
    ratings, games, calibration = {}, {}, {}
    for match in elo.order_matches(matches):
        ratings["A"], ratings["B"] = elo.play(match, ratings, games, calibration)
    assert master_table.replay(matches).elo == ratings


def test_team_goals_are_side_participation_and_opponent_remains_a_side(tmp_path):
    """2×2 даёт участникам счёт стороны, но не превращает пару в двух личных соперников."""
    path = sample_database(tmp_path, teams=True)
    _, histories = document_histories(path)
    for name in ("A", "C"):
        stats = player_profiles.career_stats(histories[name], {})
        assert (stats["total"], stats["scored"], stats["goals_for"], stats["goals_against"]) == (1, 1, 4, 2)
        assert histories[name][0]["opponent"] == "B & D"
    assert player_profiles.career_stats(histories["B"], {})["goals_for"] == 2
    assert player_profiles.career_stats(histories["D"], {})["goals_for"] == 2


@pytest.mark.parametrize("teams", [False, True], ids=["special", "team"])
def test_void_is_absent_from_both_document_and_multisport_careers(tmp_path, monkeypatch, teams):
    """Снятая строка не попадает в числитель, знаменатель и голы ни одного каталога."""
    path = sample_database(tmp_path, teams=teams, status="void")
    _, histories = document_histories(path)
    assert not histories
    monkeypatch.setattr(players_dataset, "compose_payload", lambda _: {"profiles": []})
    dataset = players_dataset.build_players_dataset(path)
    assert dataset["stats"]["total_matches"] == 0
    assert all(card["career"]["matches"] == 0 for card in dataset["players"])


@pytest.mark.parametrize("teams", [False, True], ids=["special", "team"])
def test_numeric_technical_score_keeps_result_but_never_becomes_goals(tmp_path, teams):
    """Положительный контроль: числовой ТП уже проходит перенос исходов корректно."""
    path = sample_database(tmp_path, teams=teams, status="technical", scores=(5, 0), outcomes=("win", "none"))
    _, histories = document_histories(path)
    winner = player_profiles.career_stats(histories["A"], {})
    loser = player_profiles.career_stats(histories["B"], {})
    assert (winner["total"], winner["wins"], winner["scored"], winner["goals_for"]) == (1, 1, 0, 0)
    assert (loser["total"], loser["losses"], loser["draws"], loser["scored"]) == (1, 1, 0, 0)
    assert winner["technical_wins"] == loser["technical_losses"] == 1


def test_played_five_zero_is_a_real_goal_score(tmp_path):
    """Тот же счёт 5:0 без статуса technical остаётся сыгранной сухой победой."""
    path = sample_database(tmp_path, scores=(5, 0))
    _, histories = document_histories(path)
    stats = player_profiles.career_stats(histories["A"], {})
    assert (stats["total"], stats["scored"], stats["goals_for"], stats["clean_sheets"]) == (1, 1, 5, 1)
    assert stats["technical_wins"] == 0


def test_career_aggregation_is_independent_of_order_not_of_scope():
    """Порядок важен для Elo, но не меняет арифметику фиксированного множества результатов."""
    base = {"category": "season", "status": "played", "opponent": "B", "score_for": 4,
            "score_against": 0, "result": "ПОБЕДА"}
    history = [base, {**base, "score_for": 0, "result": "НИЧЬЯ"}, {**base, "is_series": True},
               {**base, "status": "technical", "result": "ТП (ПОБЕДА)"},
               {**base, "category": "penalty", "pk": True}, {**base, "status": "void"}]
    expected = player_profiles.career_stats(history, {})
    assert (expected["total"], expected["scored"], expected["goals_for"], expected["clean_sheets"]) == (5, 2, 4, 2)
    for shift in range(len(history)):
        assert player_profiles.career_stats(history[shift:] + history[:shift], {}) == expected
    assert player_profiles.career_stats(list(reversed(history)), {}) == expected


def test_fixture_validation_and_pool_parity_use_only_readonly_fixture(source_db, monkeypatch):
    """Обязательные инварианты и parity запускаются на fixture, никогда не на рабочей БД."""
    from db import store, validate, verify_db

    def readonly(path=None):
        assert path is None or Path(path).resolve() == source_db.resolve()
        con = sqlite3.connect(source_db.resolve().as_uri() + "?mode=ro", uri=True)
        con.create_function("fold", 1, store.fold, deterministic=True)
        con.execute("PRAGMA query_only=ON")
        return con

    monkeypatch.setattr(store, "connect", readonly)
    assert validate.run(source_db) == 0
    assert verify_db.main() == 0

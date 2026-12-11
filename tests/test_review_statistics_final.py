"""Итоговая независимая приёмка ST-01–ST-07 на защищённых фикстурах.

Мини-БД строятся на новый путь по канонической схеме; общая фикстура offline-
runner также создаётся заново. Ни рабочая БД, ни реальные источники не нужны.
"""

import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

from db import docs
from portal import player_profiles, players_dataset
from portal import statistics_rules as rules

ROOT = Path(__file__).resolve().parents[1]
ELO_BASELINE = {
    "logical_digest": "295fd86277bc8a151b35e361d6105ade0ee8c4a5a9763f74eb286f06dfbe63ae",
    "ratings": "1f7c710925d420bb63a243fb7d8109dab352d27b3aa4abb753392530fb155dea",
    "master": "c5e51e84cb0382df545a48ecd4cabd8b2b37f67930f0bf3e3072236ec02f682e",
    "profile_rating_fields": "ae7e4dd28bcb546400d7b4b5d1593869a6425dc24acaf08d365fd9b82fd4dd00",
}


def _stable_digest(value):
    """SHA-256 JSON с фиксированным порядком ключей и исходным порядком списков."""
    data = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def _database(
    tmp_path,
    *,
    teams=False,
    status="played",
    phase="regular",
    source=None,
    scores=(4, 2),
    outcomes=("win", "loss"),
    series_detail=None,
    note=None,
    title="Контрольный турнир",
    match_field="matches",
    document=True,
):
    """Один синтетический матч; стороны, исходы и счёт заданы независимо."""
    path = tmp_path / "fresh-statistics.db"
    kind = "team" if teams else "special"
    row_set = kind
    source = source or f"{kind}_data"
    side_keys = ("t1", "t2", "score") if teams else ("p1", "p2", "score")
    frame = {"id": "review-final", "title": title, match_field: []}
    with closing(sqlite3.connect(path)) as con:
        con.executescript((ROOT / "db" / "schema.sql").read_text(encoding="utf-8"))
        con.execute("insert into disciplines(id,slug,name) values (1,'soccer','Футбол')")
        con.execute(
            "insert into tournaments(id,discipline_id,season,kind,name) values (1,1,'Season 9',?,?)",
            (kind, title),
        )
        con.execute("insert into stages(id,tournament_id,name,order_index) values (1,1,'Контроль',0)")
        if document:
            con.execute(
                "insert into tournament_docs(id,kind,doc_key,title,payload,match_field,match_keys) "
                "values (1,?,'review-final',?,?,?,?)",
                (kind, title, json.dumps(frame, ensure_ascii=False), match_field,
                 json.dumps(side_keys, ensure_ascii=False)),
            )
        if note is None:
            note = f"{scores[0]}:{scores[1]}" if all(value is not None for value in scores) else "Счёт неизвестен"
        con.execute(
            "insert into matches(id,tournament_id,stage_id,row_set,doc_id,status,phase,source,source_ref,"
            "series_detail,note) values (1,1,1,?,?,?,?,?,?,?,?)",
            (row_set, 1 if document else None, status, phase, source, "review-final:1", series_detail, note),
        )
        sides = (("A", "C"), ("B", "D")) if teams else (("A",), ("B",))
        for index, members in enumerate(sides):
            label = " & ".join(members)
            side_id = index + 1
            con.execute(
                "insert into match_sides(id,match_id,side_index,score,outcome,label) values (?,1,?,?,?,?)",
                (side_id, index, scores[index], outcomes[index], label),
            )
            for seat, name in enumerate(members):
                player_id = con.execute(
                    "insert into players(slug,nick) values (?,?)", (name.lower(), name)
                ).lastrowid
                con.execute(
                    "insert into side_players(side_id,player_id,seat_index) values (?,?,?)",
                    (side_id, player_id, seat),
                )
        con.commit()
    return path


def _document_histories(path, *, teams=False):
    """Настоящее чтение docs и перенос фактов строки, без сборки сайта."""
    data = SimpleNamespace(
        special_tournaments=[] if teams else docs.special_from_db(path),
        team_tournaments=docs.team_from_db(path) if teams else [],
        vk_sources_lookup={},
    )
    rules.attach_database_facts(path, [], [], data)
    return data, rules.build_player_records(data, [])[0]


def _catalog(path, monkeypatch):
    """Оставить только каталожный запрос; внешний сборщик профилей не нужен."""
    monkeypatch.setattr(players_dataset, "compose_payload", lambda _path: {"profiles": []})
    return players_dataset.build_players_dataset(path)


@pytest.mark.parametrize(
    "teams,note,winners,losers",
    [
        (False, "Победа A", ("A",), ("B",)),
        (True, "Победа A & C", ("A", "C"), ("B", "D")),
    ],
    ids=["special-unknown-goals", "team-unknown-goals"],
)
def test_st01_known_document_result_survives_unknown_goals(tmp_path, teams, note, winners, losers):
    path = _database(tmp_path, teams=teams, scores=(None, None), outcomes=("win", "loss"), note=note)
    _, histories = _document_histories(path, teams=teams)

    for name in winners:
        assert len(histories[name]) == 1
        row = histories[name][0]
        assert row["result"] == "ПОБЕДА"
        assert row["score_for"] is row["score_against"] is None
        stats = player_profiles.career_stats(histories[name], {})
        assert (stats["total"], stats["wins"], stats["scored"], stats["goals_for"]) == (1, 1, 0, 0)
    for name in losers:
        assert histories[name][0]["result"] == "ПОРАЖЕНИЕ"
        assert histories[name][0]["score_for"] is histories[name][0]["score_against"] is None


@pytest.mark.parametrize("teams", [False, True], ids=["special", "team"])
def test_st01_technical_text_keeps_formal_result_without_goal_score(tmp_path, teams):
    path = _database(
        tmp_path, teams=teams, status="technical", scores=(5, 0),
        outcomes=("win", "none"), note="Техническое поражение",
    )
    _, histories = _document_histories(path, teams=teams)
    winners, losers = (("A", "C"), ("B", "D")) if teams else (("A",), ("B",))

    for name in winners:
        stats = player_profiles.career_stats(histories[name], {})
        assert (stats["total"], stats["technical_wins"], stats["scored"], stats["goals_for"]) == (1, 1, 0, 0)
        assert histories[name][0]["result"] == "ТП (ПОБЕДА)"
    for name in losers:
        stats = player_profiles.career_stats(histories[name], {})
        assert (stats["total"], stats["technical_losses"], stats["draws"], stats["scored"]) == (1, 1, 0, 0)
        assert histories[name][0]["result"] == "ТП (ПОРАЖЕНИЕ)"


@pytest.mark.parametrize(
    "fields,score_kind,should_score",
    [
        ({"status": "technical", "scores": (5, 0), "outcomes": ("win", "none")}, "goals", False),
        ({"source": "cup_tables", "scores": (3, 0)}, "series", False),
        ({"series_detail": "4:2, 1:2, 3:0", "scores": (2, 1)}, "series", False),
        ({"title": "Контрольный турнир пенальти", "scores": (7, 6)}, "penalties", False),
        ({"scores": (1, 0), "note": "Победа A"}, "unknown", False),
        ({"scores": (None, 2), "outcomes": ("none", "none"), "note": "Счёт неизвестен"}, "unknown", False),
        ({"scores": (4, 2), "document": False, "note": "Победа после камбэка"}, "goals", True),
    ],
    ids=["technical", "cup-summary", "series", "penalty-tournament", "text-outcome", "unknown-score", "real-goals"],
)
def test_st02_one_goal_rule_applies_to_all_catalog_aggregates(
    tmp_path, monkeypatch, fields, score_kind, should_score
):
    path = _database(tmp_path, **fields)
    result = _catalog(path, monkeypatch)
    assert result["stats"]["total_matches"] == 1

    for card in result["players"]:
        assert card["career"]["matches"] == 1
        assert len(card["disciplines"]) == len(card["tournaments"]) == 1
        totals = (card["career"], card["disciplines"][0], card["tournaments"][0])
        expected = (4, 2) if should_score and card["nick"] == "A" else (
            (2, 4) if should_score else (0, 0)
        )
        assert all((row["goals_for"], row["goals_against"]) == expected for row in totals)
        assert card["matches"][0]["score_kind"] == score_kind
        assert card["matches"][0]["has_goal_score"] is should_score


@pytest.mark.parametrize(
    "teams,phase,expected",
    [
        (teams, phase, flags)
        for teams in (False, True)
        for phase, flags in (
            ("overtime", (True, False)),
            ("penalties", (False, True)),
            ("overtime_penalties", (True, True)),
        )
    ],
    ids=["single-ot", "single-pk", "single-ot-pk", "team-ot", "team-pk", "team-ot-pk"],
)
def test_st03_history_uses_database_phase_for_ot_and_pk(tmp_path, teams, phase, expected):
    path = _database(tmp_path, teams=teams, phase=phase)
    _, histories = _document_histories(path, teams=teams)
    winners = ("A", "C") if teams else ("A",)
    losers = ("B", "D") if teams else ("B",)

    for name in winners:
        row = histories[name][0]
        assert (row["ot"], row["pk"]) == expected
        stats = player_profiles.career_stats(histories[name], {})
        assert (stats["clutch_wins"], stats["clutch_total"]) == (1, 1)
        assert stats["timing"]["pk_w"] == int(expected[1])
        assert stats["timing"]["ot_w"] == int(expected[0] and not expected[1])
    for name in losers:
        assert (histories[name][0]["ot"], histories[name][0]["pk"]) == expected
        stats = player_profiles.career_stats(histories[name], {})
        assert (stats["clutch_wins"], stats["clutch_total"]) == (0, 1)


def test_st04_team_headline_and_history_use_the_current_database_score(tmp_path):
    path = _database(
        tmp_path, teams=True, match_field="playoff_matches", scores=(3, 2),
        outcomes=("win", "loss"), note="1:1 (PK 2:3)",
    )
    data, histories = _document_histories(path, teams=True)
    assert [(row["score_for"], row["score_against"]) for row in histories["A"]] == [(3, 2)]

    payload = {
        "seasons": [], "profiles": [], "metadata": {}, "headline": {},
        "special_matches": [], "team_tournaments": data.team_tournaments,
    }
    rules.apply_public_statistics(payload)
    assert payload["headline"]["goals"] == 5


@pytest.mark.parametrize("scores", [(0, 0), (None, None)], ids=["zero-score", "unknown-score"])
def test_st05_both_technical_none_sides_are_losses_in_catalog(tmp_path, monkeypatch, scores):
    assert players_dataset.get_match_result(*scores, "none", "technical") == (
        "ТП (ПОРАЖЕНИЕ)", "loss"
    )
    path = _database(
        tmp_path, status="technical", scores=scores, outcomes=("none", "none"),
    )
    result = _catalog(path, monkeypatch)
    for card in result["players"]:
        for totals in (card["career"], card["disciplines"][0], card["tournaments"][0]):
            assert (totals["matches"], totals["wins"], totals["draws"], totals["losses"]) == (1, 0, 0, 1)
            assert (totals["goals_for"], totals["goals_against"]) == (0, 0)


def test_st06_scheduled_row_is_absent_from_catalog_and_career_denominator(tmp_path, monkeypatch):
    path = _database(
        tmp_path, status="scheduled", scores=(None, None), outcomes=("none", "none"),
    )
    result = _catalog(path, monkeypatch)
    assert result["stats"]["total_matches"] == 0
    for card in result["players"]:
        assert card["career"]["matches"] == card["career"]["wins"] == 0
        assert card["career"]["win_rate"] == 0
        assert card["matches"] == card["disciplines"] == card["tournaments"] == []


def test_st07_conflicting_s7_cup_winner_stays_explicitly_unknown():
    profile = {"player": "RVD (МГБ)"}
    player_profiles.apply_status_badges(profile, profile["player"], False, True)
    payload = {
        "profiles": [profile], "statistics_policy": {},
        "seasons": [
            {"name": "Season 5", "cup_winner": "RVD (МГБ)"},
            {"name": "Season 7", "cup_winner": "RVD (МГБ)",
             "podium": {"cup_winner": "ectoPower"}},
        ],
    }
    rules.apply_known_achievements(payload)

    assert profile["cup_titles"] == 1
    assert payload["statistics_policy"]["achievement_conflicts"] == [
        {"season": "Season 7", "recap": "RVD (МГБ)", "cup_podium": "ectoPower"}
    ]
    reason = profile["hof_reason"]
    assert reason.startswith("Редакционная биографическая справка:")
    assert "S7 спорный" in reason and "не подтверждена" in reason
    assert "двукратный обладатель Кубка Лиги (S5 и S7)" not in reason


def test_elo_snapshot_and_rating_modules_are_unchanged_on_fresh_fixture(source_db, monkeypatch):
    """Пересчитать Elo и рейтингованные поля на свежем fixture в read-only режиме."""
    from db import store
    from db.rating_history import rating_history_from_db
    from fixture_db import logical_digest
    from portal import master_table
    from portal.build_soccer import compose_payload

    def readonly(path=None):
        assert path is None or Path(path).resolve() == source_db.resolve()
        con = sqlite3.connect(source_db.resolve().as_uri() + "?mode=ro", uri=True)
        con.create_function("fold", 1, store.fold, deterministic=True)
        con.execute("PRAGMA query_only=ON")
        return con

    monkeypatch.setattr(store, "connect", readonly)
    before_bytes = hashlib.sha256(source_db.read_bytes()).hexdigest()
    assert logical_digest(source_db) == ELO_BASELINE["logical_digest"]
    with closing(readonly(source_db)) as con:
        assert con.execute("select count(*) from matches").fetchone()[0] == 4969
        assert con.execute("pragma integrity_check").fetchone()[0] == "ok"
        assert con.execute("pragma foreign_key_check").fetchall() == []
    ratings = rating_history_from_db(source_db)
    assert len(ratings) == 2584
    assert _stable_digest(ratings) == ELO_BASELINE["ratings"]
    assert _stable_digest(master_table.build_payload(ratings)) == ELO_BASELINE["master"]

    payload = compose_payload(source_db)
    rating_fields = (
        "active_elo", "peak_elo", "decay_penalty", "years_inactive", "last_season",
        "rated", "rated_games", "provisional", "rating_eligible", "rating_rank",
    )
    profile_ratings = {
        profile["player"]: {key: profile.get(key) for key in rating_fields}
        for profile in payload["profiles"] if profile.get("rated")
    }
    assert len(profile_ratings) == 89
    assert _stable_digest(profile_ratings) == ELO_BASELINE["profile_rating_fields"]
    assert hashlib.sha256(source_db.read_bytes()).hexdigest() == before_bytes


def _source_digest(data):
    """SHA-256 исходника: только CRLF→LF; все остальные байты значимы."""
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()


def test_reviewed_source_hashes_match_authored_candidate_and_elo_baseline():
    """Зафиксировать SHA исходников с LF, независимый модуль, guard и неизменный Elo."""
    # Все девять pin рассчитаны после единственной нормализации CRLF→LF.
    expected = {
        "portal/statistics_rules.py": "fd3753e20589e7e9dfa01e01f1df1d45fc65a581c40358d6c830debabbbf3694",
        "portal/player_records.py": "b9d6a33f1c443aacaa2b384686dc0e7dbb8321e9a4c30f76863c6cce13965f8c",
        "portal/players_dataset.py": "a2193924e2da84157e7e5fd09545ca9d874a7ff4ea7a5f049ff5d76734d36134",
        "portal/player_profiles.py": "42e9b5856edd16a7f4b1974f6a988f864984fd3711f0c56c81efed3af47fba98",
        "portal/roster_tables.py": "1ce32d421b41c40cb01de4f7c2211ef840fa5a54b34a987ea3324a5781c92122",
        "portal/elo.py": "01442f7b087b28613d015bd6f306a5ef4109ac28fd9e41e8642e54d04da6334c",
        "db/rating_history.py": "33825d8e08ab09f6616766d22e68eba05196823c184c34399026f7b4d3654e2c",
        "tests/test_review_statistics_independent.py": "13c327553ee8f5a1f936a95d0aee768cea4185c6c39a4a68385b145a684b1bc7",
        # SHA runner после независимой приёмки обновления Node PATH.
        "tests/run_offline.py": "cb233acc329aa7042988181579e38de1c6b7cbd11dd8de8125611491ff945379",
    }
    actual = {
        name: _source_digest((ROOT / name).read_bytes())
        for name in expected
    }
    actual["tests/test_review_statistics_final.py"] = _source_digest(Path(__file__).read_bytes())
    print("Проверенные SHA-256 исходников (CRLF→LF):", json.dumps(actual, ensure_ascii=False, sort_keys=True))
    assert {name: actual[name] for name in expected} == expected

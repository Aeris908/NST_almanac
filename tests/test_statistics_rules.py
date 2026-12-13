"""Охваты статистики: технические исходы, серии, команды и независимость Elo."""

import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from portal import league_analytics, master_table, player_profiles, statistics_rules
from portal.statistics_rules import (
    apply_known_achievements,
    build_player_records,
    clean_sheet,
    has_goal_score,
    history_rivalries,
)

ROOT = Path(__file__).resolve().parent.parent


def record(**fields):
    """Строка истории, не привязанная к id рабочей базы."""
    return {"category": "season", "score_for": 4, "score_against": 0,
            "result": "ПОБЕДА", "opponent": "B", "ot": False, "pk": False, **fields}


@pytest.mark.parametrize("fields", [
    {"is_technical": True}, {"is_forfeit": True}, {"status": "technical"},
    {"status": "void"}, {"status": "scheduled"}, {"hidden_by": 1},
    {"is_series": True}, {"score_kind": "series"}, {"score_kind": "penalties"},
    {"score_kind": "unknown"}, {"category": "penalty"}, {"score_for": None},
    {"score_for": True}, {"score_against": float("inf")}, {"score_against": float("nan")},
])
def test_non_goal_scores_do_not_become_goals_or_clean_sheets(fields):
    assert not has_goal_score(record(**fields))
    assert not clean_sheet(record(**fields))


def test_zero_draw_and_team_score_are_not_technical_by_their_score():
    assert has_goal_score(record(score_for=5))
    assert clean_sheet(record(score_for=0, result="НИЧЬЯ"))
    assert not clean_sheet(record(score_for=0, result="НИЧЬЯ"), winning_only=True)
    assert has_goal_score(record(category="team", partner="C"))


def test_career_scope_and_denominators_are_explicit():
    matches = [record(), record(score_for=0, result="НИЧЬЯ"),
               record(is_technical=True, result="ТП (ПОБЕДА)", score_for=5),
               record(is_technical=True, result="ТП (ПОРАЖЕНИЕ)", score_for=0, score_against=5),
               record(is_series=True, score_for=3),
               record(category="team", partner="C", score_for=6, score_against=2),
               record(category="penalty", pk=True, score_for=8),
               record(status="scheduled")]
    stats = player_profiles.career_stats(matches, {"ot_w": 999, "pk_w": 999})
    assert (stats["total"], stats["played"], stats["scored"]) == (7, 5, 3)
    assert (stats["wins"], stats["losses"], stats["draws"]) == (5, 1, 1)
    assert stats["win_rate"] == 71.4  # Формальные результаты, включая обе стороны ТП.
    assert (stats["goals_for"], stats["goals_against"], stats["clean_sheets"]) == (10, 2, 2)
    assert stats["technical_wins"] == stats["technical_losses"] == 1
    assert stats["timing"]["reg_w"] == 3
    assert stats["timing"]["pk_w"] == stats["clutch_wins"] == 1


def test_season_and_career_clean_sheets_intentionally_differ():
    history = [record(), record(score_for=0, result="НИЧЬЯ"), record(category="team"),
               record(category="cup", is_series=True),
               record(is_technical=True, result="ТП (ПОБЕДА)")]
    profile = {"player": "A", "avatar": "favicon.svg", "match_history": history}
    assert player_profiles.career_stats(history, {})["clean_sheets"] == 3
    assert league_analytics.clean_sheet_leaders([profile])[0]["clean_sheets"] == 1
    assert league_analytics.top_scorers([profile])[0]["goals_for"] == 4


def test_technical_results_do_not_become_draws_in_profile_h2h():
    history = [record(is_technical=True, result="ТП (ПОБЕДА)") for _ in range(3)]
    assert history_rivalries(history) == (None, None)
    history += [record(opponent="B & C", category="team") for _ in range(2)]
    history += [record(opponent="B & C", category="team", result="ПОРАЖЕНИЕ")]
    worst, client = league_analytics.head_to_head_rivalries(history)
    assert worst == client == {"name": "B & C", "w": 2, "l": 1, "tot": 3, "wr": 66.7}


def test_history_preserves_source_facts_and_never_deduplicates_by_score():
    season = {"p1": "A", "p2": "B", "s1": 3, "s2": 0, "season": "Season 2",
              "league": "Кубок лиг", "is_series": True, "source_ref": "cup:one", "match_id": 1}
    special = {"title": "Сольный турнир", "matches": [
        {"p1": "A", "p2": "B", "score": "3:0", "is_series": True, "match_id": 2},
        {"p1": "A", "p2": "B", "score": "3:0", "is_series": True, "match_id": 3},
    ]}
    team = {"title": "Командный", "matches": [
        {"t1": "A & C", "t2": "B & D", "score": "6:2", "match_id": 4},
    ]}
    data = SimpleNamespace(special_tournaments=[special], team_tournaments=[team], vk_sources_lookup={})
    histories, addon = build_player_records(data, [season])
    assert {m["match_id"] for m in histories["A"]} == {1, 2, 3, 4}
    assert sum(m.get("is_series", False) for m in histories["A"]) == 3
    assert player_profiles.career_stats(histories["A"], addon["A"])["goals_for"] == 6
    assert player_profiles.career_stats(histories["C"], addon["C"])["goals_for"] == 6


def test_non_numeric_document_score_is_not_an_invented_zero_draw():
    match = {"score": "Победа A", "p1": "A", "p2": "B"}
    facts = {"statistics_id": 1, "statistics_status": "played", "statistics_ref": "text:1",
             "statistics_phase": "regular",
             "statistics_source": "special_data", "statistics_series": None,
             "statistics_score_a": 1, "statistics_score_b": 0,
             "statistics_a": "win", "statistics_b": "loss"}
    statistics_rules._attach_facts([match], [facts], lambda row: {"score": "Победа A"})
    assert match["score_kind"] == "unknown"
    assert not has_goal_score(match)


def test_source_shootout_is_not_erased_by_legacy_draw_outcome():
    match = {"p1": "A", "p2": "B", "score": "1:1 (PK 2:3)", "s1": 1, "s2": 1,
             "outcome": ["draw", "draw"]}
    data = SimpleNamespace(special_tournaments=[{"title": "Турнир", "matches": [match]}],
                           team_tournaments=[], vk_sources_lookup={})
    histories, _ = build_player_records(data, [])
    assert histories["A"][0]["result"] == "ПОРАЖЕНИЕ"
    assert histories["B"][0]["result"] == "ПОБЕДА"
    assert histories["A"][0]["pk"]


def test_current_database_score_precedes_old_composite_score_text():
    match = {"p1": "A", "p2": "B", "score": "1:1 (PK 2:3)", "s1": 3, "s2": 2,
             "outcome": ["win", "loss"]}
    data = SimpleNamespace(special_tournaments=[{"title": "Турнир", "matches": [match]}],
                           team_tournaments=[], vk_sources_lookup={})
    histories, _ = build_player_records(data, [])
    assert (histories["A"][0]["score_for"], histories["A"][0]["score_against"]) == (3, 2)
    assert histories["A"][0]["result"] == "ПОБЕДА"


@pytest.mark.parametrize("teams", [False, True], ids=["special", "team"])
@pytest.mark.parametrize("outcomes,expected", [
    (["win", "loss"], ("ПОБЕДА", "ПОРАЖЕНИЕ")),
    (["draw", "draw"], ("НИЧЬЯ", "НИЧЬЯ")),
])
def test_known_text_result_keeps_unknown_goals_and_original_sides(teams, outcomes, expected):
    """Известный исход разворачивается на участников без подстановки нулевых голов."""
    sides = {"t1": "A & C", "t2": "B & D"} if teams else {"p1": "A", "p2": "B"}
    match = {**sides, "score": "Исход известен, счёт не опубликован", "s1": None, "s2": None,
             "outcome": outcomes, "score_kind": "unknown", "status": "played"}
    data = SimpleNamespace(special_tournaments=[] if teams else [{"matches": [match]}],
                           team_tournaments=[{"matches": [match]}] if teams else [], vk_sources_lookup={})
    histories, _ = build_player_records(data, [])
    assert (histories["A"][0]["result"], histories["B"][0]["result"]) == expected
    for name in ("A", "B", "C", "D") if teams else ("A", "B"):
        row = histories[name][0]
        assert row["score_for"] is row["score_against"] is None
        stats = player_profiles.career_stats(histories[name], {})
        assert (stats["total"], stats["scored"], stats["goals_for"], stats["goals_against"]) == (1, 0, 0, 0)
    if teams:
        assert histories["A"][0]["opponent"] == "B & D"


def test_unknown_text_without_a_known_result_does_not_invent_a_draw():
    """Строка с неизвестными исходом и голами не превращается в состоявшийся результат."""
    match = {"p1": "A", "p2": "B", "score": "Результат не опубликован", "s1": None, "s2": None,
             "outcome": ["none", "none"], "score_kind": "unknown", "status": "played"}
    data = SimpleNamespace(special_tournaments=[{"matches": [match]}],
                           team_tournaments=[], vk_sources_lookup={})
    histories, _ = build_player_records(data, [])
    assert not histories


def test_null_canonical_score_is_not_replaced_by_an_old_numeric_cell():
    """Явный неизвестный счёт БД не восстанавливается из прежней ячейки документа."""
    match = {"p1": "A", "p2": "B", "score": "4:2", "s1": None, "s2": None,
             "outcome": ["win", "loss"], "score_kind": "unknown", "status": "played"}
    data = SimpleNamespace(special_tournaments=[{"matches": [match]}],
                           team_tournaments=[], vk_sources_lookup={})
    histories, _ = build_player_records(data, [])
    assert histories["A"][0]["score_for"] is histories["A"][0]["score_against"] is None
    assert histories["A"][0]["result"] == "ПОБЕДА"


def test_text_result_does_not_seek_a_source_using_service_numbers(monkeypatch):
    """Служебный 1:0 не доказывает тождество с комментарием о другой игре."""
    from portal import player_records

    def forbidden(*args):
        raise AssertionError("По неизвестным голам нельзя искать числовое совпадение")

    monkeypatch.setattr(player_records, "enrich_vk_source", forbidden)
    match = {"p1": "A", "p2": "B", "score": "Победа A", "s1": 1, "s2": 0,
             "outcome": ["win", "loss"], "score_kind": "unknown", "status": "played",
             "vk_url": "https://example.test/known-source"}
    data = SimpleNamespace(special_tournaments=[{"matches": [match]}],
                           team_tournaments=[], vk_sources_lookup={})
    histories, _ = build_player_records(data, [])
    assert histories["A"][0]["result"] == "ПОБЕДА"
    assert histories["A"][0]["vk_url"] == match["vk_url"]
    assert not has_goal_score(histories["A"][0])


@pytest.mark.parametrize("text,expected", [
    ("победа A", ("ПОБЕДА", "ПОРАЖЕНИЕ")),
    ("победа B", ("ПОРАЖЕНИЕ", "ПОБЕДА")),
    ("победа Неизвестного", ("НЕИЗВЕСТНО", "НЕИЗВЕСТНО")),
])
def test_explicit_text_winner_is_not_a_legacy_service_draw(text, expected):
    """Неоднозначный текст сохраняется заметкой; точный победитель не теряется в draw/draw."""
    match = {"p1": "A", "p2": "B", "score": text, "s1": 0, "s2": 0,
             "outcome": ["draw", "draw"], "score_kind": "unknown", "status": "played"}
    data = SimpleNamespace(special_tournaments=[{"matches": [match]}],
                           team_tournaments=[], vk_sources_lookup={})
    histories, _ = build_player_records(data, [])
    assert (histories["A"][0]["result"], histories["B"][0]["result"]) == expected
    assert histories["A"][0]["note"] == text
    assert not has_goal_score(histories["A"][0])


def test_known_achievements_are_podium_facts_not_name_fallbacks():
    profiles = [{"player": "mafuta"}, {"player": "A"}, {"player": "B"}]
    payload = {"profiles": profiles, "statistics_policy": {}, "seasons": [
        {"name": "Season 1", "champion": None, "runner_up": None, "cup_winner": None},
        {"name": "Season 2", "champion": "A", "runner_up": "B", "third_place": None,
         "cup_winner": "mafuta", "podium": {"cup_winner": "B"}},
    ]}
    apply_known_achievements(payload)
    assert profiles[0]["medals"]["gold"] == 0
    assert profiles[0]["achievements_scope"] == "known_podiums"
    assert profiles[1]["premier_titles"] == 1
    assert profiles[2]["cup_titles"] == 0  # Два противоречащих источника — не награда.
    assert profiles[2]["major_finals"] == 1
    assert profiles[2]["minor_titles"] is None
    assert "Season 1: чемпион" in payload["statistics_policy"]["unknown_podiums"]
    assert payload["statistics_policy"]["achievement_conflicts"] == [
        {"season": "Season 2", "recap": "mafuta", "cup_podium": "B"},
    ]


def test_missing_recap_does_not_cancel_a_known_cup_podium():
    payload = {"profiles": [{"player": "A"}], "statistics_policy": {}, "seasons": [
        {"name": "Season 2", "cup_winner": None, "podium": {"cup_winner": "A"}},
    ]}
    apply_known_achievements(payload)
    assert payload["profiles"][0]["cup_titles"] == 1
    assert not payload["statistics_policy"]["achievement_conflicts"]


def test_master_goal_rule_does_not_change_rating_replay():
    matches = [
        {"p1": "A", "p2": "B", "s1": 3, "s2": 0, "season": "Season 9",
         "tournament": "Тест", "league": "Средняя", "is_series": series, "order_in_source": i}
        for i, series in enumerate((False, True))
    ]
    tally = master_table.replay(matches)
    from portal import elo
    ratings, games, calibration = {}, {}, {}
    for match in elo.order_matches(matches):
        ratings["A"], ratings["B"] = elo.play(match, ratings, games, calibration)
    assert tally.elo == ratings
    assert tally.rated_games == games
    assert tally.matches_played["A"] == 2
    assert tally.scored_games["A"] == tally.clean_sheets["A"] == 1
    assert tally.goals_for["A"] == 3


def test_database_projection_retains_flags_and_is_read_only(con, db_path, fingerprint):
    from db.rating_history import rating_history_from_db
    from portal.build_soccer import compose_payload

    before = fingerprint()
    ratings_before = rating_history_from_db(db_path)
    payload = compose_payload(db_path)
    assert fingerprint() == before
    assert rating_history_from_db(db_path) == ratings_before
    histories = [match for profile in payload["profiles"] for match in profile["match_history"]]
    assert histories and all("match_id" in match and "status" in match for match in histories)
    assert any(match["is_series"] for match in histories)
    for profile in payload["profiles"]:
        scored = [match for match in profile["match_history"] if has_goal_score(match)]
        assert profile["goals_for"] == sum(match["score_for"] for match in scored)
        assert profile["clean_sheets"] == sum(clean_sheet(match) for match in scored)
    assert payload["statistics_policy"]["scopes"]["h2h"]


@pytest.mark.skipif(shutil.which("node") is None, reason="Нужен Node.js")
def test_javascript_goal_rule_and_h2h_match_result_are_consistent(tmp_path):
    """Исполняет функции soccer.js: 1:1 с победителем, серия и ТП не дают лишних голов."""
    harness = tmp_path / "statistics.cjs"
    harness.write_text(r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync(process.argv[2], 'utf8');
const elements = { h2hSelectP1: {value:'A'}, h2hSelectP2: {value:'B'}, h2hComparisonResult: {}, currentViewLink: {} };
const matches = [
  {p1:'A',p2:'B',s1:1,s2:1,outcome:['win','loss'],pk:true},
  {p1:'A',p2:'B',s1:3,s2:0,is_series:true},
  {p1:'A',p2:'B',s1:5,s2:0,is_technical:true,outcome:['win','none']},
  {p1:'A',p2:'B',s1:0,s2:0},
];
const location = new URL('http://localhost/soccer.html#/h2h');
const history = {replaceState(_state, _title, url){ location.href = new URL(url, location).href; }};
const context = { DATA:{profiles:[]}, NSTAvatar:{of:()=> 'favicon.svg'}, location, history, URLSearchParams,
  document:{getElementById:id=>elements[id]}, URL, getAllMatches:()=>matches };
vm.createContext(context);
for (const name of ['escapeHTML','formatElo','matchWinnerSide','hasGoalScore','statisticsScope',
                    'statisticsURL','updateH2HComparison']) {
  const expression = new RegExp('    function ' + name + '\\([^]*?\\n    }');
  const match = source.match(expression);
  assert.ok(match, name);
  vm.runInContext(match[0], context);
}
assert.equal(vm.runInContext('matchWinnerSide({s1:1,s2:1,outcome:["win","loss"]})',context),1);
assert.equal(vm.runInContext('hasGoalScore({s1:3,s2:0,is_series:true})',context),false);
assert.equal(vm.runInContext('hasGoalScore({s1:5,s2:0,is_technical:true})',context),false);
assert.equal(vm.runInContext('matchWinnerSide({s1:5,s2:0,is_technical:true})',context),null);
vm.runInContext('updateH2HComparison()',context);
assert.equal(location.hash, '#/h2h?p1=A&p2=B');
assert.equal(elements.currentViewLink.href, location.href);
const html = elements.h2hComparisonResult.innerHTML;
assert.match(html,/3 ПОБЕД/);
assert.match(html,/Мячи: <strong>1 : 1<\/strong>/);
assert.match(html,/2 матчей со счётом голов/);
assert.match(html,/Победа A/);
assert.match(html,/h2h-p1-winner/);
console.log(JSON.stringify({wins:3,goals:[1,1],scored:2}));
""", encoding="utf-8")
    result = subprocess.run(["node", str(harness), str(ROOT / "soccer.js")],
                            capture_output=True, text=True, encoding="utf-8", check=False)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["scored"] == 2

from pathlib import Path

from collectors import acme_basketball as acme

ROOT = Path(__file__).resolve().parent.parent


def test_mixed_vk_comment_keeps_only_basketball_and_three_digit_scores():
    text = """Футбол
A vs B - 3:0
Баскетбол, средняя лига
daz vs Hanter - 100:30
Hanter vs daz - 46:68
REAL STEEL vs Hanter - 55:54
Hanter vs REAL STEEL - 70:55
Боулинг
Kotix vs Bender - 12:4
"""
    games = acme.parse_comment(text, "54955233", {"id": 33025, "pos": 0, "text": text})
    assert [(g["sides"][0], g["sides"][1], g["scores"]) for g in games] == [
        (["daz"], ["Hanter"], (100, 30)),
        (["Hanter"], ["daz"], (46, 68)),
        (["REAL STEEL"], ["Hanter"], (55, 54)),
        (["Hanter"], ["REAL STEEL"], (70, 55)),
    ]
    assert all(g["league"] == "Средняя лига" for g in games)
    assert all(g["format"] == "1x1" for g in games)
    assert all(g["source_text"] == text for g in games)
    assert all(g["links"] == [("vk_post", "https://vk.com/topic-66162180_54955233?offset=0#post33025")]
               for g in games)


def test_team_series_creates_legs_and_preserves_roster_order():
    text = "Баскетбол. Полуфинал.\nMemori & ucdo153b vs Плюха & Евроцент 0:3 (57:61, 69:82, 54:81)."
    games = acme.parse_comment(text, "36041067", {"id": 14111, "pos": 40, "text": text})
    assert len(games) == 3
    assert [g["scores"] for g in games] == [(57, 61), (69, 82), (54, 81)]
    assert [g["game_index"] for g in games] == [1, 2, 3]
    assert all(g["sides"] == [["Memori", "ucdo153b"], ["Плюха", "Евроцент"]] for g in games)
    assert all(g["format"] == "2x2" for g in games)
    assert all(g["stage"] == "Полуфинал" for g in games)
    assert all(g["series_ref"] for g in games)


def test_overtime_and_technical_results_keep_flags():
    games = acme.parse_comment(
        "Баскетбол\nRomario7777777 vs BOP95 - 100:96 OT (81:81)\n"
        "Hanter vs ucdo153b - 0:100 (ТП)",
        "39343745", {"id": 16882, "pos": 20, "text": "Баскетбол"},
    )
    assert games[0]["scores"] == (100, 96)
    assert games[0]["phase"] == "overtime"
    assert games[0]["overtime_score"] == (81, 81)
    assert games[1]["technical"] is True
    assert games[1]["scores"] == (0, 100)


def test_formatting_example_is_not_a_match():
    text = """ПРИМЕР ВЫКЛАДЫВАНИЯ РЕЗУЛЬТАТОВ
Баскетбол. 1 тур.
Memori vs Hanter - 100:0

Баскетбол. 2 тур.
Memori vs Hanter - 88:70
"""
    games = acme.parse_comment(text, "35000482", {"id": 1, "pos": 0, "text": text})
    assert len(games) == 1
    assert games[0]["scores"] == (88, 70)
    assert games[0]["tour"] == "2 тур"


def test_wiki_pages_keep_playoff_counts_and_standings():
    cases = [
        ("p51639594.html", 47, 14),
        ("p52750753.html", 35, 12),
        ("p52086209.html", 16, 8),
    ]
    for page, legs, standing_rows in cases:
        parsed = acme.parse_wiki(ROOT / "wiki" / page)
        assert len(parsed["matches"]) == legs, page
        assert sum(len(s["rows"]) for s in parsed["standings"]) == standing_rows, page
        assert all(g["source_text"] != "*" for g in parsed["matches"])
        assert {g["stage"] for g in parsed["matches"]} >= {"1/2 финала", "Финал"}
        assert all(g["stage"] for g in parsed["matches"]), page


def test_sportcup_empty_sets_stays_series_result_and_sets_create_legs():
    data = {
        "list": [
            {"uuid": "s1", "type": "THIRD_PLACE", "groupId": 1, "round": 1,
             "member1": {"uuid": "a", "title": "A"}, "member2": {"uuid": "b", "title": "B"},
             "scoreMember1": 3, "scoreMember2": 1, "resultStatus": "FINAL", "sets": []},
            {"uuid": "s2", "type": "FINAL", "groupId": 2, "round": 2,
             "member1": {"uuid": "a", "title": "A"}, "member2": {"uuid": "b", "title": "B"},
             "scoreMember1": 3, "scoreMember2": 1, "resultStatus": "FINAL",
             "sets": [{"scoreMember1": 79, "scoreMember2": 75},
                      {"scoreMember1": 81, "scoreMember2": 83}]},
        ]
    }
    games = acme.parse_sportcup(data, "Top")
    assert len(games) == 3
    assert games[0]["scores"] == (3, 1)
    assert games[0]["game_index"] is None
    assert games[0]["series_ref"]
    assert "итог серии" in games[0]["note"]
    assert [g["scores"] for g in games[1:]] == [(79, 75), (81, 83)]


def test_merge_distinguishes_repeated_pair_without_round_and_joins_reverse_copy():
    base = {"tournament": "ACME Season 10", "stage": "Регулярный сезон", "league": "Средняя лига",
            "tour": None, "game_index": None}
    games = [
        {**base, "sides": [["daz"], ["Hanter"]], "scores": (100, 30), "links": [("vk_post", "one")]},
        {**base, "sides": [["Hanter"], ["daz"]], "scores": (46, 68), "links": []},
        {**base, "sides": [["Hanter"], ["daz"]], "scores": (30, 100), "links": [("wiki", "two")]},
    ]
    merged = acme._merge(games)
    assert len(merged) == 2
    assert merged[0]["links"] == [("vk_post", "one"), ("wiki", "two")]
    assert merged[0]["ref"] != merged[1]["ref"]
    assert all("review" not in game for game in merged)


def test_unknown_nickname_is_preserved_for_importer_resolution():
    text = "Баскетбол\nUnknown_ACME_9 vs Hanter - 100:30"
    games = acme.parse_comment(text, "54955233", {"id": 1, "pos": 0, "text": text})
    assert games[0]["sides"] == [["Unknown_ACME_9"], ["Hanter"]]
    assert games[0]["source_text"] == text

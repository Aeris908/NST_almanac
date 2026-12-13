"""Даты и прямые ссылки сезона не зависят от сегодняшнего дня и названия турнира."""
import sqlite3
from contextlib import closing
from urllib.parse import parse_qs

from portal.season_links import football_leagues, season_url, year_spans


def test_season_periods_preserve_gaps():
    assert year_spans(["2015", "2016", "2016", "2017", "2018–2019", "2020–2022", 2024, "2025"]) == "2015–2022, 2024–2025"
    assert year_spans(["2024", None, "нет даты", "2025-2021", "2020 ?"]) == "2024"
    assert year_spans([]) == ""


def test_filters_are_confirmed_by_archive_not_team_or_acme():
    with closing(sqlite3.connect(":memory:")) as con:
        con.executescript("""
            CREATE TABLE disciplines(id, slug);
            CREATE TABLE tournaments(id, discipline_id, season, kind);
            CREATE TABLE matches(tournament_id, league, row_set, source, hidden_by, status);
            INSERT INTO disciplines VALUES(1,'soccer'),(2,'basketball');
            INSERT INTO tournaments VALUES(1,1,'Season 9','league'),(2,2,'Season 9','league'),
              (3,1,'Season 9','cup'),(4,1,'Season 9','league'),(5,1,'Season 9','team');
            INSERT INTO matches VALUES(1,'Высшая лига','catalog','manual',NULL,'played'),
              (1,'Средняя лига','catalog','manual',77,'played'),
              (1,'Младшая лига','pool','manual',NULL,'played'),
              (2,'Баскетбол','catalog','manual',NULL,'played'),
              (3,'Кубок лиг','catalog','cup_tables',NULL,'played'),
              (4,'Первая','catalog','manual',NULL,'played'),
              (4,'Вторая','catalog','manual',NULL,'played'),
              (5,'Командная','catalog','manual',NULL,'played');
        """)
        assert football_leagues(con) == {1: "Высшая лига", 3: "Кубок лиг"}
    assert season_url("Season 10", "Кубок лиг") is None
    assert season_url("Season 9") == "soccer.html#/season/9?view=matches"
    for view in ("tables", "matches", "playoff"):
        url = season_url("Season 9", "Дворовая лига", view)
        assert parse_qs(url.split("?")[1]) == {"league": ["Дворовая лига"], "view": [view]}

"""Публичные адреса номерных сезонов: не угадываем лигу по заголовку."""
import re
from urllib.parse import urlencode

SEASON = re.compile(r"Season ([1-9])")


def football_leagues(con):
    """Фильтр законен, только если в витрине турнира одна однозначная лига."""
    rows = con.execute("""
        SELECT m.tournament_id, min(m.league)
        FROM matches m JOIN tournaments t ON t.id=m.tournament_id
        JOIN disciplines d ON d.id=t.discipline_id
        WHERE d.slug='soccer' AND t.kind IN ('league','cup')
          AND t.season GLOB 'Season [1-9]' AND m.row_set='catalog'
          AND m.source<>'demo' AND m.hidden_by IS NULL AND m.status IN ('played','technical')
        GROUP BY m.tournament_id
        HAVING count(DISTINCT m.league)=1 AND count(m.league)=count(*)
    """)
    return {key: league for key, league in rows if league and league == league.strip()
            and re.fullmatch(r"[a-zA-Zа-яА-ЯёЁ0-9 ()-]{1,80}", league)}


def season_url(season, league=None, view="matches"):
    """Роутер хранит название дивизиона в query внутри hash, включая пробелы."""
    match = SEASON.fullmatch(season or "")
    if not match:
        return None
    params = {"view": view}
    if league:
        params["league"] = league
    return f"soccer.html#/season/{match[1]}?{urlencode(params)}"


def year_spans(periods):
    """Сжимаем смежные даты; 2022 и 2024 не означают, что есть сезон за 2023."""
    years = set()
    for period in periods:
        match = re.fullmatch(r"([0-9]{4})(?: *[–—-] *([0-9]{4}))?", str(period).strip())
        if match:
            start = int(match[1])
            end = int(match[2] or match[1])
            if 0 < start <= end:
                years.update(range(start, end + 1))
    groups = []
    for year in sorted(years):
        if not groups or year != groups[-1][1] + 1:
            groups.append([year, year])
        else:
            groups[-1][1] = year
    return ", ".join(str(a) if a == b else f"{a}–{b}" for a, b in groups)

"""Лёгкий каталог ACME и неизменяемые подробности в общих чанках site-data."""

import copy
from collections import Counter
from pathlib import Path

from portal.acme_archive import effective_scores
from portal.lazy_data import chunk

MATCH_FIELDS = (
    "ref", "tournament", "season", "kind", "format", "stage", "league", "tour",
    "sides", "scores", "phase", "technical", "overtime_score", "series_ref",
    "game_index", "played_on", "links", "status",
    "scores_final", "source", "source_ref", "outcomes", "score_origin",
)


def acme_summary(payload, directory):
    """Разделить готовый payload, не меняя полный срез и не обращаясь к базе.

    ``directory`` — каталог ``site-data`` рядом с HTML. Без этого вызова
    ``build_html`` может по-прежнему возвращать самодостаточный полный HTML.
    Сводки турниров и игроков не требуют загрузки протоколов. Отдельно
    запрашиваются выбранное досье, турнир, таблица или текст одного матча;
    общий поиск читает лёгкий индекс, но не тексты всех источников.
    """
    directory = Path(directory)
    result = copy.deepcopy(payload)
    archive = result.setdefault("archive", {})
    tournaments = archive.setdefault("tournaments", [])
    players = archive.setdefault("players", [])
    series = archive.setdefault("series", [])
    matches = result.get("matches", [])
    refs = {game["ref"] for game in matches}
    if len(refs) != len(matches):
        raise ValueError("ACME: повтор ref матча не позволяет построить однозначные чанки")
    for row in [*tournaments, *players, *series]:
        missing = set(row.get("match_refs", [])) - refs
        if missing:
            raise ValueError(f"ACME: в подробностях нет матчей {', '.join(sorted(missing))}")
    tournament_ids = {
        ref: row["id"] for row in tournaments for ref in row.get("match_refs", [])
    }

    def match_summary(game):
        """Для карточки достаточно счёта и ссылки на единственный протокол."""
        row = {key: copy.deepcopy(game[key]) for key in MATCH_FIELDS if key in game}
        row["display_scores"] = list(effective_scores(game))
        row["tournament_id"] = tournament_ids.get(game["ref"])
        row["lazy_url"] = chunk(game, directory)
        return row

    summaries = {game["ref"]: match_summary(game) for game in matches}
    search_rows = []
    for game in matches:
        row = copy.deepcopy(summaries[game["ref"]])
        # Раньше поиск учитывал примечание: оно остаётся в индексе, а не в HTML.
        row["search_note"] = game.get("note") or ""
        search_rows.append(row)
    result["match_index"] = {
        "count": len(matches),
        "lazy_url": chunk({"matches": search_rows}, directory),
    }
    result["matches"] = []
    # Интерфейс показывает только топ-12; полный рейтинг остаётся у расчётчика.
    if "leaders" in result:
        result["leaders"] = result["leaders"][:12]

    for row in tournaments:
        detail = copy.deepcopy(row)
        detail["matches"] = [summaries[ref] for ref in row.get("match_refs", []) if ref in summaries]
        detail["series"] = [item for item in series if item["ref"] in row.get("series_refs", [])]
        url = chunk(detail, directory)
        row["match_count"] = len(row.get("match_refs", []))
        row["stages"] = [
            {"name": stage["name"], "match_count": len(stage.get("match_refs", []))}
            for stage in row.get("stages", [])
        ]
        for key in ("match_refs", "standing_refs", "series_refs", "player_names", "brackets", "source_pages"):
            row.pop(key, None)
        row["lazy_url"] = url
    archive["series"] = []

    for row in players:
        detail = copy.deepcopy(row)
        refs = row.get("match_refs", [])
        detail["matches"] = [summaries[ref] for ref in refs if ref in summaries]
        detail["tournament_counts"] = dict(Counter(tournament_ids[ref] for ref in refs if ref in tournament_ids))
        url = chunk(detail, directory)
        for key in ("match_refs", "rivals", "tournament_ids"):
            row.pop(key, None)
        row["lazy_url"] = url

    for row in result.get("standings", []):
        url = chunk(row, directory)
        # Небольшие ряды таблиц сохраняют публичный контракт main; сырой текст ленивый.
        for key in ("source_text", "source_locator", "source_page"):
            row.pop(key, None)
        row["lazy_url"] = url

    featured = result.get("featured")
    if featured:
        result["featured"] = copy.deepcopy(summaries.get(featured["ref"]) or match_summary(featured))
    return result

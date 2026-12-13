"""Турнирная структура ACME-архива, выведенная только из проверенных протоколов."""

import hashlib
import re
from collections import OrderedDict

FORMAT_NAMES = {"1x1": "1×1", "2x2": "2×2", "3x3": "3×3"}
KIND_NAMES = {"league": "Лига", "team": "Командный турнир", "cup": "Кубок", "special": "Специальный турнир"}
ROUND_NAMES = {
    "1/16": (10, "1/16 финала"),
    "1/8": (20, "1/8 финала"),
    "1/4": (30, "1/4 финала"),
    "1/2": (40, "1/2 финала"),
    "final": (50, "Финал"),
    "third": (60, "Серия за 3-е место"),
}


def _fold(value):
    return str(value or "").strip().casefold()


def _slug(value):
    text = re.sub(r"[^\w]+", "-", str(value or ""), flags=re.UNICODE).strip("-").casefold()
    return text or "acme"


def _stable_id(prefix, value):
    digest = hashlib.sha1(value.encode("utf-8")).hexdigest()[:8]
    return f"{prefix}-{_slug(value)}-{digest}"


def _season_key(value):
    return [int(part) if part.isdigit() else part.casefold() for part in re.split(r"(\d+)", value or "")]


def effective_scores(game):
    scores = tuple(game.get("scores") or (0, 0))
    # Читатель БД уже вернул итог. Исторический протокол не должен отменять
    # редакторскую правку, даже если человек поставил равный счёт в ОТ.
    if game.get("scores_final"):
        return scores
    overtime = game.get("overtime_score")
    if overtime and scores[0] == scores[1]:
        return scores[0] + overtime[0], scores[1] + overtime[1]
    if game.get("phase") == "overtime" and scores[0] == scores[1]:
        found = re.search(r"(\d+):(\d+)\s*(?:ОТ|OT)\b", str(game.get("note") or ""), flags=re.IGNORECASE)
        if found:
            return scores[0] + int(found.group(1)), scores[1] + int(found.group(2))
    return scores


def _wins(games, sides=None):
    result = [0, 0]
    for game in games:
        own, other = effective_scores(game)
        if sides and _side_key(game["sides"][0]) != _side_key(sides[0]):
            own, other = other, own
        result[0] += own > other
        result[1] += other > own
    return result


def _leg_scores(game, sides):
    scores = list(effective_scores(game))
    if _side_key(game["sides"][0]) != _side_key(sides[0]):
        scores.reverse()
    return scores


def _side_key(side):
    return tuple(sorted(side))


def _round(stage):
    value = _fold(stage)
    if "3-е" in value or "3е" in value:
        return ROUND_NAMES["third"]
    for token in ("1/16", "1/8", "1/4"):
        if token in value:
            return ROUND_NAMES[token]
    if "полуфинал" in value or "1/2" in value:
        return ROUND_NAMES["1/2"]
    if "финал" in value:
        return ROUND_NAMES["final"]
    return (90, stage or "Плей-офф")


def _is_playoff(stage):
    value = _fold(stage)
    return ("плей-офф" in value or "финал" in value or "полуфинал" in value
            or "3-е" in value or "3е" in value or bool(re.search(r"1/\d+", value)))


def _recorded_aggregate(games, singleton=False):
    if singleton:
        return _wins(games)
    text = str(games[0].get("note") or games[0].get("source_text") or "")
    found = re.search(
        r"^.+?(?:\bvs\b|\s-\s)\s*(\d{1,3}):(\d{1,3})\s*\([^)\n]*\d+:\d+[^)\n]*\)",
        text,
        flags=re.IGNORECASE | re.MULTILINE,
    )
    if not found:
        return None
    aggregate = [int(found.group(1)), int(found.group(2))]
    if sum(aggregate) == len(games) and all(value <= len(games) for value in aggregate):
        return aggregate
    return None


def _source_series_key(game):
    matchup = tuple(sorted((_side_key(game["sides"][0]), _side_key(game["sides"][1]))))
    return (*_tournament_key(game), game.get("stage"), game.get("league"), game.get("tour"),
            game.get("source_locator"), matchup)


def _build_series(games):
    grouped = OrderedDict()
    source_groups = OrderedDict()
    for game in games:
        if game.get("series_ref") and _is_playoff(game.get("stage")):
            grouped.setdefault(game["series_ref"], []).append(game)
        elif _is_playoff(game.get("stage")) and game.get("source_locator"):
            source_groups.setdefault(_source_series_key(game), []).append(game)
    for key, legs in source_groups.items():
        if len(legs) > 1:
            ref = _stable_id("s", repr(key))
            grouped[ref] = [{**game, "game_index": index} for index, game in enumerate(legs, start=1)]
    result = []
    for ref, legs in grouped.items():
        legs.sort(key=lambda row: (row.get("game_index") or 0, row["ref"]))
        sides = legs[0]["sides"]
        wins = _wins(legs, sides)
        aggregate = _recorded_aggregate(legs)
        indices = [row.get("game_index") for row in legs]
        complete = bool(indices == list(range(1, len(legs) + 1))
                        and (aggregate is None or aggregate == wins) and wins[0] != wins[1])
        winner = None
        if complete:
            winner = {"side": 0 if wins[0] > wins[1] else 1,
                      "names": sides[0 if wins[0] > wins[1] else 1]}
        result.append({
            "ref": ref, "tournament_id": tournament_id(legs[0]),
            "stage": legs[0].get("stage"), "round": _round(legs[0].get("stage"))[1],
            "round_order": _round(legs[0].get("stage"))[0], "league": legs[0].get("league"),
            "sides": sides, "match_refs": [row["ref"] for row in legs],
            "legs": [{"index": row.get("game_index") or index, "ref": row["ref"],
                      "scores": _leg_scores(row, sides)} for index, row in enumerate(legs, start=1)],
            "wins": wins, "aggregate": aggregate, "winner": winner, "complete": complete,
            "source_type": "series",
        })
    return result


def _tournament_key(game):
    return (game.get("tournament") or "", game.get("season") or "", game.get("kind") or "")


def tournament_id(game):
    """Общий адрес турнира для каталога ACME и указателя всего архива."""
    return _stable_id("t", "\x1f".join(_tournament_key(game)))


def _singleton_series(game):
    wins = _wins([game])
    aggregate = _recorded_aggregate([game], singleton=True)
    winner = None if wins[0] == wins[1] else {"side": 0 if wins[0] else 1, "names": game["sides"][0 if wins[0] else 1]}
    return {
        "ref": f"match-{game['ref']}", "tournament_id": tournament_id(game),
        "stage": game.get("stage"), "round": _round(game.get("stage"))[1],
        "round_order": _round(game.get("stage"))[0], "league": game.get("league"),
        "sides": game["sides"], "match_refs": [game["ref"]],
        "legs": [{"index": 1, "ref": game["ref"], "scores": list(effective_scores(game))}],
        "wins": wins, "aggregate": aggregate, "winner": winner, "complete": True,
        "source_type": "match",
    }


# Reviewed semifinal → final slots, reconstructed from these protocol pairs.
# No other progression is inferred from participant names alone.
_ADVANCEMENT = (
    ("topic-33381890#post5105", "topic-33381890#post5106", 0),
    ("topic-33381890#post4930", "topic-33381890#post5106", 1),
    ("topic-49760776#post29710", "topic-49760776#post29728", 0),
    ("topic-49760776#post29691", "topic-49760776#post29728", 1),
    ("topic-40367869#post20386", "topic-40367869#post20598", 0),
    ("topic-40367869#post20424", "topic-40367869#post20598", 1),
)


def _bracket(series_rows, matches_by_ref):
    rounds = OrderedDict()
    for row in series_rows:
        rounds.setdefault(row["round_order"], {"name": row["round"], "order": row["round_order"],
                                               "series": []})["series"].append(row["ref"])
    by_locator = {}
    for row in series_rows:
        locators = {matches_by_ref[ref].get("source_locator") for ref in row["match_refs"]}
        if len(locators) == 1:
            by_locator.setdefault(next(iter(locators)), []).append(row)
    edges = []
    for start, end, side in _ADVANCEMENT:
        sources, targets = by_locator.get(start, []), by_locator.get(end, [])
        if len(sources) != 1 or len(targets) != 1:
            continue
        source, target = sources[0], targets[0]
        if (source["round_order"] != ROUND_NAMES["1/2"][0] or
                target["round_order"] != ROUND_NAMES["final"][0] or not source["winner"]):
            continue
        winner = source["winner"]["names"]
        if start == "topic-49760776#post29710":
            winner = ["Taeda" if name == "Таёда" else name for name in winner]
        if _side_key(winner) == _side_key(target["sides"][side]):
            edges.append({"from": source["ref"], "to": target["ref"], "side": side})
    # Обе витрины проводят линии только по подтверждённым переходам.
    ordered = sorted(rounds.values(), key=lambda row: row["order"])
    return {"rounds": ordered, "edges": edges, "links": edges,
            "mode": "tree" if edges else "list",
            "note": "Показаны только переходы, подтверждённые протоколами." if edges
                    else "Переходы между раундами не подтверждены. Серии показаны списком."}


def _build_tournaments(matches, standings):
    matches_by_ref = {game["ref"]: game for game in matches}
    grouped = OrderedDict()
    for game in matches:
        grouped.setdefault(_tournament_key(game), []).append(game)
    standing_map = OrderedDict()
    for row in standings:
        standing_map.setdefault((row.get("tournament"), row.get("season"), row.get("kind")), []).append(row)
    tournaments = []
    for key, games in grouped.items():
        public_id = tournament_id(games[0])
        name, season, kind = key
        series_rows = _build_series(games)
        all_series = list(series_rows)
        series_match_refs = {ref for row in series_rows for ref in row["match_refs"]}
        playoffs = [game for game in games if _is_playoff(game.get("stage"))]
        for game in playoffs:
            if game["ref"] not in series_match_refs:
                all_series.append(_singleton_series(game))
        formats = list(OrderedDict.fromkeys(game.get("format") for game in games if game.get("format")))
        format_label = ", ".join(FORMAT_NAMES.get(value, value) for value in formats)
        tables = standing_map.get(key, [])
        source_pages = list(OrderedDict.fromkeys(game.get("source_page") for game in games if game.get("source_page")))
        stages = OrderedDict()
        for game in games:
            stages.setdefault(game.get("stage") or "Без стадии", []).append(game["ref"])
        kind_label = KIND_NAMES.get(kind, kind or "Турнир")
        description = (f"{kind_label} «{name}» · {season}. В архиве {len(games)} проверенных матчей"
                       f" в формате {format_label}. Сохранены стадии, счета и ссылки на источники; "
                       "таблицы не выводятся из результатов автоматически.")
        bracket_groups = OrderedDict()
        for row in all_series:
            bracket_groups.setdefault(row.get("league") or "Общая сетка", []).append(row)
        brackets = [{"name": league, **_bracket(rows, matches_by_ref)} for league, rows in bracket_groups.items()]
        tournaments.append({
            "id": public_id, "name": name, "season": season, "kind": kind,
            "kind_label": kind_label, "formats": formats, "format_label": format_label,
            "description": description,
            "facts": [{"label": "Матчей", "value": len(games)},
                      {"label": "Формат", "value": format_label},
                      {"label": "Серий", "value": len(series_rows)},
                      {"label": "Таблиц", "value": len(tables)},
                      {"label": "Даты", "value": "не указаны"}],
            "match_refs": [game["ref"] for game in games],
            "standing_refs": [row.get("ref") for row in tables],
            "series_refs": [row["ref"] for row in all_series],
            "player_names": list(OrderedDict.fromkeys(name for game in games for side in game["sides"] for name in side)),
            "stages": [{"name": stage, "match_refs": refs} for stage, refs in stages.items()],
            "brackets": brackets, "source_pages": source_pages,
        })
    return sorted(tournaments, key=lambda row: (_season_key(row["season"]), row["name"]), reverse=True)


def _identity_index(aliases):
    result = {}
    for canonical, names in (aliases or {}).items():
        for name in [canonical, *(names or [])]:
            result.setdefault(_fold(name), canonical)
    return result


def _build_players(matches, tournaments, aliases):
    tournament_ids = {ref: row["id"] for row in tournaments for ref in row["match_refs"]}
    identities = _identity_index(aliases)
    players = OrderedDict()
    for game in matches:
        scores = effective_scores(game)
        for side_index, side in enumerate(game.get("sides", [])):
            for name in side:
                row = players.setdefault(name, {
                    "id": _stable_id("p", name), "player": name, "aliases": [],
                    "canonical_player": None, "identity_status": "ник не подтверждён",
                    "stats": {"matches": 0, "wins": 0, "draws": 0, "losses": 0,
                              "points_for": 0, "points_against": 0, "point_diff": 0,
                              "overtime": 0, "technical": 0},
                    "tournament_ids": [], "match_refs": [], "rivals": [],
                })
                stats = row["stats"]
                own, other = scores[side_index], scores[1 - side_index]
                stats["matches"] += 1
                stats["wins"] += own > other
                stats["draws"] += own == other
                stats["losses"] += own < other
                stats["points_for"] += own
                stats["points_against"] += other
                stats["point_diff"] += own - other
                stats["overtime"] += game.get("phase") == "overtime"
                stats["technical"] += bool(game.get("technical"))
                row["match_refs"].append(game["ref"])
                tournament_id = tournament_ids[game["ref"]]
                if tournament_id not in row["tournament_ids"]:
                    row["tournament_ids"].append(tournament_id)
                for opponent in game["sides"][1 - side_index]:
                    rival = next((item for item in row["rivals"] if item["player"] == opponent), None)
                    if rival is None:
                        rival = {"player": opponent, "matches": 0, "wins": 0, "draws": 0, "losses": 0}
                        row["rivals"].append(rival)
                    rival["matches"] += 1
                    rival["wins"] += own > other
                    rival["draws"] += own == other
                    rival["losses"] += own < other
    return players


def build_archive(carrier):
    matches = [game for game in carrier.get("matches", []) if not game.get("review")]
    aliases = carrier.get("player_aliases") or {}
    identities = _identity_index(aliases)
    tournaments = _build_tournaments(matches, carrier.get("standings", []))
    series = []
    for tournament in tournaments:
        tournament_matches = [game for game in matches if tournament_id(game) == tournament["id"]]
        tournament_series = _build_series(tournament_matches)
        series.extend(tournament_series)
        series_match_refs = {ref for row in tournament_series for ref in row["match_refs"]}
        series.extend(_singleton_series(game) for game in tournament_matches
                      if _is_playoff(game.get("stage")) and game["ref"] not in series_match_refs)
    players = _build_players(matches, tournaments, aliases)
    for row in players.values():
        canonical = identities.get(_fold(row["player"]))
        if canonical:
            row["canonical_player"] = canonical
            row["identity_status"] = "связан с каталогом"
            known = aliases.get(canonical) or []
            row["aliases"] = list(OrderedDict.fromkeys(name for name in known
                                                       if name not in (canonical, row["player"])))
        row["rivals"].sort(key=lambda item: (-item["matches"], -item["wins"], _fold(item["player"])))
    return {
        "tournaments": tournaments,
        "series": sorted(series, key=lambda row: (row["tournament_id"], row["round_order"], row["ref"])),
        "players": sorted(players.values(), key=lambda row: (-row["stats"]["matches"], _fold(row["player"]))),
    }

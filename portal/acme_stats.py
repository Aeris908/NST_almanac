"""Статистика ACME-архива: производные данные переданного снимка читателя БД."""

import re
from collections import Counter, OrderedDict

from portal.acme_archive import build_archive, effective_scores

FORMATS = (("1x1", "1×1"), ("2x2", "2×2"), ("3x3", "3×3"))
SOURCE_NAMES = {"vk_post": "VK-обсуждения", "wiki": "VK-вики", "api": "Sportcup"}


def _season_key(value):
    return [int(part) if part.isdigit() else part.casefold() for part in re.split(r"(\d+)", value or "")]


def _source_kind(game):
    kinds = [kind for kind, _ in game.get("links", [])]
    return next((kind for kind in kinds if kind in SOURCE_NAMES), "vk_post")


def build_statistics(carrier):
    matches = [game for game in carrier.get("matches", []) if not game.get("review")]
    tournaments = OrderedDict()
    seasons = set()
    players = {}
    source_counts = Counter()
    total_points = overtime = technical = 0
    for game in matches:
        tournaments.setdefault(game["tournament"], {"name": game["tournament"], "season": game["season"],
                                                    "kind": game["kind"], "count": 0})["count"] += 1
        seasons.add(game["season"])
        source_counts[_source_kind(game)] += 1
        overtime += game.get("phase") == "overtime"
        technical += bool(game.get("technical"))
        scores = effective_scores(game)
        total_points += sum(scores)
        for side_index, side in enumerate(game.get("sides", [])):
            for name in side:
                row = players.setdefault(name, {"player": name, "matches": 0, "wins": 0, "losses": 0,
                                                "points_for": 0, "points_against": 0, "point_diff": 0})
                own, other = scores[side_index], scores[1 - side_index]
                row["matches"] += 1
                row["wins"] += own > other
                row["losses"] += own < other
                row["points_for"] += own
                row["points_against"] += other
                row["point_diff"] += own - other
    leaders = sorted(players.values(), key=lambda row: (-row["points_for"], -row["point_diff"], row["player"].casefold()))
    format_counts = Counter(game.get("format") for game in matches)
    report = carrier.get("report") or []
    if isinstance(report, dict):
        report_rows = report.get("sources", [])
        import_summary = report.get("import_summary") or {}
    else:
        report_rows = report
        import_summary = {}
    review_matches = carrier.get("review_matches", carrier.get("matches", []))
    conflicts = sum(bool(game.get("review")) for game in review_matches)
    series_count = sum(row["source_type"] == "series" for row in build_archive(carrier)["series"])
    return {
        "summary": {"matches": len(matches), "tournaments": len(tournaments), "seasons": len(seasons),
                    "series": series_count, "total_points": total_points, "overtime": overtime,
                    "technical": technical},
        "tournaments": list(tournaments.values()),
        "seasons": sorted(seasons, key=_season_key, reverse=True),
        "formats": [{"value": value, "label": label, "count": format_counts[value]}
                    for value, label in FORMATS if format_counts[value]],
        "leaders": leaders,
        "featured": matches[0] if matches else None,
        "standings": carrier.get("standings", []),
        "sources": {
            "available": sum(row.get("status") == "imported" for row in report_rows),
            "unavailable": sum(row.get("status") == "unavailable" for row in report_rows),
            "groups": [{"name": SOURCE_NAMES[kind], "kind": "vk" if kind == "vk_post" else kind,
                        "matches": source_counts[kind]}
                       for kind in ("vk_post", "wiki", "api") if source_counts[kind]],
            "report": report_rows,
        },
        "review": {"matches": conflicts, "rows": import_summary.get("review_rows", conflicts),
                   "unknown_players": import_summary.get("unknown_players", 0),
                   "source_conflicts": import_summary.get("source_conflicts", conflicts)},
    }

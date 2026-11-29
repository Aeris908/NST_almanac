"""Офлайн-разбор локальных ACME-источников в единый носитель."""

import hashlib
import html
import json
import re
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VK_DUMP = ROOT / "data" / "vk_dump_2026-11-03" / "comments"
GROUP_ID = 66162180
SOURCE = "acme_basketball"

TOPICS = {
    "54955233": ("Tiny Toon/ACME All-Stars Season 10", "Season 10", "league", "1x1"),
    "50527676": ("Tiny Toon/ACME All-Stars Season 9", "Season 9", "league", "1x1"),
    "49760776": ("Tiny Toon/ACME All-Stars Team Season 5", "Team Season 5", "team", "2x2"),
    "49501162": ("Tiny Toon/ACME All-Stars Season 8", "Season 8", "league", "1x1"),
    "47256293": ("Tiny Toon/ACME All-Stars Season 7", "Season 7", "league", "1x1"),
    "40818070": ("Tiny Toon/ACME All-Stars Season 6", "Season 6", "league", "1x1"),
    "40367869": ("Tiny Toon/ACME All-Stars Team Season 4", "Team Season 4", "team", "2x2"),
    "40171359": ("ACME Cup Season 1", "ACME Cup Season 1", "cup", "1x1"),
    "39343745": ("Tiny Toon/ACME All-Stars Season 5", "Season 5", "league", "1x1"),
    "36041067": ("ACME Team Season 3", "Team Season 3", "team", "2x2"),
    "35000482": ("Tiny Toon/ACME All-Stars Season 4", "Season 4", "league", "1x1"),
    "33381890": ("Two Bunnies, One Cup", "Two Bunnies, One Cup", "cup", "2x2"),
    "53654240": ("ACMEMANIA 24/25", "ACMEMANIA 24/25", "special", "3x3"),
    "49278717": ("ACMEMANIA 2022", "ACMEMANIA 2022", "special", "1x1"),
    "37989231": ("ACMEMANIA 2018", "ACMEMANIA 2018", "special", "1x1"),
    "31804947": ("ACME 4P", "ACME 4P", "special", None),
}
WIKI_PAGES = {
    "p51639594.html": ("ACME Season 4", "Season 4", "league", "1x1"),
    "p52750753.html": ("ACME Season 5", "Season 5", "league", "1x1"),
    "p52086209.html": ("ACME Team Season 3", "Team Season 3", "team", "2x2"),
}
SCORE = re.compile(r"(?<![\d:])(\d{1,3})\s*:\s*(\d{1,3})(?![\d:])")
SEPARATOR = re.compile(r"\s+(?:vs|[-–])\s+", re.IGNORECASE)
BASKET = re.compile(r"\bбаскет(?:бол)?\b", re.IGNORECASE)
OTHER_GAME = re.compile(r"\b(футбол|soccer|боулинг|хоккей|голбол|мини[- ]?футбол)\b", re.IGNORECASE)
EXAMPLE = re.compile(r"ПРИМЕР\s+(?:ВЫКЛАДЫВАНИЯ|ОФОРМЛЕНИЯ)", re.IGNORECASE)
PLAYOFF = re.compile(r"полуфинал|четвертьфинал|1/16|1/8|1/4|1/2|финал|3-е место", re.IGNORECASE)


def _fold(text):
    return " ".join(html.unescape(str(text or "")).split())


def _key(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:20]


def _identity(tournament, stage, league, tour, sides, game_index=None):
    rosters = sorted(tuple(sorted(_fold(name).casefold() for name in side)) for side in sides)
    return _key([tournament, stage, league, tour, rosters, game_index])


def topic_url(topic_id, comment):
    offset = int(comment.get("pos") or 0) // 20 * 20
    return f"https://vk.com/topic-{GROUP_ID}_{topic_id}?offset={offset}#post{comment.get('id')}"


def _side(raw):
    names = [_fold(part) for part in raw.split("&")]
    if not names or any(not name for name in names):
        raise ValueError("пустая сторона")
    if len(set(name.casefold() for name in names)) != len(names):
        raise ValueError("игрок повторяется в составе")
    return names


def _score(raw):
    found = SCORE.search(raw)
    if not found:
        raise ValueError("нет счёта")
    technical = bool(re.search(r"\bТП\b|technical", raw, re.IGNORECASE))
    overtime = bool(re.search(r"\bОТ\b|\bOT\b|overtime", raw, re.IGNORECASE))
    return (int(found.group(1)), int(found.group(2))), technical, overtime


def _context(line, league, tour, stage):
    clean = re.sub(r"^баскет(?:бол)?[\s.,:–-]*", "", line, flags=re.IGNORECASE).strip(" .")
    low = clean.casefold()
    if "средняя лига" in low:
        league = "Средняя лига"
    elif "высшая лига" in low:
        league = "Высшая лига"
    elif "первая лига" in low:
        league = "Первая лига"
    elif re.search(r"группа\s*[a-zа-я]", low):
        league = clean
    round_match = re.search(r"\b(\d+)\s*тур(?:а)?\b", low)
    if round_match:
        tour = f"{round_match.group(1)} тур"
    if PLAYOFF.search(clean):
        stage = clean.strip(" .")
        tour = None
    return league, tour, stage


def parse_comment(text, topic_id, comment):
    """Баскетбольные события одного комментария; порядок источников сохраняется."""
    config = TOPICS[str(topic_id)]
    if config[3] is None:
        return []
    tournament, season, kind, default_format = config
    active = False
    skipping_example = False
    league = tour = stage = None
    games = []
    for raw_line in str(text or "").splitlines():
        line = _fold(raw_line)
        if not line:
            skipping_example = False
            continue
        if EXAMPLE.search(line):
            skipping_example = True
            continue
        if skipping_example:
            continue
        if BASKET.search(line) and not SCORE.search(line):
            active = True
            league, tour, stage = _context(line, league, tour, stage)
            continue
        if OTHER_GAME.search(line) and not SCORE.search(line):
            active = False
            continue
        if not active:
            continue
        if not SCORE.search(line):
            if PLAYOFF.search(line) or re.search(r"группа|лига|\d+\s*тур", line, re.IGNORECASE):
                league, tour, stage = _context(line, league, tour, stage)
            continue
        score_at = SCORE.search(line)
        pair_text = line[:score_at.start()].strip(" .,–-")
        score_text = line[score_at.start():]
        parts = SEPARATOR.split(pair_text, maxsplit=1)
        if len(parts) != 2:
            continue
        try:
            sides = [_side(parts[0]), _side(parts[1])]
            first, technical, overtime = _score(score_text)
        except ValueError:
            continue
        if len({len(side) for side in sides}) != 1 or len(sides[0]) not in (1, 2, 3):
            continue
        groups = list(re.finditer(r"\(([^()]*)\)", score_text))
        inner_scores = [tuple(map(int, pair)) for pair in SCORE.findall(groups[0].group(1))] if groups else []
        source_text = str(text or "")
        common = {
            "tournament": tournament, "season": season, "kind": kind,
            "format": f"{len(sides[0])}x{len(sides[0])}",
            "league": league, "tour": tour, "stage": stage or ("Плей-офф" if PLAYOFF.search(line) else "Регулярный сезон"),
            "sides": sides, "phase": "overtime" if overtime else "regular",
            "technical": technical, "overtime_score": None, "series_ref": None,
            "source_text": source_text, "source_locator": f"topic-{topic_id}#post{comment.get('id')}",
            "source_page": f"topic-{topic_id}", "links": [("vk_post", topic_url(topic_id, comment))],
            "note": line, "played_on": None,
        }
        base_ref = _identity(tournament, common["stage"], league, tour, sides)
        if len(groups) == 1 and len(inner_scores) > 1 and not overtime:
            for index, scores in enumerate(inner_scores, start=1):
                games.append({**common, "scores": scores, "game_index": index,
                              "series_ref": base_ref, "ref": f"{base_ref}:{index}"})
        else:
            if len(groups) == 1 and len(inner_scores) == 1 and overtime:
                common["overtime_score"] = inner_scores[0]
            games.append({**common, "scores": first, "game_index": None})
    return games


class _Tables(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.events = []
        self.table = None
        self.row = None
        self.cell = None
        self.heading = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "table":
            self.table = {"attrs": attrs, "rows": []}
        elif self.table is not None and tag == "tr":
            self.row = []
        elif self.row is not None and tag in ("th", "td"):
            self.cell = []
        elif self.table is None and tag == "h2":
            self.heading = []

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)
        elif self.heading is not None:
            self.heading.append(data)

    def handle_endtag(self, tag):
        if tag in ("th", "td") and self.cell is not None:
            self.row.append(_fold("".join(self.cell)))
            self.cell = None
        elif tag == "tr" and self.row is not None:
            self.table["rows"].append(self.row)
            self.row = None
        elif tag == "table" and self.table is not None:
            self.events.append(("table", self.table))
            self.table = None
        elif tag == "h2" and self.heading is not None:
            self.events.append(("h2", _fold("".join(self.heading))))
            self.heading = None


def _standings_rows(table):
    if not table["rows"]:
        return []
    headers = [cell.casefold() for cell in table["rows"][0]]
    mapping = {"rank": 0, "label": 1}
    for index, header in enumerate(headers):
        if header in ("и", "игр"):
            mapping["games"] = index
        elif header in ("в", "поб"):
            mapping["wins"] = index
        elif header == "во":
            mapping["overtime_wins"] = index
        elif header == "по":
            mapping["overtime_losses"] = index
        elif header in ("п", "пор"):
            mapping["losses"] = index
        elif header == "нич":
            mapping["draws"] = index
        elif header in ("рзн", "+/-"):
            mapping["point_diff"] = index
        elif header in ("о", "очк"):
            mapping["points"] = index
    rows = []
    for cells in table["rows"][1:]:
        if len(cells) < 2 or not cells[0].isdigit():
            continue
        row = {key: cells[index] if index < len(cells) else None for key, index in mapping.items()}
        rows.append(row)
    return rows


def parse_wiki(path):
    path = Path(path)
    tournament, season, kind, default_format = WIKI_PAGES[path.name]
    parser = _Tables()
    parser.feed(path.read_text(encoding="utf-8"))
    stage = None
    heading = None
    matches, standings = [], []
    for event, value in parser.events:
        if event == "h2":
            stage = value
            continue
        if event != "table":
            continue
        rows = value["rows"]
        classes = value["attrs"].get("class", "")
        if "wiki-table-compact" in classes and rows and len(rows[0]) == 1:
            heading = rows[0][0]
            continue
        if heading and rows and len(rows[0]) >= 3 and rows[0][1].casefold() in ("игрок", "команда"):
            parsed_rows = _standings_rows(value)
            standings.append({"ref": _key([tournament, heading, "standings"]), "tournament": tournament,
                              "season": season, "kind": kind, "stage": "Регулярный сезон",
                              "league": heading, "rows": parsed_rows,
                              "source_page": path.name, "source_locator": heading,
                              "source_text": json.dumps(rows, ensure_ascii=False)})
            heading = None
            continue
        if not rows or len(rows[0]) != 6:
            continue
        for row in rows:
            if len(row) != 6:
                continue
            labels = SEPARATOR.split(row[0], maxsplit=1)
            if len(labels) != 2:
                continue
            try:
                sides = [_side(labels[0]), _side(labels[1])]
            except ValueError:
                continue
            base_ref = _identity(tournament, stage, None, None, sides)
            for game_index, raw in enumerate(row[1:], start=1):
                if raw == "*" or not SCORE.search(raw):
                    continue
                scores, technical, overtime = _score(raw)
                if len({len(side) for side in sides}) != 1:
                    continue
                matches.append({
                    "ref": f"{base_ref}:{game_index}", "series_ref": base_ref,
                    "game_index": game_index, "tournament": tournament, "season": season,
                    "kind": kind, "format": f"{len(sides[0])}x{len(sides[0])}",
                    "stage": stage, "league": None, "tour": None, "sides": sides,
                    "scores": scores, "phase": "overtime" if overtime else "regular",
                    "technical": technical, "overtime_score": None,
                    "source_page": path.name, "source_locator": f"{stage}:{row[0]}:{game_index}",
                    "source_text": raw, "note": raw, "played_on": None,
                    "links": [("wiki", f"https://vk.com/page-{GROUP_ID}_{path.stem}")],
                })
    return {"matches": matches, "standings": standings}


def parse_sportcup(data, league, tournament="ACME Season 9", season="Season 9"):
    games = []
    for row in data.get("list", []):
        if row.get("resultStatus") != "FINAL":
            continue
        sides = [[row["member1"]["title"]], [row["member2"]["title"]]]
        scores = (row["scoreMember1"], row["scoreMember2"])
        technical = bool(row.get("technicalWin"))
        common = {
            "tournament": tournament, "season": season, "kind": "league", "format": "1x1",
            "stage": "Плей-офф" if row.get("type") != "USUAL" else "Регулярный сезон",
            "league": league, "tour": f"{row.get('round')} тур" if row.get("type") == "USUAL" else None,
            "sides": sides, "technical": technical, "phase": "regular", "overtime_score": None,
            "source_page": row.get("tournamentUuid") or data.get("tournamentUuid"),
            "source_locator": row.get("uuid"), "source_text": json.dumps(row, ensure_ascii=False, sort_keys=True),
            "note": "", "played_on": None,
            "links": [("api", f"https://sportcup.org/rest/public/tournaments/{data.get('tournamentUuid')}/games")],
        }
        base_ref = _identity(tournament, common["stage"], league, common["tour"], sides)
        sets = row.get("sets") or []
        if sets:
            for index, leg in enumerate(sets, start=1):
                games.append({**common, "scores": (leg["scoreMember1"], leg["scoreMember2"]),
                              "ref": f"{base_ref}:{index}", "series_ref": base_ref, "game_index": index})
        elif row.get("type") != "USUAL":
            games.append({**common, "scores": scores, "ref": base_ref, "series_ref": base_ref,
                          "game_index": None, "note": "итог серии, счета ног не опубликованы"})
        else:
            games.append({**common, "scores": scores, "ref": base_ref, "series_ref": None,
                          "game_index": None, "note": ""})
    return games


def _canonical_scores(game):
    left = tuple(sorted(name.casefold() for name in game["sides"][0]))
    right = tuple(sorted(name.casefold() for name in game["sides"][1]))
    scores = tuple(game["scores"])
    return scores if left <= right else scores[::-1]


def _merge(games):
    merged = {}
    order = []
    occurrences = {}
    signatures = {}
    for game in games:
        base = game.get("series_ref") or _identity(game["tournament"], game["stage"], game.get("league"),
                                                   game.get("tour"), game["sides"])
        game_index = game.get("game_index")
        signature = _canonical_scores(game)
        if game_index:
            ref = f"{base}:{game_index}"
        elif game.get("tour"):
            ref = base
        else:
            seen = occurrences.setdefault(base, {})
            if signature not in seen:
                seen[signature] = len(seen) + 1
            ref = f"{base}:occurrence-{seen[signature]}"
        if ref not in merged:
            merged[ref] = dict(game)
            merged[ref]["ref"] = ref
            order.append(ref)
            signatures[ref] = signature
        else:
            kept = merged[ref]
            kept["links"] = list(dict.fromkeys(kept.get("links", []) + game.get("links", [])))
            if signatures[ref] != signature:
                kept["review"] = "source_conflict"
    return [merged[ref] for ref in order]


def build(root=ROOT):
    """Собрать носитель только из локальных снимков."""
    root = Path(root)
    games, standings, report = [], [], []
    for topic_id, config in TOPICS.items():
        path = root / "data" / "vk_dump_2026-11-03" / "comments" / f"{topic_id}.json"
        if not path.exists():
            report.append({"source": "vk", "ref": topic_id, "tournament": config[0], "status": "unavailable"})
            continue
        dump = json.loads(path.read_text(encoding="utf-8"))
        parsed = []
        for comment in dump.get("comments", []):
            parsed.extend(parse_comment(comment.get("text", ""), topic_id, comment))
        games.extend(parsed)
        report.append({"source": "vk", "ref": topic_id, "tournament": config[0],
                       "status": "imported" if parsed else "unavailable", "comments": len(dump.get("comments", [])),
                       "matches": len(parsed)})
    for filename in WIKI_PAGES:
        path = root / "wiki" / filename
        if not path.exists():
            continue
        parsed = parse_wiki(path)
        games.extend(parsed["matches"])
        standings.extend(parsed["standings"])
        report.append({"source": "wiki", "ref": filename, "tournament": WIKI_PAGES[filename][0],
                       "status": "imported", "matches": len(parsed["matches"]), "standings": len(parsed["standings"])})
    sport_files = sorted((root / "data").glob("acme-sportcup-*.json"))
    for path in sport_files:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict) or "list" not in data:
            continue
        league = "Middle" if "middle" in path.name.lower() else "Top"
        parsed = parse_sportcup(data, league)
        games.extend(parsed)
        report.append({"source": "sportcup", "ref": path.name, "tournament": "ACME Season 9",
                       "status": "imported", "matches": len(parsed)})
    report.append({"source": "oball", "ref": "oball", "status": "unavailable",
                   "reason": "нет проверенного локального снимка"})
    return {"version": 1, "matches": _merge(games), "standings": standings, "report": report}

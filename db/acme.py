"""Публичный ACME-срез из SQLite/Postgres; JSON дополняет только архивные сведения.

``acme_from_db(db_path=None, metadata=None)`` возвращает снимок для ``build_archive`` /
``build_statistics`` и ленивых чанков: matches, standings, player_aliases, report,
review_matches, parity. У матчей ``scores`` — буквально числа из match_sides,
``scores_final=True`` запрещает ещё раз прибавлять ОТ из исходного протокола.
``ref`` сохраняет source_ref; без него используется db:<id>. Коллизии публичных ref
разрешаются с учётом всех исходных ключей, включая ключи с префиксами source:/db:.
Сам source_ref (включая NULL) и source передаются отдельно, без подмены.
"""

import re
from collections import Counter, defaultdict
from copy import deepcopy
from pathlib import Path

from db import store, transactions
from portal.acme_archive import effective_scores

SOURCE = "acme_basketball"

# В баскетболе есть и демонстрационный матч другого турнира. ACME определяется
# происхождением матча/таблицы, а не названием и не одним лишь discipline_id=2.
MATCHES_SQL = """
select m.id, m.source, m.source_ref, m.source_locator, m.source_page, m.source_text,
       m.note, m.played_on, m.phase, m.status, m.game_index, m.series_id, m.league, m.tour,
       m.series_detail, m.order_in_source, m.manual, t.name as tournament, t.season, t.kind,
       s.name as stage
from matches m
join tournaments t on t.id=m.tournament_id
join disciplines d on d.id=t.discipline_id
join stages s on s.id=m.stage_id
where d.slug='basketball' and m.hidden_by is null
  and m.status in ('played', 'technical')
  and (m.source=?
       or exists (select 1 from matches origin
                  where origin.tournament_id=t.id and origin.source=?)
       or exists (select 1 from standings origin
                  where origin.tournament_id=t.id and origin.source=?))
order by m.order_in_source, m.id
"""

SIDES_SQL = """
select s.id, s.match_id, s.side_index, s.score, s.outcome, s.label, s.roster
from match_sides s join matches m on m.id=s.match_id
join tournaments t on t.id=m.tournament_id
join disciplines d on d.id=t.discipline_id
where d.slug='basketball' order by s.match_id, s.side_index
"""

PLAYERS_SQL = """
select sp.side_id, p.nick from side_players sp
join players p on p.id=sp.player_id
join match_sides s on s.id=sp.side_id
join matches m on m.id=s.match_id
join tournaments t on t.id=m.tournament_id
join disciplines d on d.id=t.discipline_id
where d.slug='basketball' order by sp.side_id, sp.seat_index, sp.id
"""

LINKS_SQL = """
select l.match_id, l.kind, l.url from match_links l
join matches m on m.id=l.match_id
join tournaments t on t.id=m.tournament_id
join disciplines d on d.id=t.discipline_id
where d.slug='basketball' order by l.match_id, l.id
"""

STANDINGS_SQL = """
select st.id, st.source, st.source_ref, st.stage, st.league, st.source_url,
       st.source_locator, st.source_hash, t.name as tournament, t.season, t.kind
from standings st join tournaments t on t.id=st.tournament_id
join disciplines d on d.id=t.discipline_id
where st.source=? and d.slug='basketball' order by st.id
"""

STANDING_ROWS_SQL = """
select r.* from standing_rows r join standings st on st.id=r.standings_id
where st.source=? order by r.standings_id, r.id
"""

STANDING_NUMBERS = ("rank", "games", "wins", "overtime_wins", "overtime_losses", "losses",
                    "draws", "points_for", "points_against", "point_diff", "points")


def _rows(con, sql, params=()):
    cursor = con.execute(sql, params)
    names = [column[0] for column in cursor.description]
    return [dict(zip(names, row)) for row in cursor]


def _metadata_index(rows):
    return {(row.get("source", SOURCE), row.get("source_ref", row.get("ref"))): row
            for row in rows}


def _names(side, linked):
    """Редакторский roster важнее подписи, полная подпись важнее неполного JOIN.

    Импортёр сжимает seat_index известных игроков, пропуская неизвестных. Поэтому
    дополнять подпись по номерам мест нельзя: неизвестный мог стоять и первым.
    Написания исходника не склеиваются с каноническими никами без решения человека.
    """
    text = side["roster"] if side["roster"] is not None else side["label"]
    if text:
        return [name.strip() for name in text.split("&") if name.strip()]
    return list(linked)


def _series_refs(records, metadata):
    """Сохранить старые публичные ссылки, но не восстановить старый состав серии."""
    refs_by_id, ids_by_ref = defaultdict(set), defaultdict(set)
    for row in records:
        series_id = row["series_id"]
        original = metadata.get((row["source"], row["source_ref"]), {})
        ref = original.get("series_ref")
        if series_id is not None and ref:
            refs_by_id[series_id].add(ref)
            ids_by_ref[ref].add(series_id)
    result = {}
    for row in records:
        series_id = row["series_id"]
        if series_id is None:
            continue
        refs = refs_by_id[series_id]
        ref = next(iter(refs)) if len(refs) == 1 else None
        result[series_id] = ref if ref and len(ids_by_ref[ref]) == 1 else f"db-series:{series_id}"
    return result


def _public_refs(records):
    """Не занять исходный ref префиксом другого источника или резервным db:<id>."""
    counts = Counter(row["source_ref"] for row in records if row["source_ref"] is not None)
    reserved, used, result = set(counts), set(), {}
    for row in sorted(records, key=lambda item: item["id"]):
        match_id, source, original = row["id"], row["source"], row["source_ref"]
        if original is not None and (source == SOURCE or counts[original] == 1):
            result[match_id] = original
            used.add(original)
            continue
        ref = f"{source}:{original}" if original is not None else f"db:{match_id}"
        suffix = 0
        while ref in reserved or ref in used:
            ref = f"db:{match_id}" + (f":{suffix}" if suffix else "")
            suffix += 1
        result[match_id] = ref
        used.add(ref)
    return result


def _matches(con, metadata):
    records = _rows(con, MATCHES_SQL, (SOURCE, SOURCE, SOURCE))
    sides, linked, links = defaultdict(list), defaultdict(list), defaultdict(list)
    for row in _rows(con, SIDES_SQL):
        sides[row["match_id"]].append(row)
    for row in _rows(con, PLAYERS_SQL):
        linked[row["side_id"]].append(row["nick"])
    for row in _rows(con, LINKS_SQL):
        links[row["match_id"]].append([row["kind"], row["url"]])
    series_refs = _series_refs(records, metadata)
    public_refs = _public_refs(records)
    matches = []
    incomplete_sides = partial_sides = missing_slots = 0
    incomplete_matches = set()
    for record in records:
        match_id = record["id"]
        side_rows = sides[match_id]
        if [side["side_index"] for side in side_rows] != [0, 1]:
            raise ValueError(f"ACME-матч {match_id}: нужны стороны 0 и 1")
        names = [_names(side, linked[side["id"]]) for side in side_rows]
        if not all(names) or any(side["score"] is None for side in side_rows):
            raise ValueError(f"ACME-матч {match_id}: нет состава или итогового счёта")
        original = metadata.get((record["source"], record["source_ref"]), {})
        stored_scores = [side["score"] for side in side_rows]
        for side, roster in zip(side_rows, names):
            missing = max(0, len(roster) - len(linked[side["id"]]))
            if missing:
                incomplete_sides += 1
                partial_sides += bool(linked[side["id"]])
                missing_slots += missing
                incomplete_matches.add(match_id)
        matches.append({
            **record, "ref": public_refs[match_id],
            "sides": names, "scores": stored_scores, "score_origin": "db_sides",
            "outcomes": [side["outcome"] for side in side_rows], "scores_final": True,
            "format": f"{len(names[0])}x{len(names[1])}",
            "technical": record["status"] == "technical",
            "series_ref": series_refs.get(record["series_id"]),
            "overtime_score": deepcopy(original.get("overtime_score")),
            "links": links[match_id],
        })
    return matches, {"incomplete_sides": incomplete_sides, "partial_sides": partial_sides,
                     "incomplete_matches": len(incomplete_matches), "missing_player_slots": missing_slots}


def parity_report(matches, metadata):
    """Явно сравнить БД с источником, ничего не исправляя и не подменяя в matches.

    Счёт из носителя и его трактовка ОТ служат только доказательством расхождения.
    В частности, старая строка БД 78:78 не превращается молча в 90:102 из note.
    """
    original_rows = [row for row in metadata.get("matches", []) if not row.get("review")]
    original = _metadata_index(original_rows)
    current = {(row["source"], row["source_ref"]): row for row in matches}
    original_counts = Counter((row.get("source", SOURCE), row.get("source_ref", row.get("ref")))
                              for row in original_rows)
    current_counts = Counter((row["source"], row["source_ref"]) for row in matches
                             if row["source_ref"] is not None)

    def keys(rows):
        return [{"source": source, "source_ref": ref}
                for source, ref in sorted(rows, key=lambda key: (str(key[0]), str(key[1])))]

    discrepancies = []
    for key in sorted(original.keys() & current.keys(), key=str):
        source, database = original[key], current[key]
        source_effective = list(effective_scores(source))
        if source_effective != database["scores"]:
            discrepancies.append({
                "source": key[0], "source_ref": key[1], "match_id": database["id"],
                "database_scores": list(database["scores"]), "database_outcomes": list(database["outcomes"]),
                "database_note": database["note"], "database_locator": database["source_locator"],
                "source_scores": list(source.get("scores") or []), "source_effective_scores": source_effective,
                "source_note": source.get("note"), "source_locator": source.get("source_locator"),
                "manual": bool(database["manual"]),
            })
    return {"available": "matches" in metadata,
            "carrier_matches": len(original_rows), "database_matches": len(matches),
            "matched_keys": len(original.keys() & current.keys()),
            "missing_keys": keys(original.keys() - current.keys()) if "matches" in metadata else [],
            "extra_keys": keys(current.keys() - original.keys()) if "matches" in metadata else [],
            "duplicate_carrier_keys": keys(key for key, count in original_counts.items() if count > 1),
            "duplicate_database_keys": keys(key for key, count in current_counts.items() if count > 1),
            "score_discrepancies": discrepancies}


def _number(value):
    """Числовая проекция импорта, не попытка толковать архивную запись РЗН."""
    found = re.search(r"-?\d+", str(value if value is not None else "").replace("−", "-"))
    return int(found.group()) if found else None


def _standing_row(record, original):
    row = deepcopy(original)
    row["label"] = record["participant_label"]
    for key in STANDING_NUMBERS:
        # Например, архивное «780-530» импортировано числом 780. Не превращаем
        # исходный РЗН в выдуманную разницу и не теряем второе число на витрине.
        if key in original and _number(original[key]) == record[key]:
            continue
        if record[key] is not None or key in original:
            row[key] = record[key]
    for key in ("note", "source_text"):
        if key in original or (record[key] and record[key] != record["participant_label"]):
            row[key] = record[key]
    return row


def _standings(con, metadata):
    grouped = defaultdict(list)
    for row in _rows(con, STANDING_ROWS_SQL, (SOURCE,)):
        grouped[row["standings_id"]].append(row)
    result = []
    for record in _rows(con, STANDINGS_SQL, (SOURCE,)):
        original = metadata.get((record["source"], record["source_ref"]), {})
        originals = {row.get("label"): row for row in original.get("rows", [])}
        result.append({
            **record, "ref": record["source_ref"],
            "source_page": original.get("source_page"),
            "source_text": original.get("source_text"),
            "rows": [_standing_row(row, originals.get(row["participant_label"], {}))
                     for row in grouped[record["id"]]],
        })
    return result


def acme_from_db(db_path=None, metadata=None):
    """Прочитать актуальный публичный срез без записей, импорта и fallback на JSON.

    Область: источник ACME и остальные строки его баскетбольных турниров (включая
    редакторские); hidden_by, void и scheduled не входят в сыгранный архив.
    Метаданные необязательны: без них остаются матчи, составы, протоколы, ссылки,
    числовые таблицы и серии с db-series:<id> вместо старого архивного ref.
    Путь/DSN передаётся в store.connect; модуль не читает .env и не выбирает backend.
    """
    target = db_path or store.DB_PATH
    if not store.is_pg(target) and not Path(target).is_file():
        raise FileNotFoundError("Нет базы ACME; сначала выполните импорт db/import_acme_basketball.py")
    metadata = metadata or {}
    con = store.connect(target)
    try:
        with transactions.read_snapshot(con):
            matches, coverage = _matches(con, _metadata_index(metadata.get("matches", [])))
            standings = _standings(con, _metadata_index(metadata.get("standings", [])))
            aliases = {}
            for nick, alias in con.execute(
                "select p.nick,a.alias from player_aliases a join players p on p.id=a.player_id order by a.id"
            ):
                aliases.setdefault(nick, []).append(alias)
            return {"version": 1, "matches": matches, "standings": standings,
                    "parity": {**parity_report(matches, metadata), "roster_coverage": coverage},
                    "player_aliases": aliases, "report": deepcopy(metadata.get("report", [])),
                    "review_matches": deepcopy([row for row in metadata.get("matches", []) if row.get("review")])}
    finally:
        con.close()

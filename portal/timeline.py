"""Хронология архивных свидетельств: только явные поля SQLite, без исторических догадок.

Год документа и календарная отметка строки — разные виды свидетельств. Поле
``played_on`` не превращается в дату начала турнира, а ``source_date_raw`` и порядок
источника вообще не используются для датировки. Соединение всегда read-only;
импорт сборщиков, конфигурации окружения и сетевые обращения не нужны.
"""

import json
import re
import sqlite3
from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

from db import store
from portal.season_links import football_leagues

DEFAULT_DB = Path(__file__).resolve().parent.parent / "data" / "nst.db"
IGNORED_DISCIPLINES = {"dodgeball", "mini_battles"}
YEAR_PATTERN = re.compile(r"([0-9]{4})(?:\s*[-–—]\s*([0-9]{4}))?(?:\s*\([^()0-9]*\))?")


@contextmanager
def open_readonly(db_path=DEFAULT_DB):
    """Открыть существующий локальный файл, не создавая БД и не выбирая hosted-контур."""
    path = Path(db_path).resolve(strict=True)
    con = store.connect_sqlite_readonly(path)
    try:
        con.row_factory = sqlite3.Row
        con.execute("pragma query_only = on")
        con.execute("begin")
        yield con
    finally:
        con.close()


def safe_source_url(value):
    """Пропустить только сохранённый абсолютный HTTP(S)-адрес без учётных данных."""
    if (not isinstance(value, str) or not value
            or any(ch.isspace() or ord(ch) < 32 or 127 <= ord(ch) < 160 for ch in value)):
        return None
    if "\\" in value:
        return None
    try:
        parsed = urlsplit(value)
        if (parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname
                or parsed.username is not None or parsed.password is not None):
            return None
        _ = parsed.port  # Свойство проверяет формат и диапазон номера порта.
    except ValueError:
        return None
    return value


def _year_period(value):
    """Прочитать целый год/диапазон из специального поля, не искать годы в прозе."""
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return None
    match = YEAR_PATTERN.fullmatch(str(value).strip())
    if not match:
        return None
    first, last = match.group(1), match.group(2) or match.group(1)
    return (first, last) if 0 < int(first) <= int(last) else None


def _exact_day(row):
    """Отметки иной точности и некорректные ISO-дни не повышаются до точных дат."""
    value = row.get("played_on")
    if row.get("date_precision") != "exact" or not isinstance(value, str):
        return None
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        return None
    return value if parsed.isoformat() == value else None


def _document(row):
    item = dict(row)
    try:
        payload = json.loads(item.pop("payload"))
        if not isinstance(payload, dict):
            raise TypeError("Ожидался объект документа")
        item["invalid_payload"] = False
    except (TypeError, ValueError):
        payload = {}
        item["invalid_payload"] = True
    item["metadata"] = {key: payload.get(key) for key in ("season_year", "year", "archive_note")}
    return item


def _period(tournament, documents):
    evidence = []
    if tournament and tournament["year"] is not None:
        evidence.append({"record": f"tournaments#{tournament['id']}", "field": "year",
                         "value": tournament["year"]})
    for document in documents:
        for field in ("season_year", "year"):
            value = document["metadata"].get(field)
            if value is not None and value != "":
                evidence.append({"record": f"tournament_docs#{document['id']}",
                                 "field": f"payload.{field}", "value": value})
    periods = {_year_period(item["value"]) for item in evidence}
    periods.discard(None)
    conflict = len(periods) > 1
    if len(periods) == 1:
        first, last = next(iter(periods))
        return {"precision": "year" if first == last else "year_range", "start": first,
                "end": last, "evidence": evidence, "conflict": False}
    return {"precision": "unknown", "start": None, "end": None,
            "evidence": evidence, "conflict": conflict}


def _row_evidence(row, links):
    fields = ("id", "source", "source_ref", "source_locator", "source_page",
              "source_date_raw", "played_on", "date_precision")
    return {**{key: row[key] for key in fields}, "links": links.get(row["id"], [])}


def _coverage(rows, links):
    dated = sum(_exact_day(row) is not None for row in rows)
    return {"rows": len(rows), "dated_rows": dated, "undated_rows": len(rows) - dated,
            "linked_rows": sum(bool(links.get(row["id"])) for row in rows),
            "duplicate_marked_rows": sum(row["duplicate_of"] is not None for row in rows),
            "invalid_date_rows": sum(
                (row["date_precision"] == "exact" and _exact_day(row) is None)
                or (row["played_on"] is not None and row["date_precision"] != "exact") for row in rows),
            "precisions": dict(sorted(Counter(row["date_precision"] for row in rows).items()))}


def _sources(rows, standings, links):
    grouped = defaultdict(list)
    for row in rows:
        grouped[row["source"]].append(row)
    sources = [{"source": name, "rows": len(items), "example": _row_evidence(items[0], links)}
               for name, items in sorted(grouped.items())]
    urls = {url for row in rows for url in links.get(row["id"], [])}
    for standing in standings:
        url = safe_source_url(standing["source_url"])
        if url:
            urls.add(url)
    return sources, sorted(urls)


def _event(event_id, event_type, tournament, documents, rows, standings, links, reviews):
    first_doc = documents[0] if documents else None
    period = _period(tournament, documents)
    sources, urls = _sources(rows, standings, links)
    coverage = _coverage(rows, links)
    flags = ["Полнота архива не установлена."]
    if period["conflict"]:
        flags.append("Явные поля периода расходятся; единая датировка не выбрана.")
    if period["precision"] == "unknown":
        flags.append("Год турнира неизвестен. Название и номер сезона не заменяют датировку.")
    if any(item["invalid_payload"] for item in documents):
        flags.append("JSON документа повреждён; его период не прочитан.")
    if any(_year_period(item["value"]) is None for item in period["evidence"]):
        flags.append("Часть полей периода не распознана; исходные значения сохранены ниже.")
    if coverage["invalid_date_rows"]:
        flags.append("Некорректные или противоречивые календарные поля не использованы для датировки.")
    if coverage["undated_rows"]:
        flags.append(f"Без подтверждённого календарного дня: {coverage['undated_rows']} архивных строк.")
    if not rows:
        flags.append("В этой выборке нет архивных строк матчей; их отсутствие не доказывает отсутствие игр.")
    if not urls:
        flags.append("Допустимая внешняя ссылка в БД не сохранена.")
    if reviews:
        flags.append(f"Связанных неразобранных записей импорта: {reviews}.")
    dated_years = sorted({_exact_day(row)[:4] for row in rows if _exact_day(row)})
    if period["start"] and any(year < period["start"] or year > period["end"] for year in dated_years):
        flags.append("Есть календарные отметки вне периода документа. Они показаны отдельно, без исправления года.")
    return {
        "id": event_id, "type": event_type,
        "title": tournament["name"] if tournament else first_doc["title"],
        "season": tournament["season"] if tournament else first_doc["metadata"].get("season_year") or "Не указан",
        "discipline": tournament["discipline_name"] if tournament else "Не указана в связях БД",
        "kind": tournament["kind"] if tournament else first_doc["kind"],
        "date": period, "coverage": coverage, "documents": documents, "sources": sources,
        "links": urls, "standings": standings, "flags": flags,
        "dated_record_years": dated_years, "parent_id": None,
        "record": f"tournaments#{tournament['id']}" if tournament else f"tournament_docs#{first_doc['id']}",
    }


def _record_events(parent, rows, links):
    """Отдельные наблюдения календаря, а не предполагаемые сроки проведения турниров."""
    groups = defaultdict(list)
    for row in rows:
        day = _exact_day(row)
        if day:
            groups[day[:4]].append(row)
    events = []
    for year, items in sorted(groups.items()):
        ordered = sorted(items, key=lambda row: (row["played_on"], row["id"]))
        boundary_rows = [ordered[0]] if len(ordered) == 1 else [ordered[0], ordered[-1]]
        sources, urls = _sources(ordered, [], links)
        events.append({
            **parent, "id": f"{parent['id']}-records-{year}", "type": "archive_records",
            "date": {"precision": "exact", "start": ordered[0]["played_on"],
                     "end": ordered[-1]["played_on"], "conflict": False,
                     "evidence": [_row_evidence(row, links) for row in boundary_rows]},
            "coverage": _coverage(ordered, links), "sources": sources, "links": urls,
            "documents": [], "standings": [], "parent_id": parent["id"],
            "flags": ["Это даты архивных записей, не даты начала или окончания турнира."],
        })
    return events


def build_timeline(db_path=DEFAULT_DB):
    """Вернуть детерминированный набор фактов, наблюдений и ограничений одного read-only среза."""
    with open_readonly(db_path) as con:
        leagues = football_leagues(con)
        tournaments = {row["id"]: dict(row) for row in con.execute(
            "select t.*, d.slug as discipline_slug, d.name as discipline_name "
            "from tournaments t join disciplines d on d.id=t.discipline_id order by t.id")}
        documents = {row["id"]: _document(row) for row in con.execute(
            "select id, doc_key, title, kind, payload from tournament_docs order by id")}
        all_rows = [dict(row) for row in con.execute(
            "select id, tournament_id, doc_id, played_on, date_precision, source, source_ref, "
            "source_locator, source_page, source_date_raw, status, hidden_by, duplicate_of "
            "from matches order by id")]
        links = defaultdict(list)
        rejected_links = 0
        for row in con.execute("select match_id, url from match_links order by match_id, id"):
            url = safe_source_url(row["url"])
            if url:
                if url not in links[row["match_id"]]:
                    links[row["match_id"]].append(url)
            else:
                rejected_links += 1
        tables = {row[0] for row in con.execute("select name from sqlite_master where type='table'")}
        standings = [dict(row) for row in con.execute(
            "select id, tournament_id, source, source_ref, source_url, source_locator "
            "from standings order by id")] if "standings" in tables else []
        pending = [row[0] for row in con.execute(
            "select matched_match_id from incoming where verdict in ('unreviewed', 'conflict') order by id"
        )] if "incoming" in tables else []

    grouped, raw_grouped, doc_tournaments = defaultdict(list), defaultdict(list), defaultdict(set)
    excluded = Counter()
    for row in all_rows:
        tournament = tournaments[row["tournament_id"]]
        raw_grouped[row["tournament_id"]].append(row)
        if row["doc_id"] in documents:
            doc_tournaments[row["doc_id"]].add(row["tournament_id"])
        if tournament["discipline_slug"] in IGNORED_DISCIPLINES:
            excluded["ignored_discipline"] += 1
            continue
        if row["source"] == "demo":
            excluded["demo"] += 1
            continue
        if row["hidden_by"] is not None:
            excluded["hidden"] += 1
        elif row["status"] not in {"played", "technical"}:
            excluded[row["status"]] += 1
        else:
            grouped[row["tournament_id"]].append(row)

    standing_groups = defaultdict(list)
    for standing in standings:
        standing_groups[standing["tournament_id"]].append(standing)
    match_tournaments = {row["id"]: row["tournament_id"] for row in all_rows}
    review_counts = Counter(match_tournaments.get(match_id) for match_id in pending if match_id is not None)
    events, used_documents = [], set()
    tournament_count = 0
    for tournament_id, tournament in tournaments.items():
        raw = raw_grouped[tournament_id]
        if tournament["discipline_slug"] in IGNORED_DISCIPLINES:
            continue
        if raw and all(row["source"] == "demo" for row in raw) and not standing_groups[tournament_id]:
            continue
        docs = [document for doc_id, document in documents.items() if tournament_id in doc_tournaments[doc_id]]
        used_documents.update(item["id"] for item in docs)
        parent = _event(f"tournament-{tournament_id}", "tournament", tournament, docs, grouped[tournament_id],
                        standing_groups[tournament_id], links, review_counts[tournament_id])
        if tournament_id in leagues:
            parent["football_league"] = leagues[tournament_id]
        events.append(parent)
        events.extend(_record_events(parent, grouped[tournament_id], links))
        tournament_count += 1
    for doc_id, document in documents.items():
        if doc_id not in used_documents and not doc_tournaments[doc_id]:
            events.append(_event(f"document-{doc_id}", "document", None, [document], [], [], links, 0))

    events.sort(key=lambda event: (event["date"]["start"] is None, event["date"]["start"] or "",
                                   event["type"], str(event["title"]).casefold(), event["id"]))
    included_rows = [row for rows in grouped.values() for row in rows]
    return {
        "events": events,
        "stats": {"events": len(events), "tournaments": tournament_count,
                  "types": dict(sorted(Counter(event["type"] for event in events).items())),
                  "precisions": dict(sorted(Counter(event["date"]["precision"] for event in events).items())),
                  "undated_events": sum(event["date"]["precision"] == "unknown" for event in events),
                  "rows": len(included_rows), "source_rows": len(all_rows),
                  "dated_rows": sum(_exact_day(row) is not None for row in included_rows),
                  "excluded_rows": dict(sorted(excluded.items())), "rejected_links": rejected_links,
                  "pending_imports": len(pending), "unassigned_imports": pending.count(None)},
    }

"""Лёгкий публичный указатель: SQLite только для чтения и замороженный цитатник.

Полнотекст статей, протоколы, исходные страницы и служебные поля в индекс не входят.
Модуль не импортирует редактор, пересчёт рейтинга или загрузчик окружения.
"""

import json
import re
import sqlite3
from collections import Counter, defaultdict
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import quote

from db import store
from portal.acme_archive import tournament_id
from portal.player_pages import player_page_href
from portal.season_links import football_leagues, season_url

KINDS = ("player", "tournament", "article", "quote")
WIKI_SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
KIND_LABELS = {
    "league": "Чемпионат", "cup": "Кубок", "minor": "Малый турнир",
    "special": "Спецтурнир", "team": "Командный турнир",
}


@contextmanager
def read_only_database(path):
    """Открывает существующую локальную SQLite без создания, миграций и записи."""
    path = Path(path).resolve(strict=True)
    if not path.is_file():
        raise ValueError("Источник поиска должен быть файлом SQLite")
    con = store.connect_sqlite_readonly(path)
    try:
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA query_only = ON")
        con.execute("BEGIN")
        yield con
    finally:
        con.close()


def _text(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Поле «{field}» должно быть непустым текстом")
    return value


def _item(kind, identity, title, url, meta, *, aliases=(), text=""):
    item = {"id": identity, "kind": kind, "title": _text(title, "название"),
            "url": url, "meta": meta}
    if aliases:
        item["aliases"] = sorted(set(aliases), key=lambda value: (value.casefold(), value))
    if text:
        item["text"] = text
    return item


def _players(con):
    aliases = defaultdict(list)
    for row in con.execute("SELECT player_id, alias FROM player_aliases ORDER BY id"):
        aliases[row["player_id"]].append(_text(row["alias"], "алиас"))
    # Генератор досье запрещает коллизии имён файлов даже с участником, скрытым в поиске.
    profile_rows = list(con.execute("SELECT id, slug FROM players WHERE kind = 'player'"))
    filename_counts = Counter(row["slug"].casefold() for row in profile_rows if player_page_href(row["slug"]))
    profile_urls = {row["id"]: player_page_href(row["slug"]) for row in profile_rows
                    if row["slug"] and filename_counts[row["slug"].casefold()] == 1}
    # Только ники, реально попадающие в форму H2H как участники опубликованных сезонов.
    soccer_players = {row[0] for row in con.execute("""
        SELECT DISTINCT sp.player_id FROM matches m
        JOIN tournaments t ON t.id=m.tournament_id JOIN disciplines d ON d.id=t.discipline_id
        JOIN match_sides s ON s.match_id=m.id JOIN side_players sp ON sp.side_id=s.id
        WHERE d.slug='soccer' AND t.season GLOB 'Season [1-9]' AND m.row_set='catalog'
          AND m.source NOT IN ('demo','cup_tables') AND m.hidden_by IS NULL
          AND m.status IN ('played','technical') AND s.side_index IN (0,1)
          AND EXISTS (SELECT 1 FROM match_sides other JOIN side_players rival ON rival.side_id=other.id
                      WHERE other.match_id=m.id AND other.side_index=1-s.side_index)
    """)}
    # Игрок без матчей остаётся в справочнике; исключительно демо-участник — нет.
    rows = con.execute("""
        SELECT p.id, p.nick FROM players p WHERE p.kind = 'player' AND (
            NOT EXISTS (SELECT 1 FROM side_players sp JOIN match_sides s ON s.id = sp.side_id
                        JOIN matches m ON m.id = s.match_id WHERE sp.player_id = p.id)
            OR EXISTS (SELECT 1 FROM side_players sp JOIN match_sides s ON s.id = sp.side_id
                       JOIN matches m ON m.id = s.match_id
                       WHERE sp.player_id = p.id AND m.source <> 'demo'))
        ORDER BY p.id
    """)
    items = []
    for row in rows:
        nick = row["nick"]
        permalink = profile_urls.get(row["id"])
        item = _item("player", f"player:{row['id']}", nick,
                     permalink or "players.html?q=" + quote(nick, safe="") + "&disc=all",
                     "Игрок · постоянный профиль" if permalink else "Игрок · открыть в каталоге",
                     aliases=aliases[row["id"]])
        if row["id"] in soccer_players:
            item["h2h"] = True
        items.append(item)
    return items


def _document_url(doc):
    public_id = _text(doc["public_id"], "публичный ID документа турнира")
    return f"soccer.html#/{doc['kind']}/{quote(public_id, safe='')}?view=about"


def _tournament_url(row, league=None):
    if row["discipline"] == "soccer":
        if row["kind"] in {"league", "cup"} and (url := season_url(row["season"], league)):
            return url
        tab = {"special": "special", "team": "teams"}.get(row["kind"], "seasons")
        return f"soccer.html#/{tab}"
    if row["has_acme"] and row["discipline"] == "basketball":
        key = tournament_id({"tournament": row["name"], "season": row["season"], "kind": row["kind"]})
        return "acme-basketball.html#/tournament/" + quote(key, safe="")
    # Отсутствие публичной страницы не маскируется выдуманным маршрутом.
    return ""


def _tournaments(con):
    leagues = football_leagues(con)
    docs = {row["id"]: dict(row) for row in con.execute("""
        SELECT id, kind, title, json_extract(payload, '$.id') AS public_id
        FROM tournament_docs ORDER BY id
    """)}
    links = defaultdict(set)
    for row in con.execute("""
        SELECT DISTINCT tournament_id, doc_id FROM matches
        WHERE doc_id IS NOT NULL AND source <> 'demo'
    """):
        links[row["tournament_id"]].add(row["doc_id"])
    rows = con.execute("""
        SELECT t.id, t.name, t.season, t.kind, t.year, d.slug AS discipline,
               d.name AS discipline_name,
               EXISTS (SELECT 1 FROM matches m WHERE m.tournament_id = t.id
                       AND m.source IN ('acme_basketball', 'acme_pixel_fighters_xlsx')
                       AND m.hidden_by IS NULL AND m.status IN ('played', 'technical')) AS has_acme
        FROM tournaments t JOIN disciplines d ON d.id = t.discipline_id
        WHERE NOT EXISTS (SELECT 1 FROM matches m WHERE m.tournament_id = t.id)
           OR EXISTS (SELECT 1 FROM matches m WHERE m.tournament_id = t.id AND m.source <> 'demo')
           OR EXISTS (SELECT 1 FROM standings s WHERE s.tournament_id = t.id AND s.source <> 'demo')
        ORDER BY t.id
    """)
    result, used_docs = [], set()
    for row in rows:
        attached = links[row["id"]]
        doc = docs.get(next(iter(attached))) if len(attached) == 1 else None
        url = _document_url(doc) if doc else _tournament_url(row, leagues.get(row["id"]))
        if doc:
            used_docs.add(doc["id"])
        meta = [row["discipline_name"], KIND_LABELS.get(row["kind"], row["kind"]), row["season"]]
        if row["year"] is not None:
            meta.append(str(row["year"]))
        if not url:
            meta.append("Отдельной страницы пока нет")
        result.append(_item(
            "tournament", f"tournament:{row['id']}", row["name"], url, " · ".join(meta),
            aliases=[doc["title"]] if doc and doc["title"] != row["name"] else (),
        ))
    # В том числе документы без протоколов (например, сохранённый итоговый ladder).
    for identity, doc in docs.items():
        if identity not in used_docs:
            result.append(_item(
                "tournament", f"document:{identity}", doc["title"], _document_url(doc),
                KIND_LABELS[doc["kind"]] + " · документ турнира",
            ))
    return result


def _articles(con):
    rows = con.execute("""
        SELECT a.id, a.slug, r.title FROM wiki_articles a
        JOIN wiki_revisions r ON r.article_id = a.id AND r.revision = (
            SELECT MAX(latest.revision) FROM wiki_revisions latest
            WHERE latest.article_id = a.id AND latest.published_at IS NOT NULL)
        WHERE a.deleted_at IS NULL AND r.published_at IS NOT NULL ORDER BY a.id
    """)
    result = []
    for row in rows:
        slug = row["slug"]
        if not isinstance(slug, str) or not WIKI_SLUG.fullmatch(slug) or slug == "index":
            raise ValueError("Небезопасный или зарезервированный slug опубликованной статьи")
        result.append(_item(
            "article", f"article:{row['id']}", row["title"], f"wiki/{slug}.html",
            "Вики · опубликованная статья",
        ))
    return result


def _quotes(path):
    quotes = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(quotes, list):
        raise TypeError("Цитатник должен быть JSON-массивом")
    result, seen = [], set()
    for row in quotes:
        if not isinstance(row, dict):
            raise TypeError("Цитата должна быть JSON-объектом")
        identity = row.get("id")
        if type(identity) is not int or identity <= 0 or identity in seen:
            raise ValueError("Номер цитаты должен быть уникальным положительным целым числом")
        seen.add(identity)
        author = _text(row.get("author"), "автор цитаты")
        text = _text(row.get("text"), "текст цитаты")
        result.append(_item(
            "quote", f"quote:{identity}", f"Цитата #{identity} · {author}", "quotes.html",
            f"{author} · открыть цитатник", aliases=[author, f"#{identity}"], text=text,
        ))
    return result


def build_index(db_path, quotes_path):
    """Возвращает детерминированный индекс из одного read-only снимка базы."""
    with read_only_database(db_path) as con:
        items = _players(con) + _tournaments(con) + _articles(con)
    items.extend(_quotes(quotes_path))
    order = {kind: index for index, kind in enumerate(KINDS)}
    items.sort(key=lambda item: (order[item["kind"]], item["title"].casefold(), item["id"]))
    counts = Counter(item["kind"] for item in items)
    return {"version": 1, "counts": {kind: counts[kind] for kind in KINDS}, "items": items}


def index_bytes(index):
    """Компактный UTF-8 без времени сборки и дублирующего нормализованного текста."""
    return (json.dumps(index, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")

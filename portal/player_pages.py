"""Аддитивные страницы игроков: архивные записи, а не новая модель рейтинга.

Читаем только БД через store; не импортируем футбольную сборку и её сетевые зависимости.
Одна запись matches учитывается один раз для игрока, включая командные встречи.
Итоговые таблицы показываем отдельно, без восстановления матчей и присвоения титулов.
"""

import re
import sqlite3
from collections import Counter, defaultdict
from html import escape
from pathlib import Path
from urllib.parse import quote, urlsplit

from db import store
from portal.templates import group_thousands, json_for_script, render

SOURCE_LINK_LIMIT = 3
LINK_LABELS = {"vk_post": "Пост / обсуждение", "wiki": "Страница источника",
               "video": "Видео", "api": "API источника"}
EXCLUSION_LABELS = {"demo": "Демонстрационные", "void": "Снятые с зачёта",
                    "scheduled": "Запланированные", "hidden": "Скрытые повторы",
                    "duplicate": "Помеченные дубли"}
WINDOWS_RESERVED = {"con", "prn", "aux", "nul", "clock$"} | {
    f"{prefix}{number}" for prefix in ("com", "lpt") for number in "123456789¹²³"
}


def player_filename(slug):
    """Имя из канонического slug, без транслитерации и обхода каталога."""
    if (not isinstance(slug, str) or not re.fullmatch(r"[\w-]+", slug)
            or len(slug.encode("utf-8")) > 250
            or slug.casefold() in WINDOWS_RESERVED):
        raise ValueError("Небезопасный slug игрока: требуется отдельное исправление БД")
    return f"{slug}.html"


def player_page_href(slug):
    """URL отдельного slug либо None, без переименования; коллизии учитывает индекс.

    Каталогу нужен player_page_index(), а не копия regex в JavaScript: только полный
    индекс знает регистровые коллизии. Unicode, подчёркивание и регистр сохраняются.
    """
    try:
        filename = player_filename(slug)
    except ValueError:
        return None
    return f"player/{quote(filename, safe='')}"


def source_url(value):
    """Только сохранённый абсолютный HTTP(S)-адрес, без активных схем и credentials."""
    if not isinstance(value, str) or not value or any(
            char.isspace() or ord(char) < 32 or ord(char) == 127 for char in value):
        return None
    if "\\" in value:
        return None
    try:
        parsed = urlsplit(value)
        if (parsed.scheme.lower() not in ("http", "https") or not parsed.hostname
                or parsed.username is not None or parsed.password is not None):
            return None
        _ = parsed.port  # urlsplit проверяет диапазон/формат порта при обращении к свойству.
    except ValueError:
        return None
    return value


def _connect_read_only(db_path):
    """Запрещаем запись до первого чтения; отсутствующую SQLite не создаём."""
    postgres = store.is_pg(db_path)
    if not postgres and not Path(db_path).is_file():
        raise FileNotFoundError("Нет SQLite-базы для сборки страниц игроков")
    con = store.connect(db_path)
    try:
        con.row_factory = sqlite3.Row
        if postgres:
            con.execute("BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        else:
            con.execute("PRAGMA query_only=ON")
            con.execute("BEGIN")
    except Exception:
        con.close()
        raise
    return con


def _published_wiki(con):
    """Только та legacy-статья, которую действительно соберёт build_wiki из этого среза."""
    return {str(row[0]): (row[1], row[2]) for row in con.execute("""
        SELECT a.legacy_id,a.slug,r.title FROM wiki_articles a JOIN wiki_revisions r ON r.article_id=a.id
        WHERE a.legacy_id IS NOT NULL AND a.deleted_at IS NULL AND r.revision=(
            SELECT max(v.revision) FROM wiki_revisions v WHERE v.article_id=a.id AND v.published_at IS NOT NULL
        )
    """) if row[1] != "index" and re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", row[1])}


def _local_wiki(kind, url, published):
    """Номер чужой группы, обычный пост и похожий ник не доказывают связь."""
    match = re.fullmatch(r"https?://(?:m\.)?vk\.(?:com|ru)/page-66162180_p?(\d+)", url)
    return published.get(match[1]) if kind == "wiki" and match else None


def _read_matches(con):
    """Метаданные и участие независимо от полноты состава противоположной стороны."""
    matches = {row["id"]: dict(row) for row in con.execute("""
        select m.id, m.tournament_id, m.row_set, m.status, m.duplicate_of, m.hidden_by,
               m.source, m.source_ref, m.source_locator, m.played_on, m.date_precision, m.note,
               t.name as tournament, t.season, t.year,
               d.slug as discipline_slug, d.name as discipline_name
        from matches m join tournaments t on t.id=m.tournament_id
        join disciplines d on d.id=t.discipline_id order by m.id
    """)}
    participation = defaultdict(dict)
    source_names = defaultdict(dict)
    for row in con.execute("""
        select sp.player_id, s.match_id, s.outcome, s.label, s.roster, p.nick
        from side_players sp join match_sides s on s.id=sp.side_id
        join players p on p.id=sp.player_id
        order by sp.player_id, s.match_id, s.id
    """):
        player_matches = participation[row["player_id"]]
        mid = row["match_id"]
        # Повторная привязка к обеим сторонам не должна удваивать матч или угадывать исход.
        player_matches[mid] = row["outcome"] if mid not in player_matches else "none"
        # ACME-маршрут различает регистр исходных ников. Как и db.acme, берём roster,
        # иначе label, и лишь при пустой подписи — нормализованные FK-имена.
        label = row["roster"] if row["roster"] is not None else row["label"]
        names = [name.strip() for name in label.split("&") if name.strip()] if label else [row["nick"]]
        source_names[row["player_id"]].setdefault(mid, []).extend(names)
    for match in matches.values():
        match["links"] = []
        match["rejected_links"] = 0
    published = _published_wiki(con)
    for row in con.execute("select match_id,kind,url from match_links order by id"):
        match = matches.get(row["match_id"])
        if match is None:
            continue
        url = source_url(row["url"])
        if url:
            link = {"kind": row["kind"], "url": url}
            article = _local_wiki(row["kind"], url, published)
            if article:
                link["article"] = article
            if link not in match["links"]:
                match["links"].append(link)
        else:
            match["rejected_links"] += 1
    return matches, participation, source_names


def _read_standings(con):
    """Места составов из сохранённых таблиц не превращаем в личные достижения."""
    result = defaultdict(list)
    for row in con.execute("""
        select rp.player_id, r.id, r.rank, r.participant_label, r.note,
               s.stage, s.league, s.source, s.source_ref, s.source_locator, s.source_url,
               t.id as tournament_id, t.name as tournament, t.season, t.year,
               d.slug as discipline_slug, d.name as discipline_name
        from standing_row_players rp join standing_rows r on r.id=rp.standing_row_id
        join standings s on s.id=r.standings_id
        join tournaments t on t.id=s.tournament_id
        join disciplines d on d.id=t.discipline_id order by r.id,rp.player_id
    """):
        item = dict(row)
        if item["source"] == "demo":
            continue
        item["source_url"] = source_url(item["source_url"])
        result[row["player_id"]].append(item)
    return result


def _exclusions(match):
    """Только явные метки БД; причины могут пересекаться, по счёту ничего не склеиваем."""
    return [name for name, applies in (
        ("demo", match["source"] == "demo"), ("void", match["status"] == "void"),
        ("scheduled", match["status"] == "scheduled"),
        ("hidden", match["hidden_by"] is not None),
        ("duplicate", match["duplicate_of"] is not None),
    ) if applies]


def _stats(records):
    outcomes = Counter(outcome for _, outcome in records)
    return {
        "matches": len(records), "wins": outcomes["win"], "draws": outcomes["draw"],
        "losses": outcomes["loss"],
        "unknown_outcome": sum(outcomes.values()) - sum(outcomes[key] for key in ("win", "draw", "loss")),
        "technical": sum(match["status"] == "technical" for match, _ in records),
        "with_source_links": sum(bool(match["links"]) for match, _ in records),
        "exact_dates": sum(match["date_precision"] == "exact" and bool(match["played_on"])
                           for match, _ in records),
    }


def _tournament_info(row):
    return {key: row[key] for key in ("tournament_id", "tournament", "season", "year",
                                     "discipline_slug", "discipline_name")}


def _tournaments(records, standings):
    grouped = {}
    for match, outcome in records:
        entry = grouped.setdefault(match["tournament_id"], {
            **_tournament_info(match), "records": [], "standings": [],
        })
        entry["records"].append((match, outcome))
    for row in standings:
        entry = grouped.setdefault(row["tournament_id"], {
            **_tournament_info(row), "records": [], "standings": [],
        })
        entry["standings"].append(row)
    result = []
    for entry in grouped.values():
        tournament_records = entry.pop("records")
        entry["stats"] = _stats(tournament_records)
        sources = {}
        links = {}
        for match, _ in tournament_records:
            source = sources.setdefault(match["source"], {
                "source": match["source"], "matches": 0, "reference": None,
            })
            source["matches"] += 1
            source["reference"] = source["reference"] or match["source_ref"] or match["source_locator"]
            for link in match["links"]:
                links.setdefault(link["url"], {**link, "match_id": match["id"],
                                               "reference": match["source_ref"]})
        entry["sources"] = sorted(sources.values(), key=lambda row: row["source"])
        ordered_links = sorted(links.values(), key=lambda row: (row["kind"], row["url"]))
        entry["source_links_total"] = len(ordered_links)
        entry["source_links"] = ordered_links[:SOURCE_LINK_LIMIT]
        entry["wiki_articles"] = sorted({link["article"] for link in ordered_links if link.get("article")})
        result.append(entry)
    return sorted(result, key=lambda row: (row["year"] is None, row["year"] or 0,
                                           row["season"], row["tournament"], row["tournament_id"]))


def _profile_links(nick, aliases, records, standings, source_names):
    """Сохраняем старые маршруты; без подходящей записи честно ведём в архив.

    Футбольный профиль не создаётся из словесного результата спец-/командной встречи.
    ACME создаёт досье по исходному имени стороны, не по автоматически изменённому нику.
    Итоговая таблица сама по себе профиль ACME не создаёт.
    """
    rows = [match for match, _ in records]
    links = []
    if any(row["discipline_slug"] == "soccer" for row in rows):
        scored = any(row["discipline_slug"] == "soccer" and (
            row["row_set"] in ("pool", "catalog")
            or re.match(r"^\d+\s*[:\-]\s*\d+", str(row["note"] or "").strip())
        ) for row in rows)
        if scored and not any(char in nick for char in "&/"):
            links.append({"label": "Футбольный профиль", "url": f"../soccer.html#/player/{quote(nick, safe='')}"})
        else:
            links.append({"label": "Футбольный архив · профиль не подтверждён", "url": "../soccer.html"})
    acme_rows = [row for row in rows if row["discipline_slug"] == "basketball"
                 and row["source"] == "acme_basketball"]
    known_names = {store.fold(value) for value in [nick, *aliases]}
    names = sorted({name for row in acme_rows for name in source_names.get(row["id"], [])
                    if store.fold(name) in known_names})
    if names:
        target = nick if nick in names else names[0]
        links.append({"label": "Профиль ACME", "url": f"../acme-basketball.html#/player/{quote(target, safe='')}"})
    elif acme_rows or any(row["source"] == "acme_basketball" for row in standings):
        links.append({"label": "Каталог ACME · профиль не подтверждён", "url": "../acme-basketball.html#/players"})
    return links


def _player_directory(con):
    """Имена статических страниц и алиасы из одного среза, с общей проверкой коллизий."""
    players = [dict(row) for row in con.execute(
        "select id,slug,nick from players where kind='player' order by slug")]
    filenames = Counter()
    for player in players:
        try:
            player["filename"] = player_filename(player["slug"])
            player["unavailable_reason"] = None
            filenames[player["filename"].casefold()] += 1
        except ValueError:
            player["filename"] = None
            player["unavailable_reason"] = "Пустой или небезопасный slug: требуется исправление БД"
    for player in players:
        filename = player["filename"]
        if filename and filenames[filename.casefold()] > 1:
            player["filename"] = None
            player["unavailable_reason"] = "Коллизия slug без учёта регистра: требуется исправление БД"
    aliases = defaultdict(list)
    for row in con.execute("select player_id,alias from player_aliases order by alias"):
        aliases[row["player_id"]].append(row["alias"])
    return players, aliases


def player_alias_urls(db_path=store.DB_PATH):
    """Переход из ACME: только по однозначной связи с реальной постоянной страницей."""
    con = _connect_read_only(db_path)
    try:
        players, aliases = _player_directory(con)
    finally:
        con.close()
    targets = defaultdict(set)
    for player in players:
        url = player_page_href(player["slug"]) if player["filename"] else None
        for name in (player["nick"], *aliases[player["id"]]):
            targets[name.strip().casefold()].add(url)
    return {name: next(iter(urls)) if len(urls) == 1 else None for name, urls in targets.items()}


def load_player_pages(db_path=store.DB_PATH):
    """Детерминированные досье всех kind=player, включая игроков без учтённых матчей.

    Охват — архивные строки БД, не число встреч существующей витрины/Elo: серии здесь
    не переинтерпретируются. Участие связывается только через нормализованные FK.
    """
    con = _connect_read_only(db_path)
    try:
        players, aliases = _player_directory(con)
        matches, participation, source_names = _read_matches(con)
        standings = _read_standings(con)
    finally:
        con.close()

    pages = []
    for player in players:
        records = []
        excluded = Counter()
        appearances = participation[player["id"]]
        for mid, outcome in appearances.items():
            match = matches[mid]
            reasons = _exclusions(match)
            if reasons:
                excluded.update(reasons)
            else:
                records.append((match, outcome))
        table_rows = standings[player["id"]]
        tournaments = _tournaments(records, table_rows)
        dates = sorted(match["played_on"] for match, _ in records
                       if match["date_precision"] == "exact" and match["played_on"])
        pages.append({
            **player, "aliases": aliases[player["id"]],
            "page_url": player_page_href(player["slug"]) if player["filename"] else None,
            "fallback_url": f'players.html?q={quote(player["nick"], safe="")}',
            "career": _stats(records), "tournaments": tournaments,
            "disciplines": sorted({row["discipline_name"] for row in tournaments}),
            "profile_links": _profile_links(player["nick"], aliases[player["id"]], records,
                                             table_rows, source_names[player["id"]]),
            "coverage": {
                "candidate_matches": len(appearances), "excluded_matches": len(appearances) - len(records),
                "excluded_by_reason": {key: excluded[key] for key in EXCLUSION_LABELS},
                "rejected_source_links": sum(match["rejected_links"] for match, _ in records),
                "standing_rows": len(table_rows),
                "standing_rows_with_links": sum(bool(row["source_url"]) for row in table_rows),
                "first_exact_date": dates[0] if dates else None,
                "last_exact_date": dates[-1] if dates else None,
            },
        })
    return pages


def player_page_index(db_path=store.DB_PATH):
    """Публичный контракт для dataset: {slug: page_url либо None} с учётом всех коллизий.

    Каталог передаёт значение как p.page_url, не конструирует адрес из p.nick/regex.
    None означает «Постоянная страница пока недоступна»; старые hash-ссылки остаются.
    """
    return {page["slug"]: page["page_url"] for page in load_player_pages(db_path)}


def _text(value):
    return escape(str(value if value is not None else "—"), quote=True)


def _external_link(url, label):
    checked = source_url(url)
    if not checked:
        return "Нет публичной ссылки"
    return f'<a href="{_text(checked)}" target="_blank" rel="noopener noreferrer">{_text(label)}</a>'


def _record_html(stats):
    return (f'<span class="record"><span>В <b>{stats["wins"]}</b></span>'
            f'<span>Н <b>{stats["draws"]}</b></span><span>П <b>{stats["losses"]}</b></span></span>'
            f' · без исхода: {stats["unknown_outcome"]}')


def _standings_html(rows):
    result = []
    for row in rows:
        label = " · ".join(value for value in (row["league"], row["stage"]) if value)
        result.append(
            '<li class="standing-row">'
            f'<strong>Строка таблицы: {_text(row["participant_label"])}</strong><br>'
            f'{_text(label)} · место в таблице: {_text(row["rank"])}<br>'
            f'{_external_link(row["source_url"], "Таблица источника")} '
            f'<span class="reference">{_text(row["source"])} · {_text(row["source_ref"])}</span>'
            + (f'<p>{_text(row["note"])}</p>' if row["note"] else "") + '</li>'
        )
    return '<ul class="standing-list">' + "".join(result) + '</ul>' if result else ""


def _tournament_html(tournament):
    stats = tournament["stats"]
    links = "".join(
        f'<li>{_external_link(link["url"], LINK_LABELS.get(link["kind"], "Источник"))}'
        f' <span class="reference">запись #{link["match_id"]} · {_text(link["reference"])}</span></li>'
        for link in tournament["source_links"]
    )
    sources = "".join(
        f'<li><code>{_text(source["source"])}</code>: {source["matches"]} записей'
        f' · пример идентификатора: <span class="reference">{_text(source["reference"])}</span></li>'
        for source in tournament["sources"]
    )
    articles = "".join(
        f'<a href="../wiki/{_text(slug)}.html">{_text(title)}</a>'
        for slug, title in tournament.get("wiki_articles", ())
    )
    local_archive = (f'<div class="nst-source-note"><span>Источник в архиве NST</span>{articles}</div>'
                     if articles else "")
    evidence = (f'<p>Переходы: {len(tournament["source_links"])} из {tournament["source_links_total"]} '
                f'разных сохранённых URL (выборка).</p><ul class="source-links">{links}</ul>') if links else (
                    '<p>У матчевых записей нет сохранённых публичных HTTP(S)-ссылок.</p>')
    return (
        '<li class="career-entry clean-card">'
        f'<div class="eyebrow">{_text(tournament["year"] if tournament["year"] is not None else "Год не указан")}'
        f' · {_text(tournament["discipline_name"])}</div>'
        f'<h3>{_text(tournament["tournament"])}</h3><p>{_text(tournament["season"])}</p>'
        f'<p><strong>{stats["matches"]} матчевых записей</strong> · {_record_html(stats)}</p>'
        f'<p>Технические: {stats["technical"]}. Со ссылкой: {stats["with_source_links"]} '
        f'из {stats["matches"]}. С точной датой: {stats["exact_dates"]}.</p>'
        + local_archive + _standings_html(tournament["standings"])
        + f'<details><summary>Источники и охват турнира</summary>{evidence}'
        + (f'<ul class="source-identifiers">{sources}</ul>' if sources else "")
        + '</details></li>'
    )


def build_html(page):
    """Полный доступный HTML без клиентского рендера; JSON — только безопасный summary."""
    if not page["filename"]:
        raise ValueError("Постоянная страница недоступна: исправьте slug, используйте старый профиль")
    career, coverage = page["career"], page["coverage"]
    profile_links = "".join(
        f'<a class="profile-link" href="{_text(link["url"])}">{_text(link["label"])}</a>'
        for link in page["profile_links"]
    )
    exclusions = "".join(
        f'<li>{_text(label)}: {coverage["excluded_by_reason"][key]}</li>'
        for key, label in EXCLUSION_LABELS.items()
    )
    dates = (f'{_text(coverage["first_exact_date"])} — {_text(coverage["last_exact_date"])}'
             if coverage["first_exact_date"] else "Точные даты не сохранены")
    return render("player_page.html", {
        "NICK": _text(page["nick"]), "PLAYER_MARK": _text(page["nick"][:2].upper()),
        "CANONICAL": _text(quote(page["filename"], safe="")),
        "CATALOG_URL": _text(f'../players.html?q={quote(page["nick"], safe="")}'),
        "ALIASES": _text(", ".join(page["aliases"])) if page["aliases"] else "Другие написания не сохранены",
        "DISCIPLINES": _text(" · ".join(page["disciplines"])) if page["disciplines"] else "Нет учтённых записей",
        "PROFILE_LINKS": profile_links or '<p>Отдельный профиль дисциплины не указан.</p>',
        "MATCHES": group_thousands(career["matches"]), "TOURNAMENTS": len(page["tournaments"]),
        "WITH_LINKS": group_thousands(career["with_source_links"]), "RECORD": _record_html(career),
        "TECHNICAL": career["technical"], "EXACT_DATES": career["exact_dates"],
        "DATE_RANGE": dates, "CANDIDATES": coverage["candidate_matches"],
        "EXCLUDED": coverage["excluded_matches"], "EXCLUSION_ITEMS": exclusions,
        "REJECTED_LINKS": coverage["rejected_source_links"],
        "STANDING_ROWS": coverage["standing_rows"],
        "STANDING_LINKS": coverage["standing_rows_with_links"],
        "CAREER": "".join(_tournament_html(row) for row in page["tournaments"]) or (
            '<li class="clean-card empty">Нет учтённых матчей или привязанных строк таблиц. '
            'Это пробел архива, а не доказательство отсутствия карьеры.</li>'),
        "PAGE_JSON": json_for_script({
            "version": 1, "player": {key: page[key] for key in ("id", "slug", "nick")},
            "career": career, "coverage": coverage,
        }),
    })

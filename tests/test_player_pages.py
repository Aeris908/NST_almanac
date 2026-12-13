"""Аддитивные досье: явный охват, безопасные пути/ссылки и неизменность источника.

Основные проверки создают маленькую БД по канонической схеме в tmp_path. Интеграционные
проверки используют общий воспроизводимый source_db, никогда рабочую data/nst.db.
"""

import hashlib
import json
import re
import shutil
import sqlite3
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

import pytest

import build_player_pages as builder
from db import store
from portal import player_pages as pages

ROOT = Path(__file__).resolve().parents[1]


class PageParser(HTMLParser):
    """Проверять реальные HTML-атрибуты, а не только текст регулярным выражением."""

    def __init__(self, html):
        super().__init__()
        self.tags = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))


@pytest.fixture
def player_db(tmp_path):
    """Противник без FK, команда, одинаковые счета, метки исключения и таблица без игр."""
    path = tmp_path / "source.db"
    con = sqlite3.connect(path)
    con.executescript((ROOT / "db" / "schema.sql").read_text(encoding="utf-8"))
    con.executemany("insert into disciplines(id,slug,name) values (?,?,?)", [
        (1, "soccer", "Футбол"), (2, "basketball", "Баскетбол"), (3, "hockey", "Хоккей"),
    ])
    con.executemany("insert into players(id,slug,nick,kind) values (?,?,?,?)", [
        (1, "альфа", "Alpha", "player"), (2, "beta", "Beta", "player"),
        (3, "Gamma_3", "Gamma", "player"), (4, "clan", "Клан", "clan"),
        (5, "empty", "Без матчей", "player"), (6, "table-only", "Только таблица", "player"),
        (7, "demo-only", "Демо", "player"),
    ])
    con.execute("insert into player_aliases(alias,player_id,source) values ('A',1,'Архив')")
    con.executemany("insert into tournaments(id,discipline_id,season,kind,name,year) values (?,?,?,?,?,?)", [
        (1, 1, "Сезон А", "league", "Футбольный турнир", 2019),
        (2, 2, "Сезон Б", "team", "ACME", 2021),
        (3, 3, "Сезон 1900 — год не подтверждён", "league", "Только итоговая таблица", None),
    ])
    con.executemany("insert into stages(id,tournament_id,name,order_index) values (?,?,'Этап',0)",
                    [(1, 1), (2, 2), (3, 3)])

    def match(mid, *, tid=1, status="played", source="archive", outcomes=("win", "loss"),
              scores=(2, 2), members=((1,), (2,)), duplicate=None, hidden=None,
              exact=None, row_set="catalog"):
        con.execute("""
            insert into matches(id,tournament_id,stage_id,row_set,status,source,source_ref,
                                source_locator,duplicate_of,hidden_by,played_on,date_precision,note)
            values (?,?,?,?,?,?,?,?,?,?,?,?,?)
        """, (mid, tid, tid, row_set, status, source, f"ref:{mid}", f"носитель:{mid}",
              duplicate, hidden, exact, "exact" if exact else "none", "2:2"))
        for index, (outcome, score, players) in enumerate(zip(outcomes, scores, members)):
            names = [con.execute("select nick from players where id=?", (pid,)).fetchone()[0]
                     for pid in players]
            side = con.execute("""
                insert into match_sides(match_id,side_index,outcome,score,label) values (?,?,?,?,?)
            """, (mid, index, outcome, score, " & ".join(names) or "Неизвестный состав")).lastrowid
            for seat, pid in enumerate(players):
                con.execute("insert into side_players(side_id,player_id,seat_index) values (?,?,?)",
                            (side, pid, seat))

    match(1, exact="2019-02-03")
    match(2, outcomes=("none", "none"), scores=(9, 0), members=((1, 3), ()), row_set="team")
    match(3, outcomes=("draw", "draw"))
    match(4, tid=2, source="acme_basketball", status="technical", outcomes=("none", "win"))
    match(5, duplicate=1)
    match(6, hidden=1)
    match(7, status="void")
    match(8, status="scheduled")
    match(9, source="demo", members=((1,), (7,)))
    match(10, duplicate=1, hidden=1)
    match(11, tid=2, source="acme_basketball", members=((1, 3), (2,)), row_set="team")
    match(12, members=((2,), (3,)))
    match(13, outcomes=("draw", "draw"), exact="2019-03-03")
    con.executemany("insert into match_links(match_id,kind,url) values (?,?,?)", [
        (1, "video", "https://example.test/video/1"),
        (1, "video", "https://example.test/video/2"),
        (1, "wiki", "https://example.test/source/1"),
        (1, "video", "javascript:alert(1)"),
        (3, "vk_post", "http://example.test/report/3"),
        (11, "wiki", "https://example.test/source/1"),
        (5, "wiki", "https://example.test/excluded"),
    ])
    con.executemany("""
        insert into standings(id,tournament_id,stage,source,source_ref,source_url,source_hash)
        values (?,?,?,?,?,?,?)
    """, [
        (1, 2, "Группа", "acme_basketball", "table:1", "https://example.test/table", "hash1"),
        (2, 3, "Итоги", "archive", "table:2", None, "hash2"),
    ])
    con.executemany("""
        insert into standing_rows(id,standings_id,rank,participant_key,participant_label,games,note)
        values (?,?,?,?,?,?,?)
    """, [(1, 1, 2, "alpha-team", "Alpha & неизвестный участник", 100, "Как в источнике"),
          (2, 2, None, "table-only", "Только таблица", 900, "")])
    con.executemany("insert into standing_row_players(standing_row_id,player_id) values (?,?)", [(1, 1), (2, 6)])
    con.commit()
    con.close()
    return path


def by_id(db_path, pid=1):
    return next(page for page in pages.load_player_pages(db_path) if page["id"] == pid)


def update(db_path, sql, params=()):
    """Меняется только маленький временный источник конкретного теста."""
    with sqlite3.connect(db_path) as con:
        con.execute(sql, params)


def test_охват_исходы_и_явные_исключения(player_db):
    page = by_id(player_db)
    assert page["career"] == {"matches": 6, "wins": 2, "draws": 2, "losses": 0,
                              "unknown_outcome": 2, "technical": 1, "with_source_links": 3,
                              "exact_dates": 2}
    coverage = page["coverage"]
    assert coverage["candidate_matches"] == 12
    assert coverage["excluded_matches"] == 6
    assert coverage["excluded_by_reason"] == {"demo": 1, "void": 1, "scheduled": 1, "hidden": 2, "duplicate": 2}
    assert coverage["rejected_source_links"] == 1
    assert coverage["first_exact_date"] == "2019-02-03"
    assert coverage["last_exact_date"] == "2019-03-03"
    assert len(page["tournaments"]) == 2


def test_противник_без_fk_не_теряет_игрока_и_команду(player_db):
    assert by_id(player_db, 3)["career"]["matches"] == 3
    assert by_id(player_db)["tournaments"][0]["stats"]["unknown_outcome"] == 1
    # Две независимые ничьи с тем же счётом 2:2 не склеиваются по эвристике.
    assert by_id(player_db)["career"]["draws"] == 2


def test_таблица_не_становится_матчами_или_личным_титулом(player_db):
    page = by_id(player_db, 6)
    assert page["career"]["matches"] == 0
    assert page["coverage"]["standing_rows"] == 1
    assert page["coverage"]["standing_rows_with_links"] == 0
    assert page["tournaments"][0]["year"] is None
    html = pages.build_html(page)
    assert "Год не указан" in html
    assert "место в таблице: —" in html
    assert "900 матч" not in html
    assert not page["profile_links"]
    assert by_id(player_db)["tournaments"][1]["standings"][0]["rank"] == 2


def test_нет_придуманной_карьеры_для_пустого_или_демо_игрока(player_db):
    result = pages.load_player_pages(player_db)
    assert len(result) == 6
    assert all(page["id"] != 4 for page in result)
    for pid in (5, 7):
        page = by_id(player_db, pid)
        assert page["career"]["matches"] == 0
        assert not page["profile_links"]
        assert "Это пробел архива" in pages.build_html(page)


def test_ссылки_только_из_бд_и_полный_охват_вместо_числа_примеров(player_db):
    page = by_id(player_db)
    soccer = page["tournaments"][0]
    assert soccer["source_links_total"] == 4
    assert len(soccer["source_links"]) == pages.SOURCE_LINK_LIMIT
    assert soccer["stats"]["with_source_links"] == 2
    assert sum(source["matches"] for source in soccer["sources"]) == 4
    assert "https://example.test/excluded" not in pages.build_html(page)
    with sqlite3.connect(player_db) as con:
        saved = {url for (url,) in con.execute("select url from match_links")}
    assert all(link["url"] in saved for row in page["tournaments"] for link in row["source_links"])


@pytest.mark.parametrize("slug", ["sokol", "сахарок", "Gamma_3", "UPPER", "a-3", "é", "球員", "х" * 125])
def test_имя_и_href_сохраняют_канонический_unicode_и_регистр(slug):
    filename = pages.player_filename(slug)
    assert filename == f"{slug}.html"
    href = pages.player_page_href(slug)
    assert href == f"player/{quote(slug, safe='')}.html"
    assert unquote(href).split("/") == ["player", filename]


@pytest.mark.parametrize("slug", [
    None, "", " ", ".", "..", "a/b", "a\\b", "a.html", "../x", "%2F", "?query", "a#x",
    "x:y", "x\x00y", "x\ny", "e\u0301", "con", "NUL", "Aux", "prn", "COM1", "lpt9",
    "COM¹", "lPt²", "com³", "х" * 126, "a" * 251,
])
def test_небезопасный_slug_не_получает_другого_имени_или_ссылки(slug):
    with pytest.raises(ValueError):
        pages.player_filename(slug)
    assert pages.player_page_href(slug) is None


@pytest.mark.parametrize("slug", ["", "../bad", "CON", "COM¹"])
def test_честный_fallback_и_никаких_выходов_из_каталога(player_db, tmp_path, slug):
    update(player_db, "update players set slug=? where id=5", (slug,))
    result = builder.build_pages(player_db, output_dir=tmp_path / "player")
    missing = result["unavailable"]
    assert len(missing) == 1 and missing[0]["id"] == 5
    assert missing[0]["fallback_url"].startswith("players.html?q=")
    assert result["page_urls"][slug] is None
    assert result["pages"] == 5
    assert not (tmp_path / "bad.html").exists()
    assert not (tmp_path / "player" / "Без матчей.html").exists()
    assert pages.player_page_index(player_db) == result["page_urls"]
    with pytest.raises(ValueError, match="недоступна"):
        pages.build_html(by_id(player_db, 5))


@pytest.mark.parametrize("first,second", [("beta", "BETA"), ("straße", "STRASSE"), ("Кирпич", "кирпич")])
def test_регистровые_unicode_коллизии_отключают_обе_ссылки(player_db, tmp_path, first, second):
    update(player_db, "update players set slug=? where id=2", (first,))
    update(player_db, "update players set slug=? where id=5", (second,))
    result = builder.build_pages(player_db, output_dir=tmp_path / "player")
    assert {row["id"] for row in result["unavailable"]} == {2, 5}
    assert result["page_urls"][first] is None and result["page_urls"][second] is None
    assert all("Коллизия" in row["unavailable_reason"] for row in result["unavailable"])
    assert result["pages"] == 4


def test_ник_не_переименовывает_файл(player_db):
    before = by_id(player_db)
    update(player_db, "update players set nick=? where id=1", ("Другой ник / #?",))
    after = by_id(player_db)
    assert after["filename"] == before["filename"] == "альфа.html"
    assert after["page_url"] == before["page_url"]


@pytest.mark.parametrize("url", [
    "https://example.test/a?b=1&c=2", "http://example.test/report#post3", "HTTPS://example.test/x",
])
def test_сохранённый_http_адрес_не_переписывается(url):
    assert pages.source_url(url) == url


@pytest.mark.parametrize("url", [
    None, "", "//example.test/x", "/relative", "javascript:alert(1)", "data:text/html,x",
    "file:///C:/x", "https://u:p@example.test/", "https://user@example.test/", "https://",
    "https://example.test:bad/", "https://example.test:99999/", "https://example.test/ x",
    "https://example.test/\nx", "https://example.test/\x00x", "https://example.test\\x",
])
def test_опасный_или_неполный_url_не_публикуется(url):
    assert pages.source_url(url) is None


def test_html_и_json_не_дают_выйти_из_контекста(player_db):
    hostile = '</script><img src=x onerror="alert(1)">&\u2028\u2029'
    update(player_db, "update players set nick=? where id=1", (hostile,))
    update(player_db, "update tournaments set name=? where id=1", (hostile,))
    update(player_db, "update disciplines set name=? where id=1", (hostile,))
    update(player_db, "update player_aliases set alias=? where player_id=1", (hostile,))
    update(player_db, "update standing_rows set participant_label=?,note=? where id=1", (hostile, hostile))
    update(player_db, "update matches set source_ref=? where id=1", (hostile,))
    update(player_db, "update match_links set url=? where match_id=3",
           ('https://example.test/?x="<svg/onload=alert(1)>&y=1',))
    html = pages.build_html(by_id(player_db))
    parser = PageParser(html)
    assert not re.search(r"@@[A-Z_]+@@", html)
    assert not any(tag in ("img", "svg", "iframe") for tag, _ in parser.tags)
    assert not any(key.startswith("on") for _, attrs in parser.tags for key in attrs)
    assert "&lt;img src=x onerror=&quot;" in html
    match = re.search(r'<script type="application/json" id="player-page-data">(.*?)</script>', html, re.DOTALL)
    assert match and "<" not in match[1]
    assert json.loads(match[1])["player"]["nick"] == hostile
    assert "\\u2028" in match[1] and "\\u2029" in match[1]
    for tag, attrs in parser.tags:
        if tag == "a" and attrs.get("target") == "_blank":
            assert set(attrs["rel"].split()) >= {"noopener", "noreferrer"}


def test_старый_hash_использует_ник_а_не_slug_и_исходный_регистр_acme(player_db):
    update(player_db, "update match_sides set label=upper(label) where match_id in (4,11)")
    page = by_id(player_db)
    targets = {link["url"] for link in page["profile_links"]}
    assert "../soccer.html#/player/Alpha" in targets
    assert "../acme-basketball.html#/player/ALPHA" in targets
    assert not any("%D0%B0%D0%BB" in url for url in targets)


def test_словесный_технический_результат_не_обещает_старый_профиль(player_db):
    update(player_db, "update matches set row_set='special',note='ТП обоим' where id in (1,2,3,13)")
    urls = {link["url"] for link in by_id(player_db)["profile_links"]}
    assert "../soccer.html" in urls
    assert not any(url.startswith("../soccer.html#/player/") for url in urls)


def test_итоговая_таблица_acme_без_игр_ведёт_в_каталог_не_в_пустой_профиль(player_db):
    update(player_db, "update standings set source='acme_basketball' where id=2")
    assert by_id(player_db, 6)["profile_links"] == [
        {"label": "Каталог ACME · профиль не подтверждён", "url": "../acme-basketball.html#/players"},
    ]


def test_рендер_статический_доступный_с_относительными_ассетами(player_db):
    html = pages.build_html(by_id(player_db))
    parser = PageParser(html)
    assert '<html lang="ru">' in html and 'id="main"' in html
    assert 'href="#main"' in html and '<h1 id="player-title">Alpha</h1>' in html
    assert 'href="../player-pages.css"' in html
    assert 'src="../audio-player.js"' in html
    assert 'href="%D0%B0%D0%BB%D1%8C%D1%84%D0%B0.html"' in html
    assert all("style" not in attrs for _, attrs in parser.tags)
    css = (ROOT / "player-pages.css").read_text(encoding="utf-8")
    assert ":focus-visible" in css and "prefers-reduced-motion" in css
    assert "--nes-bg: #091728" in css and "Russo One" in css


def test_store_только_читает_и_закрывает_соединение(player_db, monkeypatch):
    before = player_db.read_bytes()
    original = store.connect
    queries, connections = [], []

    def tracked(path):
        con = original(path)
        con.set_trace_callback(queries.append)
        connections.append(con)
        return con

    monkeypatch.setattr(store, "connect", tracked)
    pages.load_player_pages(player_db)
    assert queries[0] == "PRAGMA query_only=ON" and queries[1] == "BEGIN"
    assert all(query.lstrip().lower().startswith(("select", "pragma query_only=on", "begin")) for query in queries)
    assert player_db.read_bytes() == before
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        connections[0].execute("select 1")


def test_readonly_запрещает_запись_а_отсутствующая_база_не_создаётся(player_db, tmp_path):
    con = pages._connect_read_only(player_db)
    try:
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            con.execute("update players set nick='Подмена'")
    finally:
        con.close()
    missing = tmp_path / "absent.db"
    with pytest.raises(FileNotFoundError):
        pages.load_player_pages(missing)
    assert not missing.exists()


def test_pg_контракт_начинает_readonly_снимок_без_реальной_сети(monkeypatch):
    class Connection:
        row_factory = None

        def execute(self, sql):
            self.sql = sql

    con = Connection()
    monkeypatch.setattr(store, "connect", lambda _: con)
    assert pages._connect_read_only("postgresql://test.invalid/unit") is con
    assert con.sql == "BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"


def test_детерминированная_сборка_не_меняет_источник_и_не_удаляет_чужое(player_db, tmp_path):
    output = tmp_path / "player"
    output.mkdir()
    sentinel = output / "чужой-файл.txt"
    sentinel.write_text("Не трогать", encoding="utf-8")
    digest = hashlib.sha256(player_db.read_bytes()).hexdigest()
    first = builder.build_pages(player_db, output_dir=output)
    contents = {path.name: path.read_bytes() for path in first["files"]}
    second = builder.build_pages(player_db, output_dir=output)
    assert first["page_urls"] == second["page_urls"] == pages.player_page_index(player_db)
    assert contents == {path.name: path.read_bytes() for path in second["files"]}
    assert sentinel.read_text(encoding="utf-8") == "Не трогать"
    assert hashlib.sha256(player_db.read_bytes()).hexdigest() == digest
    assert all(path.parent == output for path in first["files"])


def test_ошибка_рендера_не_создаёт_частичный_каталог(player_db, tmp_path, monkeypatch):
    original = builder.build_html

    def broken(page):
        if page["id"] == 5:
            raise RuntimeError("Ошибка шаблона")
        return original(page)

    monkeypatch.setattr(builder, "build_html", broken)
    output = tmp_path / "player"
    with pytest.raises(RuntimeError, match="Ошибка шаблона"):
        builder.build_pages(player_db, output_dir=output)
    assert not output.exists()


def test_cli_требует_явный_player_каталог_и_сообщает_результат(player_db, tmp_path, capsys):
    with pytest.raises(SystemExit) as error:
        builder.main(["--db", str(player_db)])
    assert error.value.code == 2
    with pytest.raises(ValueError, match="не корень сайта"):
        builder.build_pages(player_db, output_dir=tmp_path)
    assert builder.main(["--db", str(player_db), "--output", str(tmp_path / "player")]) == 0
    assert "Страницы игроков: 6; недоступно: 0" in capsys.readouterr().out
    assert builder.ASSETS == ("player-pages.css",)


@pytest.mark.parametrize("kind", ["symlink", "junction", "parent"])
def test_запрет_перенаправления_выхода_включая_родителя(player_db, tmp_path, monkeypatch, kind):
    output = tmp_path / "player"
    redirect = output.parent if kind == "parent" else output
    method = "is_junction" if kind == "junction" else "is_symlink"
    original = getattr(Path, method, lambda _: False)
    monkeypatch.setattr(Path, method, lambda path: path == redirect or original(path), raising=False)
    with pytest.raises(ValueError, match="через ссылку"):
        builder.build_pages(player_db, output_dir=output)
    assert not output.exists()


def test_ссылка_вместо_файла_обнаруживается_до_первой_записи(player_db, tmp_path, monkeypatch):
    output = tmp_path / "player"
    output.mkdir()
    target = output / "альфа.html"
    original = Path.is_symlink
    monkeypatch.setattr(Path, "is_symlink", lambda path: path == target or original(path))
    with pytest.raises(ValueError, match="через ссылку"):
        builder.build_pages(player_db, output_dir=output)
    assert list(output.iterdir()) == []


def test_каталог_вместо_страницы_не_портится(player_db, tmp_path):
    output = tmp_path / "player"
    target = output / "альфа.html"
    target.mkdir(parents=True)
    with pytest.raises(ValueError, match="не файл"):
        builder.build_pages(player_db, output_dir=output)
    assert list(output.iterdir()) == [target]


def test_входной_файл_не_может_стать_выходной_страницей(player_db, tmp_path):
    output = tmp_path / "player"
    output.mkdir()
    source = output / "альфа.html"
    shutil.copyfile(player_db, source)
    before = source.read_bytes()
    with pytest.raises(ValueError, match="входную базу"):
        builder.build_pages(source, output_dir=output)
    assert source.read_bytes() == before
    assert list(output.iterdir()) == [source]


def test_жёсткая_ссылка_не_перезаписывает_источник(player_db, tmp_path):
    output = tmp_path / "player"
    output.mkdir()
    target = output / "альфа.html"
    target.hardlink_to(player_db)
    before = player_db.read_bytes()
    with pytest.raises(ValueError, match="жёсткой ссылкой"):
        builder.build_pages(player_db, output_dir=output)
    assert player_db.read_bytes() == before and target.read_bytes() == before


def test_реальные_ссылки_совпадают_с_действующими_soccer_acme_payload(source_db, monkeypatch):
    """Никаких HTML-сборок: штатные payload только в памяти, соединения query_only."""
    original = store.connect
    connections = []

    def read_only(path=None):
        con = original(path or source_db)
        con.execute("pragma query_only=on")
        connections.append(con)
        return con

    monkeypatch.setattr(store, "connect", read_only)
    before = hashlib.sha256(source_db.read_bytes()).hexdigest()
    try:
        from db.acme import acme_from_db
        from portal.acme_archive import build_archive
        from portal.build_soccer import compose_payload

        soccer_names = {row["player"].lower() for row in compose_payload(source_db)["profiles"]}
        archive = build_archive(acme_from_db(source_db))
        acme_names = {row["player"] for row in archive["players"]} | {
            row["canonical_player"] for row in archive["players"] if row["canonical_player"]
        }
        result = pages.load_player_pages(source_db)
        profile_counts = {"soccer": 0, "acme": 0}
        for page in result:
            for link in page["profile_links"]:
                route = urlsplit(link["url"])
                if not route.fragment.startswith("/player/"):
                    continue
                name = unquote(route.fragment[len("/player/"):])
                if route.path == "../soccer.html":
                    assert name.lower() in soccer_names, (page["slug"], name)
                    profile_counts["soccer"] += 1
                else:
                    assert route.path == "../acme-basketball.html" and name in acme_names, (page["slug"], name)
                    profile_counts["acme"] += 1
        assert profile_counts["soccer"] > 0 and profile_counts["acme"] > 0
        print("Проверены реальные hash-профили:", dict(profile_counts))
        assert hashlib.sha256(source_db.read_bytes()).hexdigest() == before
    finally:
        for con in connections:
            con.close()


def test_реальные_переходы_на_источники_имеют_сохранённый_fk_адрес(source_db):
    con = pages._connect_read_only(source_db)
    try:
        links = {(mid, url) for mid, url in con.execute("select match_id,url from match_links")}
        standings = {(sid, url) for sid, url in con.execute("""
            select r.id,s.source_url from standing_rows r join standings s on s.id=r.standings_id
        """)}
        for page in pages.load_player_pages(source_db):
            for tournament in page["tournaments"]:
                assert len(tournament["source_links"]) <= pages.SOURCE_LINK_LIMIT
                assert tournament["stats"]["with_source_links"] <= tournament["stats"]["matches"]
                for link in tournament["source_links"]:
                    assert (link["match_id"], link["url"]) in links
                    assert pages.source_url(link["url"]) == link["url"]
                for row in tournament["standings"]:
                    if row["source_url"]:
                        assert (row["id"], row["source_url"]) in standings
    finally:
        con.close()

def test_постоянный_профиль_не_угадывается_по_неоднозначному_алиасу(player_db):
    with sqlite3.connect(player_db) as con:
        con.execute("insert into player_aliases(alias,player_id,source) values ('ALPHA',2,'Архив')")
    names = pages.player_alias_urls(player_db)
    assert names["a"] == pages.player_page_href("альфа")
    assert names["alpha"] is None
    assert names["beta"] == pages.player_page_href("beta")


def test_только_опубликованная_вики_nst_появляется_рядом_с_источником(player_db):
    with sqlite3.connect(player_db) as con:
        con.execute("insert into wiki_articles(id,legacy_id,slug,title) values(1,123,'source-123','Черновик')")
        con.executemany("insert into wiki_revisions(article_id,revision,title,published_at) values(1,?,?,?)",
                        [(1, "Статья & протоколы", "2020-01-01"), (2, "Скрытая редакция", None)])
        con.execute("insert into match_links(match_id,kind,url) values(1,'wiki','https://vk.ru/page-66162180_p123')")
    html = pages.build_html(by_id(player_db))
    assert '<a href="../wiki/source-123.html">Статья &amp; протоколы</a>' in html
    assert "Скрытая редакция" not in html
    with sqlite3.connect(player_db) as con:
        con.execute("update match_links set url='https://vk.ru/page-42_p123' where url like '%_p123'")
    assert "../wiki/source-123.html" not in pages.build_html(by_id(player_db))
    with sqlite3.connect(player_db) as con:
        con.execute("update match_links set url='https://vk.com/page-66162180_123' where url like '%_p123'")
        con.execute("update wiki_articles set deleted_at='2021-01-01',deleted_by='Тест'")
    assert "../wiki/source-123.html" not in pages.build_html(by_id(player_db))

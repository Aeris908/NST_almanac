"""Общий поиск: канонические источники, опубликованные заголовки и безопасная сборка."""

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote

import pytest

import build_search_page as builder
from portal import release, site_search

ROOT = Path(__file__).resolve().parents[1]
PUBLIC_TITLE = 'Публичный <img src=x onerror="alert(1)"> & «Ёж»'
PRIVATE = "НЕПУБЛИЧНЫЙ_МАРКЕР"
QUOTE_TEXT = '</script><svg onload="alert(1)"> & фраза\u2028\u2029\nс\u00a0пробелом'


@pytest.fixture
def search_sources(tmp_path):
    """Небольшая самостоятельная БД из канонической DDL, не копия рабочего среза."""
    # Windows запрещает «?» в имени. Буквальный %3F сохраняет проверку URI-экранирования:
    # он должен стать %253F, а не декодироваться в запрещённый символ имени.
    name = "источники #%3F%.db" if os.name == "nt" else "источники #?%.db"
    db = tmp_path / name
    quotes = tmp_path / "quotes.json"
    with closing(sqlite3.connect(db)) as con:
        con.executescript((ROOT / "db/schema.sql").read_text(encoding="utf-8"))
        con.executemany("INSERT INTO disciplines(id,slug,name) VALUES (?,?,?)", [
            (1, "soccer", "Футбол Goal 3"), (2, "basketball", "Баскетбол"), (3, "hockey", "Хоккей"),
        ])
        con.executemany("INSERT INTO players(id,slug,nick,kind) VALUES (?,?,?,?)", [
            (1, "safe", '<img src=x> Ёж & "А" / ?', "player"), (2, "alpha", "Alpha", "player"),
            (3, "other-alpha", "alpha", "player"), (4, "clan", "Клан", "clan"),
            (5, "demo", "Демо-игрок", "player"), (6, "no-games", "Без матчей", "player"),
        ])
        con.executemany("INSERT INTO player_aliases(id,alias,player_id) VALUES (?,?,?)", [
            (9, "Ёж", 1), (2, "еж", 1), (5, '<script>alert("алиас")</script>', 1),
        ])
        con.executemany(
            "INSERT INTO tournaments(id,discipline_id,season,kind,name,year) VALUES (?,?,?,?,?,?)", [
                (1, 1, "Season 9", "league", "Season 9 Высшая лига", None),
                (2, 1, "Архив", "special", "Исправленное название турнира", None),
                (3, 1, "Архив", "team", "Командный чемпионат", 2020),
                (4, 2, "Season 10", "league", "ACME Season 10", None),
                (5, 3, "Сезон 1", "league", "Демо-турнир", None),
                (6, 3, "Архив", "cup", "Турнир без матчей", None),
                (7, 1, "Архив", "special", "Два документа", None),
                (8, 3, "Архив", "league", "Только подтверждённая таблица", None),
            ],
        )
        for identity in range(1, 9):
            con.execute("INSERT INTO stages(id,tournament_id,name,order_index) VALUES (?,?,?,0)",
                        (identity, identity, "Основная стадия"))
        docs = [(1, "special", "Старое название", 'public/doc <a>&?#'),
                (2, "team", "Командный чемпионат", "team_1"),
                (3, "special", "Документ без протокола", "ladder"),
                (4, "special", "Первый спорный документ", "one"),
                (5, "special", "Второй спорный документ", "two")]
        for identity, kind, title, public_id in docs:
            payload = json.dumps({"id": public_id, "chronicle": PRIVATE, "matches": [{"note": PRIVATE}]})
            con.execute("""INSERT INTO tournament_docs(id,kind,doc_key,title,payload,match_field,match_keys)
                           VALUES (?,?,?,?,?,'matches','[]')""",
                        (identity, kind, f"internal_{identity}", title, payload))
        for identity, tournament, doc, source in [
            (1, 1, None, "manual"), (2, 2, 1, "manual"), (3, 3, 2, "manual"),
            (4, 4, None, "acme_basketball"), (5, 5, None, "demo"),
            (6, 7, 4, "manual"), (7, 7, 5, "manual"), (8, 8, None, "demo"),
        ]:
            con.execute("""INSERT INTO matches(id,tournament_id,stage_id,doc_id,source,note,source_text)
                           VALUES (?,?,?,?,?,?,?)""",
                        (identity, tournament, tournament, doc, source, PRIVATE, PRIVATE))
        con.executemany("INSERT INTO match_sides(id,match_id,side_index,outcome) VALUES (?,?,0,'draw')",
                        [(1, 1), (2, 2), (3, 5)])
        con.executemany("INSERT INTO side_players(side_id,player_id) VALUES (?,?)", [(1, 1), (2, 2), (3, 5)])
        con.execute("""INSERT INTO standings(tournament_id,stage,source,source_ref,source_hash)
                       VALUES (8,'Итоги','manual','table-1','hash')""")

        articles = [
            (1, "published", PRIVATE, "draft", None, None),
            (2, "draft-only", PRIVATE, "draft", None, None),
            (3, "deleted", PRIVATE, "published", "2020-01-01", "Редактор"),
            (4, "empty", "Статья без текста", "published", None, None),
            (5, "status-only", PRIVATE, "published", None, None),
            (6, "revision-order", "Текущая статья", "published", None, None),
        ]
        for identity, slug, title, status, deleted_at, deleted_by in articles:
            con.execute("""INSERT INTO wiki_articles(
                id,slug,title,status,deleted_at,deleted_by,body_html,body_text,legacy_source,editor_name)
                VALUES (?,?,?,?,?,?,?,?,?,?)""",
                        (identity, slug, title, status, deleted_at, deleted_by, PRIVATE, PRIVATE, PRIVATE, PRIVATE))
        for article, revision, title, published_at in [
            (1, 1, "Старое опубликованное название", "2020-01-01"),
            (1, 2, PUBLIC_TITLE, "2020-02-01"), (1, 3, PRIVATE, None),
            (2, 1, PRIVATE, None), (3, 1, PRIVATE, "2020-01-01"),
            (4, 1, "Статья без текста", "2020-01-01"), (5, 1, PRIVATE, None),
            (6, 1, "Поздняя дата, старая ревизия", "2024-01-01"),
            (6, 2, "Последняя опубликованная ревизия", "2020-01-01"),
        ]:
            con.execute("""INSERT INTO wiki_revisions(article_id,revision,title,published_at,body_html,body_text)
                           VALUES (?,?,?,?,?,?)""", (article, revision, title, published_at, PRIVATE, PRIVATE))
        con.commit()
    quotes.write_text(json.dumps([
        {"id": 10, "author": '<b>Автор</b> & "Имя"', "text": QUOTE_TEXT, "private": PRIVATE},
        {"id": 2, "author": "Alpha", "text": "Другая цитата"},
    ], ensure_ascii=False), encoding="utf-8")
    return db, quotes


def records(index, kind):
    return {item["id"]: item for item in index["items"] if item["kind"] == kind}


def test_index_uses_only_last_published_titles_and_no_private_text(search_sources):
    index = site_search.build_index(*search_sources)
    articles = records(index, "article")
    assert {key: item["title"] for key, item in articles.items()} == {
        "article:1": PUBLIC_TITLE, "article:4": "Статья без текста",
        "article:6": "Последняя опубликованная ревизия",
    }
    assert articles["article:1"]["url"] == "wiki/published.html"
    assert all(set(item) == {"id", "kind", "title", "url", "meta"} for item in articles.values())
    encoded = site_search.index_bytes(index).decode("utf-8")
    assert PRIVATE not in encoded
    assert "Старое опубликованное название" not in encoded
    assert "Поздняя дата, старая ревизия" not in encoded
    assert "draft-only" not in encoded and "deleted.html" not in encoded
    assert all("text" not in item or item["kind"] == "quote" for item in index["items"])
    assert records(index, "quote")["quote:10"]["text"] == QUOTE_TEXT


def test_catalog_keeps_no_games_and_document_only_records_without_guessing(search_sources):
    index = site_search.build_index(*search_sources)
    assert index["counts"] == {"player": 4, "tournament": 10, "article": 3, "quote": 2}
    players = records(index, "player")
    assert set(players) == {"player:1", "player:2", "player:3", "player:6"}
    assert players["player:1"]["aliases"] == sorted(
        ['<script>alert("алиас")</script>', "Ёж", "еж"], key=lambda value: (value.casefold(), value))
    assert players["player:1"]["url"] == "player/safe.html"
    tournaments = records(index, "tournament")
    assert "tournament:5" not in tournaments
    assert tournaments["tournament:1"]["url"] == "soccer.html#/season/9?view=matches"
    assert tournaments["tournament:2"]["url"] == (
        "soccer.html#/special/" + quote('public/doc <a>&?#', safe="") + "?view=about")
    assert tournaments["tournament:2"]["aliases"] == ["Старое название"]
    assert tournaments["tournament:3"]["url"] == "soccer.html#/team/team_1?view=about"
    assert "2020" in tournaments["tournament:3"]["meta"]
    assert tournaments["tournament:4"]["url"].startswith(
        "acme-basketball.html#/tournament/t-acme-season-10-season-10-league-")
    assert tournaments["tournament:6"]["url"] == tournaments["tournament:8"]["url"] == ""
    assert "Отдельной страницы пока нет" in tournaments["tournament:6"]["meta"]
    assert tournaments["tournament:7"]["url"] == "soccer.html#/special"
    assert {key for key in tournaments if key.startswith("document:")} == {"document:3", "document:4", "document:5"}
    assert all(item["url"] == "quotes.html" for item in records(index, "quote").values())
    assert all(item["id"] != "document:1" for item in index["items"])


def test_profile_slug_collision_keeps_existing_catalog_link(search_sources):
    db, quotes = search_sources
    with closing(sqlite3.connect(db)) as con:
        con.execute("UPDATE players SET slug='ALPHA' WHERE id=5")
        con.commit()
    players = records(site_search.build_index(db, quotes), "player")
    assert players["player:2"]["url"] == "players.html?q=Alpha&disc=all"
    assert players["player:3"]["url"] == "player/other-alpha.html"


def test_read_only_snapshot_never_changes_sources_and_refuses_writes(search_sources):
    db, quotes = search_sources
    before = {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in search_sources}
    with site_search.read_only_database(db) as con:
        assert con.in_transaction
        assert isinstance(con.execute("SELECT nick FROM players LIMIT 1").fetchone(), sqlite3.Row)
        assert con.execute("PRAGMA query_only").fetchone()[0] == 1
        with pytest.raises(sqlite3.OperationalError):
            con.execute("UPDATE players SET nick = 'Нельзя'")
        con.execute("PRAGMA query_only = OFF")
        with pytest.raises(sqlite3.OperationalError):
            con.execute("UPDATE players SET nick = 'Всё ещё нельзя'")
    site_search.build_index(db, quotes)
    assert before == {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in search_sources}
    assert not any(db.parent.glob(db.name + "-*"))


def test_missing_database_is_not_created(tmp_path):
    missing = tmp_path / "missing.db"
    with pytest.raises(FileNotFoundError), site_search.read_only_database(missing):
        pytest.fail("Несуществующая БД открылась")
    assert not missing.exists()


def test_read_only_transaction_keeps_snapshot_and_closes_on_body_error(search_sources):
    db, quotes = search_sources
    with closing(sqlite3.connect(db)) as writer:
        assert writer.execute("PRAGMA journal_mode = WAL").fetchone()[0] == "wal"
        with (pytest.raises(RuntimeError, match="Контрольный сбой"),
              site_search.read_only_database(db) as reader):
            assert reader.execute("SELECT nick FROM players WHERE id = 2").fetchone()[0] == "Alpha"
            writer.execute("UPDATE players SET nick = 'Новое имя' WHERE id = 2")
            writer.commit()
            assert reader.execute("SELECT nick FROM players WHERE id = 2").fetchone()[0] == "Alpha"
            raise RuntimeError("Контрольный сбой")
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            reader.execute("SELECT 1")
    assert records(site_search.build_index(db, quotes), "player")["player:2"]["title"] == "Новое имя"


def test_read_only_connection_closes_if_begin_fails(search_sources, monkeypatch):
    db, _ = search_sources
    statements = []

    class FailedBegin:
        closed = False

        def execute(self, sql):
            statements.append(sql)
            if sql == "BEGIN":
                raise sqlite3.OperationalError("Контрольный сбой BEGIN")

        def close(self):
            self.closed = True

    con = FailedBegin()
    monkeypatch.setattr(site_search.store, "connect_sqlite_readonly", lambda path: con)
    with pytest.raises(sqlite3.OperationalError, match="сбой BEGIN"), site_search.read_only_database(db):
        pytest.fail("Чтение началось после отказа BEGIN")
    assert statements == ["PRAGMA query_only = ON", "BEGIN"]
    assert con.row_factory is sqlite3.Row
    assert con.closed


def test_reader_does_not_select_fulltext_protocols_or_call_environment(search_sources, monkeypatch):
    connect = sqlite3.connect
    shared_connect = site_search.store.connect_sqlite_readonly
    db, _ = search_sources
    requested_paths = []
    protected = {
        "wiki_articles": {"body_html", "body_text", "legacy_source", "legacy_metadata", "title", "editor_name"},
        "wiki_revisions": {"body_html", "body_text", "media_json", "editor_name", "note"},
        "matches": {"note", "source_text", "source_page", "source_locator", "series_detail"},
    }
    reads = []

    def authorize(action, table, column, *_):
        if action == sqlite3.SQLITE_READ:
            reads.append((table, column))
            if column in protected.get(table, set()):
                return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    def guarded_connect(*args, **kwargs):
        uri = str(args[0])
        assert kwargs.get("uri") and uri == db.resolve().as_uri() + "?mode=ro"
        assert all(token in uri for token in ("%D0", "%20", "%23", "%25"))
        assert ("%253F" if os.name == "nt" else "%3F") in uri
        con = connect(*args, **kwargs)
        con.set_authorizer(authorize)
        return con

    def guarded_shared_connect(path):
        requested_paths.append(path)
        return shared_connect(path)

    import portal.env_file as env

    def forbidden(*_args, **_kwargs):
        pytest.fail("Поиск вызвал загрузчик секретов")

    monkeypatch.setattr(env, "secret", forbidden)
    monkeypatch.setattr(env, "load", forbidden)
    monkeypatch.setattr(site_search.store.sqlite3, "connect", guarded_connect)
    monkeypatch.setattr(site_search.store, "connect_sqlite_readonly", guarded_shared_connect)
    index = site_search.build_index(*search_sources)
    assert requested_paths == [db.resolve()]
    assert index["counts"]["article"] == 3
    assert ("wiki_revisions", "title") in reads
    assert not any(column in protected.get(table, set()) for table, column in reads)


def test_order_and_bytes_are_stable_after_carrier_reordering(search_sources):
    db, quotes = search_sources
    first = site_search.index_bytes(site_search.build_index(db, quotes))
    quotes.write_text(json.dumps(list(reversed(json.loads(quotes.read_text(encoding="utf-8")))),
                                 ensure_ascii=False, indent=4), encoding="utf-8")
    with closing(sqlite3.connect(db)) as con:
        con.execute("UPDATE players SET updated_at = '2099-01-01'")
        con.commit()
        con.execute("VACUUM")
    second = site_search.index_bytes(site_search.build_index(db, quotes))
    assert first == second
    items = json.loads(first)["items"]
    assert items == sorted(items, key=lambda item: (
        site_search.KINDS.index(item["kind"]), item["title"].casefold(), item["id"]))
    assert [item["id"] for item in items if item["title"].casefold() == "alpha"] == ["player:2", "player:3"]


@pytest.mark.parametrize("slug", ["../escape", "index", "two/parts", "bad%2fslug", "upperCase", "bad\\file", "bad.html"])
def test_published_article_slug_is_validated_before_output(search_sources, tmp_path, slug):
    db, quotes = search_sources
    with closing(sqlite3.connect(db)) as con:
        con.execute("UPDATE wiki_articles SET slug = ? WHERE id = 1", (slug,))
        con.commit()
    output = tmp_path / "unbuilt"
    with pytest.raises(ValueError, match="slug"):
        builder.build_page(output, db_path=db, quotes_path=quotes)
    assert not output.exists()


@pytest.mark.parametrize("value", [
    {}, ["строка"], [{"id": True, "author": "A", "text": "B"}],
    [{"id": "1", "author": "A", "text": "B"}], [{"id": 0, "author": "A", "text": "B"}],
    [{"id": 1, "author": "", "text": "B"}], [{"id": 1, "author": "A", "text": " "}],
    [{"id": 1, "author": "A", "text": "B"}, {"id": 1, "author": "A", "text": "C"}],
])
def test_invalid_quote_carrier_is_not_silently_published(search_sources, tmp_path, value):
    db, quotes = search_sources
    quotes.write_text(json.dumps(value), encoding="utf-8")
    output = tmp_path / "unbuilt"
    with pytest.raises((TypeError, ValueError)):
        builder.build_page(output, db_path=db, quotes_path=quotes)
    assert not output.exists()


class Page(HTMLParser):
    """Достаточный для проверки семантики HTML разборщик стандартной библиотеки."""

    def __init__(self, source):
        super().__init__()
        self.tags = []
        self.feed(source)

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))

    def element(self, identity):
        return next((tag, attrs) for tag, attrs in self.tags if attrs.get("id") == identity)


def test_builder_publishes_only_owned_bundle_and_safe_accessible_html(search_sources, tmp_path):
    db, quotes = search_sources
    output = tmp_path / "bundle"
    output.mkdir()
    (output / "keep.txt").write_text("Чужой файл", encoding="utf-8")
    result = builder.build_page(output, db_path=db, quotes_path=quotes)
    content = result["index"].read_bytes()
    digest = hashlib.sha256(content).hexdigest()
    assert result["index"] == output / f"site-data/search-{digest}.json"
    assert result["index_bytes"] == len(content)
    page = result["page"].read_text(encoding="utf-8")
    html = Page(page)
    assert "@@" not in page and PUBLIC_TITLE not in page and QUOTE_TEXT not in page
    assert html.element("siteSearch")[1]["data-index-url"] == f"site-data/search-{digest}.json"
    assert html.element("searchForm")[1]["role"] == "search"
    assert html.element("searchQuery")[1]["maxlength"] == "200"
    assert html.element("searchStatus")[1]["aria-live"] == "polite"
    assert html.element("searchError")[1]["role"] == "alert"
    assert html.element("searchResults")[0] == "ol"
    for identity in ("searchReset", "searchRetry", "searchMore"):
        tag, attrs = html.element(identity)
        assert tag == "button" and attrs["type"] == "button"
    for identity in ("searchQuery", "searchKind"):
        assert any(tag == "label" and attrs.get("for") == identity for tag, attrs in html.tags)
    assert any(tag == "a" and attrs.get("href") == "timeline.html" for tag, attrs in html.tags)
    assert not any(tag == "script" and "src" not in attrs for tag, attrs in html.tags)
    assert not any(name.startswith("on") for _, attrs in html.tags for name in attrs)
    assert not any(attrs.get("src", "").startswith(("http:", "https:", "//")) for _, attrs in html.tags)
    assert all(path.read_bytes() == (ROOT / path.name).read_bytes() for path in result["assets"])
    assert (output / "keep.txt").read_text(encoding="utf-8") == "Чужой файл"
    manifest = json.loads(result["manifest"].read_text(encoding="utf-8"))
    assert manifest == {"version": 1, "files": sorted([
        "search.html", "search.js", "search.css", f"site-data/search-{digest}.json",
    ])}


def test_second_build_keeps_previous_hash_and_unrelated_site_data(search_sources, tmp_path):
    db, quotes = search_sources
    output = tmp_path / "bundle"
    first = builder.build_page(output, db_path=db, quotes_path=quotes)
    before = {path: path.read_bytes() for path in [first["page"], first["index"], first["manifest"]]}
    builder.build_page(output, db_path=db, quotes_path=quotes)
    assert before == {path: path.read_bytes() for path in before}
    unrelated = output / "site-data/other.json"
    unrelated.write_text("{}", encoding="utf-8")
    quotes.write_text("[]", encoding="utf-8")
    second = builder.build_page(output, db_path=db, quotes_path=quotes)
    assert second["index"] != first["index"]
    assert first["index"].read_bytes() == before[first["index"]]
    assert unrelated.read_text(encoding="utf-8") == "{}"


def test_generated_index_is_accepted_by_real_client_validator(search_sources, tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js недоступен для проверки контракта Python/JS")
    db, quotes = search_sources
    result = builder.build_page(tmp_path / "bundle", db_path=db, quotes_path=quotes)
    script = (
        "const fs=require('node:fs'); const s=require(process.argv[1]);"
        "const raw=JSON.parse(fs.readFileSync(process.argv[2],'utf8'));"
        "const items=s.validateIndex(raw);"
        "console.log(JSON.stringify({count:items.length,aliases:s.search(items,'еж','player').length}));"
    )
    process = subprocess.run([node, "-e", script, str(ROOT / "search.js"), str(result["index"])],
                             check=True, capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert json.loads(process.stdout) == {"count": 19, "aliases": 1}


def test_output_directory_cannot_be_a_file(search_sources, tmp_path):
    db, quotes = search_sources
    output = tmp_path / "not-a-directory"
    output.write_bytes(b"keep")
    with pytest.raises(ValueError, match="Каталог вывода"):
        builder.build_page(output, db_path=db, quotes_path=quotes)
    assert output.read_bytes() == b"keep"


@pytest.mark.parametrize("source_name", ["db", "quotes"])
@pytest.mark.parametrize("name", ["search.html", "search.js", "search.css", builder.MANIFEST])
def test_output_cannot_overwrite_input_by_same_path(search_sources, tmp_path, source_name, name):
    db, quotes = search_sources
    output = tmp_path / "bundle"
    output.mkdir()
    target = output / name
    target.write_bytes((db if source_name == "db" else quotes).read_bytes())
    before = target.read_bytes()
    with pytest.raises(ValueError, match="источники"):
        builder.build_page(output, db_path=target if source_name == "db" else db,
                           quotes_path=target if source_name == "quotes" else quotes)
    assert target.read_bytes() == before
    assert list(output.iterdir()) == [target]


def test_output_cannot_overwrite_hardlinked_input(search_sources, tmp_path):
    db, quotes = search_sources
    output = tmp_path / "bundle"
    output.mkdir()
    os.link(db, output / "search.html")
    before = db.read_bytes()
    with pytest.raises(ValueError, match="источники"):
        builder.build_page(output, db_path=db, quotes_path=quotes)
    assert db.read_bytes() == before
    assert list(output.iterdir()) == [output / "search.html"]


@pytest.mark.parametrize("source_name", ["db", "quotes"])
def test_hashed_index_target_cannot_overwrite_input(search_sources, tmp_path, source_name):
    db, quotes = search_sources
    digest = hashlib.sha256(site_search.index_bytes(site_search.build_index(db, quotes))).hexdigest()
    output = tmp_path / "bundle"
    target = output / f"site-data/search-{digest}.json"
    target.parent.mkdir(parents=True)
    target.write_bytes((db if source_name == "db" else quotes).read_bytes())
    before = target.read_bytes()
    with pytest.raises(ValueError, match="источники"):
        builder.build_page(output, db_path=target if source_name == "db" else db,
                           quotes_path=target if source_name == "quotes" else quotes)
    assert target.read_bytes() == before
    assert not (output / "search.html").exists()


@pytest.mark.parametrize("name", ["search.js", builder.MANIFEST, "site-data"])
def test_output_directory_in_file_position_is_rejected_before_staging(search_sources, tmp_path, name):
    db, quotes = search_sources
    output = tmp_path / "bundle"
    (output / name).mkdir(parents=True)
    if name == "site-data":
        content = site_search.index_bytes(site_search.build_index(db, quotes))
        name = f"site-data/search-{hashlib.sha256(content).hexdigest()}.json"
        (output / name).mkdir()
    before = sorted(path.relative_to(tmp_path) for path in tmp_path.rglob("*"))
    with pytest.raises(ValueError):
        builder.build_page(output, db_path=db, quotes_path=quotes)
    assert before == sorted(path.relative_to(tmp_path) for path in tmp_path.rglob("*"))


@pytest.mark.parametrize("location", ["output", "ancestor", "search.html", "search.js", "site-data", "manifest", "index"])
def test_symlink_or_junction_decision_rejects_before_any_staging(search_sources, tmp_path, monkeypatch, location):
    db, quotes = search_sources
    output = tmp_path / "ancestor" / "bundle"
    content = site_search.index_bytes(site_search.build_index(db, quotes))
    names = {"output": output, "ancestor": output.parent, "manifest": output / builder.MANIFEST,
             "index": output / f"site-data/search-{hashlib.sha256(content).hexdigest()}.json"}
    linked = names.get(location, output / location)
    is_link = release._is_link
    monkeypatch.setattr(release, "_is_link", lambda path: Path(path) == linked or is_link(path))
    with pytest.raises(ValueError, match="ссылкой"):
        builder.build_page(output, db_path=db, quotes_path=quotes)
    assert not output.parent.exists()


def test_real_directory_symlink_does_not_receive_generated_files(search_sources, tmp_path):
    db, quotes = search_sources
    actual = tmp_path / "actual"
    actual.mkdir()
    linked = tmp_path / "linked"
    try:
        linked.symlink_to(actual, target_is_directory=True)
    except OSError as error:
        pytest.skip(f"Создание реального symlink недоступно: {error}")
    with pytest.raises(ValueError, match="ссылкой"):
        builder.build_page(linked / "bundle", db_path=db, quotes_path=quotes)
    assert list(actual.iterdir()) == []


def test_cli_requires_explicit_output_and_reports_paths(search_sources, tmp_path, capsys):
    with pytest.raises(SystemExit) as error:
        builder.main([])
    assert error.value.code == 2
    db, quotes = search_sources
    result = builder.main(["--db", str(db), "--quotes", str(quotes), "--output", str(tmp_path / "bundle")])
    output = capsys.readouterr().out
    assert f"Страница: {result['page']}" in output
    assert f"Индекс: {result['index']} ({result['index_bytes']} байт)" in output
    assert "player=4, tournament=10, article=3, quote=2" in output


def test_cli_failure_does_not_leave_partial_bundle(search_sources, tmp_path, capsys):
    db, quotes = search_sources
    quotes.write_text("not json", encoding="utf-8")
    output = tmp_path / "bundle"
    with pytest.raises(SystemExit) as error:
        builder.main(["--db", str(db), "--quotes", str(quotes), "--output", str(output)])
    assert error.value.code == 1
    assert "Поиск не собран" in capsys.readouterr().err
    assert not output.exists()


def test_cli_subprocess_preserves_sources_and_builds_complete_bundle(search_sources, tmp_path):
    db, quotes = search_sources
    before = {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in search_sources}
    output = tmp_path / "готовый поиск"
    process = subprocess.run([
        sys.executable, "-B", "-X", "utf8", str(ROOT / "build_search_page.py"),
        "--db", str(db), "--quotes", str(quotes), "--output", str(output),
    ], check=False, capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert process.returncode == 0, process.stdout + process.stderr
    assert "player=4, tournament=10, article=3, quote=2" in process.stdout
    manifest = json.loads((output / builder.MANIFEST).read_text(encoding="utf-8"))
    assert all((output / name).is_file() for name in manifest["files"])
    assert before == {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in search_sources}


def test_publish_failure_restores_previous_complete_bundle(search_sources, tmp_path, monkeypatch):
    db, quotes = search_sources
    output = tmp_path / "bundle"
    builder.build_page(output, db_path=db, quotes_path=quotes)
    before = {path.relative_to(output): path.read_bytes() for path in output.rglob("*") if path.is_file()}
    quotes.write_text("[]", encoding="utf-8")
    replace = Path.replace

    def fail_manifest(path, target):
        if Path(target) == output / builder.MANIFEST:
            raise OSError("Сбой переключения манифеста")
        return replace(path, target)

    monkeypatch.setattr(Path, "replace", fail_manifest)
    with pytest.raises(OSError, match="Сбой переключения"):
        builder.build_page(output, db_path=db, quotes_path=quotes)
    after = {path.relative_to(output): path.read_bytes() for path in output.rglob("*") if path.is_file()}
    assert before == after

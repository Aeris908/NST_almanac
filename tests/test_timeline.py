"""Изолированные проверки датировки, provenance, read-only сборки и статического UI."""

import hashlib
import json
import os
import shutil
import socket
import sqlite3
import stat
import subprocess
import sys
from html.parser import HTMLParser
from pathlib import Path
from types import SimpleNamespace

import pytest

import build_timeline_page as builder
from build_timeline_page import ASSETS, build_html, build_page, main
from db import store
from portal.timeline import build_timeline, open_readonly, safe_source_url

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def offline_only(monkeypatch):
    """Даже случайная будущая зависимость не должна читать .env или обращаться в сеть."""
    def refused(*args, **kwargs):
        raise AssertionError("Хронология не должна обращаться в сеть")

    original_open = Path.open

    def guarded_open(path, *args, **kwargs):
        assert path.name != ".env", "Хронология не должна читать .env"
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", refused)
    monkeypatch.setattr(socket, "create_connection", refused)
    monkeypatch.setattr(Path, "open", guarded_open)


@pytest.fixture
def timeline_store(tmp_path):
    """Пустая каноническая схема: рабочая nst.db тестам не требуется."""
    # В Windows «?» запрещён, но буквальный %3F проверяет отсутствие двойного декодирования.
    name = "хронология #%3F%.sqlite" if os.name == "nt" else "хронология #?%.sqlite"
    path = tmp_path / name
    con = sqlite3.connect(path)
    con.executescript((ROOT / "db" / "schema.sql").read_text(encoding="utf-8"))
    con.executemany("insert into disciplines(id, slug, name) values (?,?,?)", [
        (1, "soccer", "Футбол"), (2, "basketball", "Баскетбол"),
        (3, "dodgeball", "Вышибалы"), (4, "mini_battles", "Минибаттлы"),
    ])
    con.commit()
    try:
        yield path, con
    finally:
        con.close()


def tournament(con, item_id=1, *, name="Турнир", season="Season 42", year=None, discipline=1):
    con.execute("insert into tournaments(id, discipline_id, season, kind, name, year) values (?,?,?,'league',?,?)",
                (item_id, discipline, season, name, year))
    con.execute("insert into stages(id, tournament_id, name, order_index) values (?,?,'Этап',0)",
                (item_id, item_id))


def document(con, item_id=1, *, payload=None, title="Документ"):
    encoded = payload if isinstance(payload, str) else json.dumps(payload or {}, ensure_ascii=False)
    con.execute("insert into tournament_docs(id,kind,doc_key,title,payload,match_field,match_keys) "
                "values (?,'special',?,?,?,'matches','[]')", (item_id, f"doc-{item_id}", title, encoded))


def match(con, item_id=1, *, tournament_id=1, doc_id=None, day=None, precision="none",
          source="vk_wiki", raw=None, status="played", hidden=None, duplicate=None, ref=None):
    con.execute("insert into matches(id,tournament_id,stage_id,doc_id,played_on,date_precision,source,"
                "source_ref,source_locator,source_page,source_date_raw,status,hidden_by,duplicate_of) "
                "values (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (item_id, tournament_id, tournament_id, doc_id, day, precision, source, ref,
                 f"носитель#{item_id}", "страница", raw, status, hidden, duplicate))


def dataset(store):
    path, con = store
    con.commit()
    return build_timeline(path)


def event(data, event_id="tournament-1"):
    return next(item for item in data["events"] if item["id"] == event_id)


def test_empty_snapshot_has_honest_empty_states(timeline_store):
    data = dataset(timeline_store)
    assert data["events"] == []
    assert data["stats"]["rows"] == data["stats"]["events"] == 0
    html = build_html(data)
    assert "Подтверждаемых календарных отметок в этой выборке нет" in html
    assert "Недатированных записей в этой выборке нет" in html
    assert "@@" not in html
    assert "<script" not in html


def test_readonly_connection_cannot_write_or_create_missing_db(timeline_store, tmp_path):
    path, _ = timeline_store
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    with open_readonly(path) as con:
        assert con.in_transaction
        assert isinstance(con.execute("select slug from disciplines limit 1").fetchone(), sqlite3.Row)
        assert con.execute("pragma query_only").fetchone()[0] == 1
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            con.execute("insert into disciplines(slug,name) values ('x','x')")
        con.execute("pragma query_only = off")
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            con.execute("insert into disciplines(slug,name) values ('x','x')")
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before
    missing = tmp_path / "не существует.db"
    with pytest.raises(FileNotFoundError):
        build_timeline(missing)
    assert not missing.exists()


def test_readonly_connection_uses_shared_store_with_escaped_uri(timeline_store, monkeypatch):
    path, _ = timeline_store
    connect = sqlite3.connect
    shared_connect = store.connect_sqlite_readonly
    requested_paths = []

    def guarded_connect(database, **kwargs):
        uri = str(database)
        assert kwargs.get("uri") and uri == path.resolve().as_uri() + "?mode=ro"
        assert all(token in uri for token in ("%D0", "%20", "%23", "%25"))
        assert ("%253F" if os.name == "nt" else "%3F") in uri
        return connect(uri, **kwargs)

    def guarded_shared_connect(db_path):
        requested_paths.append(db_path)
        return shared_connect(db_path)

    monkeypatch.setattr(store.sqlite3, "connect", guarded_connect)
    monkeypatch.setattr(store, "connect_sqlite_readonly", guarded_shared_connect)
    assert build_timeline(path)["events"] == []
    assert requested_paths == [path.resolve()]


def test_readonly_transaction_keeps_snapshot_and_closes_on_body_error(timeline_store):
    path, writer = timeline_store
    tournament(writer, year=2017)
    writer.commit()
    assert writer.execute("pragma journal_mode = wal").fetchone()[0] == "wal"
    with (pytest.raises(RuntimeError, match="Контрольный сбой"),
          open_readonly(path) as reader):
        assert reader.execute("select year from tournaments where id = 1").fetchone()[0] == 2017
        writer.execute("update tournaments set year = 2018 where id = 1")
        writer.commit()
        assert reader.execute("select year from tournaments where id = 1").fetchone()[0] == 2017
        raise RuntimeError("Контрольный сбой")
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        reader.execute("select 1")
    assert event(build_timeline(path))["date"]["start"] == "2018"


def test_readonly_connection_closes_if_begin_fails(timeline_store, monkeypatch):
    path, _ = timeline_store
    statements = []

    class FailedBegin:
        closed = False

        def execute(self, sql):
            statements.append(sql)
            if sql == "begin":
                raise sqlite3.OperationalError("Контрольный сбой BEGIN")

        def close(self):
            self.closed = True

    con = FailedBegin()
    monkeypatch.setattr(store, "connect_sqlite_readonly", lambda path: con)
    with pytest.raises(sqlite3.OperationalError, match="сбой BEGIN"), open_readonly(path):
        pytest.fail("Чтение началось после отказа BEGIN")
    assert statements == ["pragma query_only = on", "begin"]
    assert con.row_factory is sqlite3.Row
    assert con.closed


def test_year_in_title_season_raw_or_source_order_is_not_a_date(timeline_store):
    _, con = timeline_store
    tournament(con, name="Турнир 2018", season="2018 — 2019")
    match(con, raw="2018", precision="season")
    match(con, 2, raw="1448385913", precision="source_order")
    data = dataset(timeline_store)
    assert len(data["events"]) == 1
    item = event(data)
    assert item["date"]["precision"] == "unknown"
    assert item["date"]["evidence"] == []
    assert data["stats"]["dated_rows"] == 0
    assert "Год неизвестен · месяц и день неизвестны" in build_html(data)


def test_explicit_tournament_year_preserves_year_precision(timeline_store):
    _, con = timeline_store
    tournament(con, year=2017)
    item = event(dataset(timeline_store))
    assert item["date"] == {"precision": "year", "start": "2017", "end": "2017", "conflict": False,
                            "evidence": [{"record": "tournaments#1", "field": "year", "value": 2017}]}
    html = build_html(dataset(timeline_store))
    assert '<time datetime="2017">2017</time>' in html
    assert "2017-01-01" not in html
    assert "месяц и день неизвестны" in html


@pytest.mark.parametrize(("raw", "first", "last"), [
    ("2017 (Осень)", "2017", "2017"),
    ("2015 (Июль — Сентябрь)", "2015", "2015"),
    ("2012 — 2013", "2012", "2013"),
    ("2020-2022", "2020", "2022"),
])
def test_dedicated_document_period_is_not_upgraded_to_months_or_days(timeline_store, raw, first, last):
    _, con = timeline_store
    tournament(con)
    document(con, payload={"season_year": raw})
    match(con, doc_id=1)
    data = dataset(timeline_store)
    item = event(data)
    assert item["date"]["start"] == first
    assert item["date"]["end"] == last
    assert item["date"]["precision"] == ("year" if first == last else "year_range")
    assert item["date"]["evidence"][0]["field"] == "payload.season_year"
    assert raw in build_html(data)
    assert data["stats"]["types"] == {"tournament": 1}


def test_conflicting_years_remain_undated_with_both_provenance_values(timeline_store):
    _, con = timeline_store
    tournament(con)
    document(con, payload={"season_year": "2018 (Межсезонье)", "year": "2019"})
    match(con, doc_id=1)
    data = dataset(timeline_store)
    assert event(data)["date"]["precision"] == "unknown"
    assert event(data)["date"]["conflict"] is True
    assert len(event(data)["date"]["evidence"]) == 2
    html = build_html(data)
    assert "2018 (Межсезонье)" in html and "2019" in html
    assert "единая датировка не выбрана" in html
    assert 'id="year-2018"' not in html


def test_archive_days_are_separate_observations_not_tournament_dates(timeline_store):
    _, con = timeline_store
    tournament(con, name="Турнир 2021")
    match(con, 1, day="2016-12-31", precision="exact", raw="исходная дата")
    match(con, 2, day="2017-01-02", precision="exact", source="manual", ref="строка-2")
    match(con, 3, day="2017-12-30", precision="exact")
    match(con, 4)
    data = dataset(timeline_store)
    assert event(data)["date"]["precision"] == "unknown"
    assert event(data)["coverage"]["undated_rows"] == 1
    assert data["stats"]["types"] == {"archive_records": 2, "tournament": 1}
    observation = event(data, "tournament-1-records-2017")
    assert observation["date"]["precision"] == "exact"
    assert observation["date"]["start"] == "2017-01-02"
    assert observation["date"]["end"] == "2017-12-30"
    assert [item["id"] for item in observation["date"]["evidence"]] == [2, 3]
    assert observation["date"]["evidence"][0]["source_ref"] == "строка-2"
    assert observation["parent_id"] == "tournament-1"
    html = build_html(data)
    assert 'datetime="2017-01-02"' in html
    assert "не даты начала или окончания турнира" in html
    assert "исходная дата" in html


def test_document_year_is_not_silently_replaced_by_later_record_dates(timeline_store):
    _, con = timeline_store
    tournament(con)
    document(con, payload={"season_year": "2021 (Осень)", "year": "2021"})
    match(con, doc_id=1, day="2025-09-25", precision="exact")
    data = dataset(timeline_store)
    assert event(data)["date"]["start"] == "2021"
    assert event(data, "tournament-1-records-2025")["date"]["start"] == "2025-09-25"
    assert "календарные отметки вне периода документа" in build_html(data)


@pytest.mark.parametrize("linked", [True, False])
def test_document_title_with_calendar_day_is_only_title_evidence(timeline_store, linked):
    _, con = timeline_store
    title = "Протокол 29.02.2020 / 2020-02-29"
    document(con, title=title, payload={"title": title, "date": "2020-02-29",
                                      "description": "Начало турнира 2020-02-29"})
    if linked:
        tournament(con)
        match(con, doc_id=1)
    data = dataset(timeline_store)
    item = event(data, "tournament-1" if linked else "document-1")
    assert item["date"]["precision"] == "unknown"
    assert item["date"]["evidence"] == []
    assert data["stats"]["dated_rows"] == 0
    html = build_html(data)
    assert title in html
    assert "Год неизвестен · месяц и день неизвестны" in html
    assert 'datetime="2020-02-29"' not in html
    assert 'id="year-2020"' not in html


@pytest.mark.parametrize("year", [True, False, "0000", "2019 — 2018", "29.02.2020", "2020-02-29",
                                 "около 2020", {"year": 2020}])
def test_unrecognised_period_stays_undated_and_explained(timeline_store, year):
    _, con = timeline_store
    document(con, payload={"year": year})
    data = dataset(timeline_store)
    item = event(data, "document-1")
    assert item["date"]["precision"] == "unknown"
    assert item["date"]["evidence"][0]["value"] == year
    assert data["stats"]["undated_events"] == 1
    assert "Часть полей периода не распознана" in build_html(data)


def test_valid_leap_day_and_all_original_precisions_are_preserved(timeline_store):
    _, con = timeline_store
    tournament(con)
    match(con, 1, day="2020-02-29", precision="exact", raw="не интерпретировать", ref="leap-day")
    for item_id, precision in enumerate(("none", "source_order", "season", "month"), start=2):
        match(con, item_id, precision=precision)
    data = dataset(timeline_store)
    assert event(data)["coverage"]["precisions"] == {
        "exact": 1, "month": 1, "none": 1, "season": 1, "source_order": 1}
    assert event(data)["coverage"]["undated_rows"] == 4
    exact = event(data, "tournament-1-records-2020")
    assert exact["date"]["start"] == exact["date"]["end"] == "2020-02-29"
    assert exact["date"]["evidence"][0]["source_ref"] == "leap-day"
    assert exact["date"]["evidence"][0]["source_date_raw"] == "не интерпретировать"
    assert '<time datetime="2020-02-29">29.02.2020</time>' in build_html(data)


def test_multiple_documents_do_not_override_each_other_or_tournament_year(timeline_store):
    _, con = timeline_store
    tournament(con, year=2018)
    document(con, 1, payload={"season_year": "2018"})
    document(con, 2, payload={"year": "2019"})
    match(con, 1, doc_id=1)
    match(con, 2, doc_id=2)
    item = event(dataset(timeline_store))
    assert item["date"]["precision"] == "unknown"
    assert item["date"]["conflict"] is True
    assert [entry["record"] for entry in item["date"]["evidence"]] == [
        "tournaments#1", "tournament_docs#1", "tournament_docs#2"]
    assert any("единая датировка не выбрана" in flag for flag in item["flags"])


@pytest.mark.parametrize(("day", "precision"), [
    (None, "exact"), ("2017-02-30", "exact"), ("20170101", "exact"),
    ("2020-W09-6", "exact"), (" 2020-02-29 ", "exact"),
    ("2017-01-01T00:00:00", "exact"), ("2017-01-01", "none"),
    ("2017-01-01", "month"), ("2017-01-01", "source_order"),
])
def test_missing_invalid_or_coarse_dates_are_not_used_as_exact(timeline_store, day, precision):
    _, con = timeline_store
    tournament(con)
    match(con, day=day, precision=precision)
    data = dataset(timeline_store)
    assert data["stats"]["dated_rows"] == 0
    assert data["stats"]["types"] == {"tournament": 1}
    assert event(data)["coverage"]["invalid_date_rows"] == 1


def test_visibility_excludes_hidden_void_scheduled_demo_but_not_duplicate_mark(timeline_store):
    _, con = timeline_store
    tournament(con)
    match(con, 1)
    match(con, 2, status="technical", duplicate=1)
    match(con, 3, hidden=1, day="2017-01-01", precision="exact")
    match(con, 4, status="void", day="2018-01-01", precision="exact")
    match(con, 5, status="scheduled", day="2019-01-01", precision="exact")
    match(con, 6, source="demo", day="2020-01-01", precision="exact")
    data = dataset(timeline_store)
    assert event(data)["coverage"]["rows"] == 2
    assert event(data)["coverage"]["duplicate_marked_rows"] == 1
    assert data["stats"]["source_rows"] == 6
    assert data["stats"]["excluded_rows"] == {"demo": 1, "hidden": 1, "scheduled": 1, "void": 1}
    assert data["stats"]["dated_rows"] == 0


def test_demo_and_ignored_disciplines_do_not_reappear_as_orphan_documents(timeline_store):
    _, con = timeline_store
    for item_id, discipline, source in [(1, 1, "demo"), (2, 3, "vk_wiki"), (3, 4, "vk_wiki")]:
        tournament(con, item_id, name=f"Турнир {item_id}", discipline=discipline)
        document(con, item_id, payload={"year": "2017"})
        match(con, item_id, tournament_id=item_id, doc_id=item_id, source=source,
              day="2017-01-01", precision="exact")
    data = dataset(timeline_store)
    assert data["events"] == []
    assert data["stats"]["excluded_rows"] == {"demo": 1, "ignored_discipline": 2}


def test_document_without_matches_is_preserved_without_invented_results(timeline_store):
    _, con = timeline_store
    document(con, payload={"season_year": "2020-2022", "archive_note": "Архив неполный"})
    data = dataset(timeline_store)
    item = event(data, "document-1")
    assert item["type"] == "document"
    assert item["coverage"]["rows"] == 0
    assert item["discipline"] == "Не указана в связях БД"
    html = build_html(data)
    assert "Архив неполный" in html
    assert "отсутствие не доказывает отсутствие игр" in html
    assert data["stats"]["types"] == {"document": 1}


@pytest.mark.parametrize("payload", ["{сломано", "[]", "null"])
def test_malformed_document_is_flagged_not_dated_or_dropped(timeline_store, payload):
    _, con = timeline_store
    document(con, payload=payload)
    data = dataset(timeline_store)
    item = event(data, "document-1")
    assert item["date"]["precision"] == "unknown"
    assert "JSON документа повреждён" in build_html(data)


@pytest.mark.parametrize("value", [
    None, "", "javascript:alert(1)", "data:text/html,x", "//example.test/", "/relative", "ftp://example.test/",
    "https://", "https://example.test/\npath", " https://example.test/", "https://example.test/\x7f",
    "https://user:password@example.test/", "https://example.test:wrong/", "https://[broken/",
    "https://example.test\\@evil.test/", "https:/example.test/", "https://user@example.test/",
    "h\tttps://example.test/", "https://example.test/\u2028path", "https%3A//example.test/",
])
def test_source_links_reject_non_http_or_ambiguous_addresses(value):
    assert safe_source_url(value) is None


@pytest.mark.parametrize("value", ["https://example.test/source", "http://example.test:8080/?a=1&b=2",
                                   "HTTPS://example.test/source"])
def test_source_links_preserve_literal_http_addresses(value):
    assert safe_source_url(value) == value


def test_escaping_provenance_links_and_link_limits(timeline_store):
    _, con = timeline_store
    hostile = '</summary><img src=x onerror="alert(1)">'
    tournament(con, name=hostile, season=hostile)
    document(con, title=hostile, payload={"season_year": hostile, "archive_note": hostile})
    match(con, doc_id=1, day="2017-01-01", precision="exact", source=hostile, raw=hostile, ref=hostile)
    for index in range(8):
        con.execute("insert into match_links(match_id,kind,url) values (1,'api',?)",
                    (f'https://example.test/{index}?q="<script>"&a=1',))
    con.execute("insert into match_links(match_id,kind,url) values (1,'api','javascript:alert(1)')")
    data = dataset(timeline_store)
    assert data["stats"]["rejected_links"] == 1
    html = build_html(data)
    assert hostile not in html
    assert "<img" not in html and "<script" not in html
    assert "&lt;/summary&gt;&lt;img" in html
    assert "javascript:" not in html
    assert "?q=&quot;&lt;script&gt;&quot;&amp;a=1" in html
    assert "Показано 6 из 8 сохранённых адресов" in html


def test_standings_are_separate_source_facts_and_do_not_create_dates_or_matches(timeline_store):
    _, con = timeline_store
    tournament(con)
    con.execute("insert into standings(tournament_id,stage,source,source_ref,source_url,source_hash) "
                "values (1,'Таблица','acme_basketball','итоги','https://example.test/table','hash')")
    data = dataset(timeline_store)
    assert event(data)["coverage"]["rows"] == 0
    assert event(data)["date"]["precision"] == "unknown"
    assert event(data)["links"] == ["https://example.test/table"]
    assert "standings#1" in build_html(data)


def test_pending_imports_are_not_events_or_guessed_tournament_links(timeline_store):
    _, con = timeline_store
    tournament(con)
    match(con)
    con.executemany("insert into incoming(batch,source,payload,verdict,matched_match_id) values ('batch','vk','{}',?,?)",
                    [("conflict", 1), ("unreviewed", None), ("same", 1), ("rejected", None)])
    data = dataset(timeline_store)
    assert data["stats"]["pending_imports"] == 2
    assert data["stats"]["unassigned_imports"] == 1
    assert data["stats"]["types"] == {"tournament": 1}
    assert "Связанных неразобранных записей импорта: 1" in build_html(data)


class Structure(HTMLParser):
    """Собрать только адресуемые узлы и связи доступности, без браузера и сети."""
    def __init__(self):
        super().__init__()
        self.ids, self.anchors, self.labels, self.tags = [], [], [], []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        self.tags.append(tag)
        if "id" in attrs:
            self.ids.append(attrs["id"])
        if tag == "a" and attrs.get("href", "").startswith("#"):
            self.anchors.append(attrs["href"][1:])
        if "aria-labelledby" in attrs:
            self.labels.extend(attrs["aria-labelledby"].split())


def test_static_navigation_has_unique_targets_and_accessible_structure(timeline_store):
    _, con = timeline_store
    tournament(con, name="Одинаковое имя", season="Season 1")
    tournament(con, 2, name="Одинаковое имя", season="Season 2", year=2018)
    match(con, day="2017-12-31", precision="exact")
    html = build_html(dataset(timeline_store))
    parsed = Structure()
    parsed.feed(html)
    assert len(parsed.ids) == len(set(parsed.ids))
    assert set(parsed.anchors + parsed.labels) <= set(parsed.ids)
    assert parsed.tags.count("h1") == 1
    assert "main" in parsed.tags
    # Три события и отдельная раскрываемая справка к ленте.
    assert '<summary id="archive-key-title">Как читать эту ленту</summary>' in html
    # Общесайтовое меню тоже использует details, но не относится к данным хронологии.
    content = Structure()
    content.feed(html[html.index("<main "):html.index("</main>")])
    assert content.tags.count("details") == content.tags.count("summary") == 4
    assert parsed.tags.count("details") == parsed.tags.count("summary") == 5
    assert '<html lang="ru">' in html
    assert 'class="skip-link" href="#main"' in html
    assert 'tabindex="-1"' in html
    assert "<script" not in html


def test_output_and_assets_contract_is_deterministic_and_leaves_db_unchanged(timeline_store, tmp_path):
    path, con = timeline_store
    tournament(con)
    match(con, day="2017-01-01", precision="exact")
    con.commit()
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    output = tmp_path / "страницы" / "timeline.html"
    assets = tmp_path / "общие ассеты"
    result = build_page(path, output, assets)
    first = output.read_bytes()
    second = build_page(path, output, assets)
    assert output.read_bytes() == first
    assert result == second
    assert result["output"] == output.resolve()
    assert result["assets"] == [assets.resolve() / "timeline.css"]
    assert ASSETS == ("timeline.css",)
    assert (assets / "timeline.css").read_bytes() == (ROOT / "timeline.css").read_bytes()
    assert "../%D0%BE%D0%B1%D1%89%D0%B8%D0%B5%20" in first.decode("utf-8")
    assert str(path) not in first.decode("utf-8")
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before
    assert sorted(item.name for item in output.parent.iterdir()) == ["site-data", "timeline.html"]


def test_large_timeline_keeps_every_old_fragment_and_evidence_without_javascript(timeline_store, tmp_path):
    path, con = timeline_store
    for identity in range(1, 34):
        tournament(con, identity, name=f"Турнир {identity}", year=2019 if identity % 2 else None)
    con.commit()
    root = tmp_path / "output"
    output = root / "timeline.html"
    build_page(path, output)
    index = output.read_text(encoding="utf-8")
    pages = list((root / "site-data").glob("timeline-*.html"))
    assert len(pages) == 2 and "Запись контейнера:" not in index
    assert "<script" not in index
    for identity in range(1, 34):
        anchor = f"tournament-{identity}"
        assert index.count(f'id="{anchor}"') == 1
        detail, = [page for page in pages if f'href="site-data/{page.name}#{anchor}"' in index]
        full = detail.read_text(encoding="utf-8")
        assert full.count(f'id="{anchor}"') == 1
        assert "Запись контейнера:" in full and "<script" not in full
        assert 'href="../timeline.html#' in full
    before = {p.name: p.read_bytes() for p in pages}
    build_page(path, output)
    assert {p.name: p.read_bytes() for p in (root / "site-data").iterdir()} == before


def test_year_links_canonical_fragments_and_cleanup_survive_data_changes(timeline_store, tmp_path):
    path, con = timeline_store
    tournament(con, year=2019)
    tournament(con, 2, name="Второй турнир", year=2017)
    tournament(con, 3, name="Третий турнир")
    match(con, day="2016-01-03", precision="exact")
    con.commit()
    out = tmp_path / "web" / "timeline.html"
    build_page(path, out)
    data = out.parent / "site-data"
    last_year = data / "timeline-2017.html"
    assert last_year.exists()
    foreign = data / "timeline-1900.html"
    foreign.write_bytes(b"local, not generated")
    marker = data / "other.json"
    marker.write_bytes(b"other publisher")
    # Реальный формат первого (непубличного) прототипа: только проверяемое
    # содержимое своего генератора можно счесть старым файлом, даже при совпадении имени.
    old = ('<!doctype html><html lang="ru"><head><meta charset="utf-8"></head>'
           '<body><main class="timeline-wrap"><a href="../timeline.html#year-2018">← Все годы</a>'
           '</main></body></html>').encode()
    legacy = data / f"timeline-2018-{hashlib.sha256(old).hexdigest()[:20]}.html"
    legacy.write_bytes(old)
    unrelated = data / f"timeline-2023-{hashlib.sha256(b'notes').hexdigest()[:20]}.html"
    unrelated.write_bytes(b"notes")

    # Событие меняет год, другое переходит из единственного старого года в undated.
    con.execute("update tournaments set name='Исправленное имя' where id=1")
    con.execute("update tournaments set year=null where id=2")
    con.commit()
    before = path.read_bytes()
    build_page(path, out)
    assert path.read_bytes() == before
    assert not last_year.exists() and not legacy.exists()
    assert foreign.read_bytes() == b"local, not generated"
    assert marker.read_bytes() == b"other publisher" and unrelated.read_bytes() == b"notes"
    for page in [out, *(data / f"timeline-{year}.html" for year in ("2016", "2019", "undated"))]:
        html = page.read_text(encoding="utf-8")
        canonical = builder.PUBLIC_ORIGIN + "/" + page.relative_to(out.parent).as_posix()
        assert f'<link rel="canonical" href="{canonical}">' in html
        assert f'<meta property="og:url" content="{canonical}">' in html
        assert "<script" not in html
        if os.name == "posix":
            assert stat.S_IMODE(page.stat().st_mode) == 0o644
    index = out.read_text(encoding="utf-8")
    dated = (data / "timeline-2019.html").read_text(encoding="utf-8")
    assert "Исправленное имя" in dated and "Исправленное имя" in index
    archived = (data / "timeline-2016.html").read_text(encoding="utf-8")
    assert 'href="../timeline.html#tournament-1">К записи турнира' in archived
    assert 'href="../timeline.html#tournament-1-records-2016">2016' in dated
    for identity, slug in [("tournament-1", "2019"), ("tournament-2", "undated"),
                            ("tournament-3", "undated"), ("tournament-1-records-2016", "2016")]:
        assert f'id="{identity}"' in index
        name = f"timeline-{slug}.html"
        assert f'href="site-data/{name}#{identity}"' in index
        detail = (data / name).read_text(encoding="utf-8")
        assert f'id="{identity}"' in detail
        assert f'rel="bookmark" href="../timeline.html#{identity}">Постоянная ссылка' in detail


def test_foreign_year_collision_never_overwrites_or_publishes_partial_update(timeline_store, tmp_path):
    path, con = timeline_store
    tournament(con, year=2015)
    con.commit()
    out = tmp_path / "web" / "timeline.html"
    build_page(path, out)
    year = out.parent / "site-data/timeline-2015.html"
    before = out.read_bytes()
    year.write_bytes(b"handmade replacement")
    with pytest.raises(ValueError, match="не принадлежит"):
        build_page(path, out)
    assert year.read_bytes() == b"handmade replacement" and out.read_bytes() == before

    # Даже с сохранённой шапкой генератора ручное исправление нельзя тихо затереть
    # или принять за устаревший файл и удалить, когда весь год пропадёт.
    year.unlink()
    build_page(path, out)
    edited = year.read_bytes() + b"<!-- local annotation -->"
    year.write_bytes(edited)
    with pytest.raises(ValueError, match="не принадлежит"):
        build_page(path, out)
    con.execute("update tournaments set year=null where id=1")
    con.commit()
    build_page(path, out)
    assert year.read_bytes() == edited



@pytest.mark.parametrize("failure", ["second-year", "index", "cleanup"])
def test_failed_second_generation_restores_entire_prior_public_tree(timeline_store, tmp_path, monkeypatch, failure):
    path, con = timeline_store
    tournament(con, year=2015)
    tournament(con, 2, name="Второй турнир", year=2016)
    tournament(con, 3, name="Третий турнир", year=2017)
    tournament(con, 4, name="Четвёртый турнир")
    con.commit()
    out = tmp_path / "web" / "timeline.html"
    build_page(path, out)
    def snapshot():
        return {p.relative_to(out.parent): (p.read_bytes(), stat.S_IMODE(p.stat().st_mode))
                for p in out.parent.rglob("*") if p.is_file()}
    before = snapshot()
    con.execute("update tournaments set name='Изменённый' where id=1")
    con.execute("update tournaments set year=2019 where id in (2,3)")
    con.commit()
    original_replace, original_unlink = os.replace, Path.unlink

    def replace(src, dest):
        if (failure == "index" and dest == out or
                failure == "second-year" and Path(dest).name == "timeline-2019.html"):
            raise OSError("test I/O")
        original_replace(src, dest)

    def unlink(self, *args, **kwargs):
        if failure == "cleanup" and self.name == "timeline-2017.html":
            raise OSError("test I/O")
        return original_unlink(self, *args, **kwargs)

    monkeypatch.setattr(os, "replace", replace)
    monkeypatch.setattr(Path, "unlink", unlink)
    with pytest.raises(OSError, match="test I/O"):
        build_page(path, out)
    assert snapshot() == before


def test_richer_snapshot_rebuild_is_byte_identical_after_copy(timeline_store, tmp_path):
    path, con = timeline_store
    tournament(con, 2, name="Бета", year=2020)
    tournament(con, 1, name="Альфа")
    document(con, 2, payload={"season_year": "2018", "year": "2019"})
    document(con, 1, payload={"season_year": "2016"})
    match(con, 9, tournament_id=2, day="2020-02-29", precision="exact", source="vk_wiki")
    match(con, 4, tournament_id=1, doc_id=2, day="2017-06-01", precision="exact", source="manual")
    match(con, 3, tournament_id=1, doc_id=2, day="2016-05-01", precision="exact", source="vk_wiki")
    for url in ("https://example.test/z", "https://example.test/a", "https://example.test/z"):
        con.execute("insert into match_links(match_id,kind,url) values (9,'wiki',?)", (url,))
    con.commit()
    copy = tmp_path / "тот же срез.db"
    shutil.copyfile(path, copy)
    first = build_timeline(path)
    second = build_timeline(copy)
    assert first == second
    left = build_page(path, tmp_path / "left" / "timeline.html")
    right = build_page(copy, tmp_path / "right" / "timeline.html")
    assert left["stats"] == right["stats"]
    assert left["output"].read_bytes() == right["output"].read_bytes()
    assert left["assets"][0].read_bytes() == right["assets"][0].read_bytes()
    assert not list(tmp_path.rglob(".nst-timeline-*"))


@pytest.mark.parametrize("target", ["html", "css", "parent", "assets", "dangling", "dotdot"])
def test_output_rejects_symlinks_before_resolve_and_any_writes(timeline_store, tmp_path, target):
    path, _ = timeline_store
    protected = tmp_path / "protected"
    protected.mkdir()
    marker = protected / "original.html"
    marker.write_bytes(b"do not change")
    output = tmp_path / "site" / "timeline.html"
    assets = tmp_path / "styles"
    link = tmp_path / "link"
    destination = marker
    is_directory = False
    if target == "html":
        output = link.with_suffix(".html")
        link = output
    elif target == "css":
        assets.mkdir()
        link = assets / "timeline.css"
    elif target in {"parent", "dotdot"}:
        destination, is_directory = protected, True
        output = link / "sub" / "timeline.html" if target == "parent" else link / ".." / "timeline.html"
    elif target == "assets":
        destination, is_directory = protected, True
        assets = link / "sub"
    elif target == "dangling":
        destination = protected / "missing.html"
        output = link.with_suffix(".html")
        link = output
    try:
        link.symlink_to(destination, target_is_directory=is_directory)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"ОС не разрешила создание тестовой symlink: {exc}")
    before = path.read_bytes()
    with pytest.raises(ValueError, match="ссылку/junction/reparse"):
        build_page(path, output, assets)
    assert path.read_bytes() == before
    assert marker.read_bytes() == b"do not change"
    assert sorted(item.name for item in protected.iterdir()) == ["original.html"]
    assert not (tmp_path / "site").exists()
    assert not list(tmp_path.rglob(".nst-timeline-*"))


@pytest.mark.parametrize("target", ["html", "css", "parent", "assets", "dangling", "dotdot"])
def test_symlink_lstat_branch_is_covered_without_os_privileges(timeline_store, tmp_path, monkeypatch, target):
    path, _ = timeline_store
    link = tmp_path / "link"
    output = tmp_path / "site" / "timeline.html"
    assets = tmp_path / "styles"
    if target in {"html", "dangling"}:
        link = output
    elif target == "css":
        link = assets / "timeline.css"
    elif target == "assets":
        assets = link / "nested"
    else:
        output = link / "nested" / "timeline.html" if target == "parent" else link / ".." / "timeline.html"
    original = Path.lstat

    def symlink_stat(item, *args, **kwargs):
        if item == link:
            return SimpleNamespace(st_mode=stat.S_IFLNK)
        return original(item, *args, **kwargs)

    monkeypatch.setattr(Path, "lstat", symlink_stat)
    with pytest.raises(ValueError, match="ссылку/junction/reparse"):
        build_page(path, output, assets)
    assert not (tmp_path / "site").exists()
    assert not assets.exists()


@pytest.mark.parametrize("reparse", [False, True])
def test_output_rejects_junction_and_older_python_reparse_attributes(timeline_store, tmp_path, monkeypatch, reparse):
    path, _ = timeline_store
    parent = tmp_path / "junction"
    parent.mkdir()
    output = parent / "nested" / "timeline.html"
    if reparse:
        original = Path.lstat

        def reparse_stat(item, *args, **kwargs):
            info = original(item, *args, **kwargs)
            if item == parent:
                return SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=0x400)
            return info

        monkeypatch.setattr(Path, "lstat", reparse_stat)
    else:
        monkeypatch.setattr(Path, "is_junction", lambda item: item == parent, raising=False)
    with pytest.raises(ValueError, match="ссылку/junction/reparse"):
        build_page(path, output)
    assert list(parent.iterdir()) == []


@pytest.mark.skipif(os.name != "nt", reason="Настоящая junction существует только в Windows")
@pytest.mark.parametrize("target", ["parent", "assets"])
def test_output_rejects_real_windows_junction(timeline_store, tmp_path, target):
    import _winapi

    path, _ = timeline_store
    protected = tmp_path / "protected"
    protected.mkdir()
    link = tmp_path / "junction"
    _winapi.CreateJunction(str(protected), str(link))
    try:
        with pytest.raises(ValueError, match="ссылку/junction/reparse"):
            if target == "parent":
                build_page(path, link / "timeline.html")
            else:
                build_page(path, tmp_path / "site" / "timeline.html", link / "nested")
        assert list(protected.iterdir()) == []
    finally:
        link.rmdir()


@pytest.mark.parametrize("target", ["html", "css", "css_source", "html_source", "output_css_alias",
                                   "db_wal", "template"])
def test_output_rejects_hardlinks_to_db_assets_and_each_other(timeline_store, tmp_path, target):
    path, _ = timeline_store
    output = tmp_path / "site" / "timeline.html"
    assets = tmp_path / "styles"
    output.parent.mkdir()
    assets.mkdir()
    protected = path
    alias = output
    if target in {"css", "css_source"}:
        alias = assets / "timeline.css"
    if target in {"css_source", "html_source"}:
        protected = ROOT / "timeline.css"
    if target == "template":
        protected = ROOT / "templates" / "timeline_page.html"
    if target == "db_wal":
        protected = Path(str(path) + "-wal")
        protected.write_bytes(b"protected sidecar")
    if target == "output_css_alias":
        protected = assets / "timeline.css"
        protected.write_bytes(b"existing css")
    try:
        os.link(protected, alias)
    except OSError as exc:
        pytest.skip(f"ОС не разрешила создание тестовой hardlink: {exc}")
    before = protected.read_bytes()
    with pytest.raises(ValueError, match="совпадает|один путь"):
        build_page(path, output, assets)
    assert protected.read_bytes() == before
    assert alias.read_bytes() == before
    assert not list(tmp_path.rglob(".nst-timeline-*"))


@pytest.mark.parametrize("target", ["db", "css_db", "css_source", "template", "assets_file",
                                   "output_directory", "output_parent_of_assets", "source_css_hardlink"])
def test_conflicting_paths_fail_preflight_without_partial_output(timeline_store, tmp_path, monkeypatch, target):
    path, con = timeline_store
    con.close()
    output = tmp_path / "site" / "timeline.html"
    assets = tmp_path / "styles"
    source_root = tmp_path / "source"
    (source_root / "templates").mkdir(parents=True)
    css_source = source_root / "timeline.css"
    css_source.write_bytes(b"source css")
    template_source = source_root / "templates" / "timeline_page.html"
    template_source.write_bytes(b"source template")
    monkeypatch.setattr(builder, "ROOT", source_root)
    if target == "db":
        renamed = tmp_path / "source.html"
        path.rename(renamed)
        path, output = renamed, renamed
    elif target == "css_db":
        renamed = tmp_path / "timeline.css"
        path.rename(renamed)
        path, assets = renamed, tmp_path
    elif target == "css_source":
        # Расширение HTML не отменяет проверки личности исходного CSS.
        output = source_root / "css-source.html"
        os.link(css_source, output)
    elif target == "template":
        output = template_source
    elif target == "assets_file":
        assets.write_bytes(b"not a directory")
    elif target == "output_directory":
        output.mkdir(parents=True)
    elif target == "output_parent_of_assets":
        assets = output / "assets"
    elif target == "source_css_hardlink":
        # Исходный CSS допустим без копирования, но не если это сама SQLite.
        css_source.unlink()
        os.link(path, css_source)
        assets = source_root
    before = path.read_bytes()
    before_css = css_source.read_bytes()
    before_template = template_source.read_bytes()
    with pytest.raises(ValueError):
        build_page(path, output, assets)
    assert path.read_bytes() == before
    assert css_source.read_bytes() == before_css
    assert template_source.read_bytes() == before_template
    assert not list(tmp_path.rglob(".nst-timeline-*"))
    if target not in {"output_directory", "css_source", "template", "db"}:
        assert not output.exists()


@pytest.mark.skipif(os.name != "nt", reason="Альтернативные потоки существуют только в Windows")
def test_output_rejects_ntfs_stream_names_before_writing(timeline_store, tmp_path):
    path, _ = timeline_store
    before = path.read_bytes()
    with pytest.raises(ValueError, match="поток NTFS"):
        build_page(path, tmp_path / "timeline.sqlite:stream.html")
    assert path.read_bytes() == before
    assert not (tmp_path / "timeline.css").exists()


def test_inplace_css_is_reused_without_touching_source_asset(timeline_store, tmp_path, monkeypatch):
    path, _ = timeline_store
    root = tmp_path / "source"
    root.mkdir()
    css = root / "timeline.css"
    css.write_bytes((ROOT / "timeline.css").read_bytes())
    before = css.stat()
    monkeypatch.setattr(builder, "ROOT", root)
    result = build_page(path, root / "timeline.html")
    assert result["assets"] == [css]
    after = css.stat()
    assert (after.st_ino, after.st_mtime_ns) == (before.st_ino, before.st_mtime_ns)


def test_paths_are_rechecked_after_dataset_build_before_any_output(timeline_store, tmp_path, monkeypatch):
    path, _ = timeline_store
    assets = tmp_path / "assets"
    assets.mkdir()
    protected = assets / "timeline.css"
    original = builder.build_timeline

    def changing_snapshot(db_path):
        result = original(db_path)
        os.link(path, protected)
        return result

    monkeypatch.setattr(builder, "build_timeline", changing_snapshot)
    before = path.read_bytes()
    output = tmp_path / "site" / "timeline.html"
    with pytest.raises(ValueError, match="совпадает"):
        build_page(path, output, assets)
    assert not output.parent.exists()
    assert protected.read_bytes() == path.read_bytes() == before


def test_atomic_file_failure_preserves_existing_html_and_cleans_own_temp(timeline_store, tmp_path, monkeypatch):
    path, _ = timeline_store
    output = tmp_path / "timeline.html"
    output.write_bytes(b"old html")
    original = os.replace

    def broken_replace(source, target):
        if Path(target) == output:
            raise OSError("Имитация сбоя записи HTML")
        return original(source, target)

    monkeypatch.setattr(os, "replace", broken_replace)
    with pytest.raises(OSError, match="Имитация"):
        build_page(path, output)
    assert output.read_bytes() == b"old html"
    assert not list(tmp_path.rglob(".nst-timeline-*"))


def test_cli_requires_explicit_output_and_accepts_temp_asset_destination(timeline_store, tmp_path, capsys):
    with pytest.raises(SystemExit) as missing:
        main([])
    assert missing.value.code == 2
    path, _ = timeline_store
    result = main(["--db", str(path), "--output", str(tmp_path / "site" / "timeline.html"),
                   "--assets", str(tmp_path / "assets")])
    assert result["output"].exists()
    assert "турниров: 0" in capsys.readouterr().out
    with pytest.raises(ValueError, match="HTML"):
        build_page(path, tmp_path / "not-html.db")


def test_css_is_local_responsive_and_respects_keyboard_and_reduced_motion():
    css = (ROOT / "timeline.css").read_text(encoding="utf-8")
    assert ":focus-visible" in css
    assert "prefers-reduced-motion: reduce" in css
    assert "@media (max-width:" in css
    assert "@import" not in css and "url(" not in css


def test_cli_subprocess_preserves_snapshot_and_builds_html_css(timeline_store, tmp_path):
    path, writer = timeline_store
    tournament(writer, year=2017)
    writer.commit()
    before = path.read_bytes(), path.stat().st_mtime_ns
    output = tmp_path / "готовая хронология" / "timeline.html"
    assets = tmp_path / "общие ассеты"
    process = subprocess.run([
        sys.executable, "-B", "-X", "utf8", str(ROOT / "build_timeline_page.py"),
        "--db", str(path), "--output", str(output), "--assets", str(assets),
    ], check=False, capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert process.returncode == 0, process.stdout + process.stderr
    assert "турниров: 1" in process.stdout
    assert '<time datetime="2017">2017</time>' in output.read_text(encoding="utf-8")
    assert (assets / "timeline.css").read_bytes() == (ROOT / "timeline.css").read_bytes()
    assert before == (path.read_bytes(), path.stat().st_mtime_ns)

"""Независимая приёмка SQLite-читателей на собственных синтетических источниках.

Продукт и авторские тесты не меняются. Запускать только через tests/run_offline.py.
"""

import hashlib
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import pytest

from db import store
from portal import site_search, timeline

ROOT = Path(__file__).resolve().parents[1]
READERS = ("search", "timeline")
OPENERS = ("store", *READERS)


def _open(kind, path):
    """Выбирать реальную точку входа, не подменяя её реализацию."""
    if kind == "store":
        return closing(store.connect_sqlite_readonly(path))
    if kind == "search":
        return site_search.read_only_database(path)
    return timeline.open_readonly(path)


def _fingerprints(*paths):
    return {
        path.name: {
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "size": path.stat().st_size,
            "mtime_ns": path.stat().st_mtime_ns,
        }
        for path in paths
    }


def _assert_closed(con):
    """Проверять настоящий handle, а не флаг тестового двойника."""
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        sqlite3.Connection.execute(con, "select 1")


@pytest.fixture
def independent_sources(tmp_path):
    """Каноническая DDL и несколько своих записей, без рабочей БД и авторских fixture."""
    directory = tmp_path / "каталог с пробелом # %25"
    directory.mkdir()
    db = directory / "архив #%3F%20%25 &mode=rw.db"
    quotes = directory / "цитаты #%.json"
    with closing(sqlite3.connect(db)) as con:
        con.executescript((ROOT / "db" / "schema.sql").read_text(encoding="utf-8"))
        con.execute("insert into disciplines(id,slug,name) values (1,'soccer','Футбол')")
        con.execute("insert into players(id,slug,nick,kind) values (1,'reader','Старый ник','player')")
        con.execute("insert into tournaments(id,discipline_id,season,kind,name,year) "
                    "values (1,1,'Season 1','league','Старый турнир',2017)")
        con.execute("insert into stages(id,tournament_id,name,order_index) values (1,1,'Этап',0)")
        con.execute("insert into matches(id,tournament_id,stage_id,source,status,played_on,date_precision) "
                    "values (1,1,1,'manual','played','2017-01-02','exact')")
        con.commit()
    quotes.write_text("[]\n", encoding="utf-8")
    return db, quotes


@pytest.mark.parametrize("kind", OPENERS)
def test_exact_uri_driver_origin_and_no_environment_fallback(independent_sources, monkeypatch, kind):
    db, _ = independent_sources
    real_connect = sqlite3.connect
    calls = []

    def guarded_connect(database, **kwargs):
        caller = sys._getframe(1)
        assert caller.f_globals["__name__"] == "db.store"
        assert caller.f_code.co_name == "connect_sqlite_readonly"
        uri = str(database)
        assert uri == db.resolve().as_uri() + "?mode=ro"
        assert kwargs == {"uri": True}
        assert all(token in uri for token in ("%D0", "%20", "%23", "%25", "%253F", "%2520", "%2525"))
        calls.append(uri)
        return real_connect(database, **kwargs)

    def forbidden(*args, **kwargs):
        pytest.fail("Локальный читатель выбрал общий writable/hosted или загрузчик окружения")

    import portal.env_file as env

    monkeypatch.setattr(store.sqlite3, "connect", guarded_connect)
    monkeypatch.setattr(store, "connect", forbidden)
    monkeypatch.setattr(env, "load", forbidden)
    monkeypatch.setattr(env, "secret", forbidden)
    monkeypatch.setenv("NST_POSTGRES_URL", "postgresql://synthetic.invalid/review")
    monkeypatch.setenv("DATABASE_URL", "postgresql://synthetic.invalid/review")
    monkeypatch.setenv("NST_DB_PATH", str(db.parent / "не тот файл.db"))
    with _open(kind, str(db)) as con:
        assert Path(con.execute("pragma database_list").fetchone()[2]) == db.resolve()
        assert con.execute("select nick from players").fetchone()[0] == "Старый ник"
        assert con.execute("select fold(?)", ("  ЁЖ  И\tЯ  ",)).fetchone()[0] == "ёж и я"
    assert len(calls) == 1


@pytest.mark.parametrize("kind", OPENERS)
@pytest.mark.parametrize("nested", (False, True), ids=("missing-file", "missing-parent"))
def test_missing_database_raises_filenotfound_before_driver(tmp_path, monkeypatch, kind, nested):
    target = tmp_path / "нет # %3F.db"
    if nested:
        target = tmp_path / "несуществующий каталог" / target.name

    def forbidden(*args, **kwargs):
        pytest.fail("Несуществующая база дошла до драйвера")

    monkeypatch.setattr(store.sqlite3, "connect", forbidden)
    with pytest.raises(FileNotFoundError) as error, _open(kind, target):
        pytest.fail("Несуществующий источник был открыт")
    assert type(error.value) is FileNotFoundError
    assert not target.exists()
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("kind", OPENERS)
def test_directory_is_rejected_before_driver(tmp_path, monkeypatch, kind):
    def forbidden(*args, **kwargs):
        pytest.fail("Каталог дошёл до SQLite-драйвера")

    monkeypatch.setattr(store.sqlite3, "connect", forbidden)
    with pytest.raises(ValueError, match="файлом"), _open(kind, tmp_path):
        pytest.fail("Каталог принят за базу")


@pytest.mark.parametrize("address", ("postgresql://synthetic.invalid/review", "postgres://synthetic.invalid/review"))
def test_store_rejects_hosted_address_before_driver(monkeypatch, address):
    def forbidden(*args, **kwargs):
        pytest.fail("Hosted-адрес дошёл до SQLite-драйвера")

    monkeypatch.setattr(store.sqlite3, "connect", forbidden)
    with pytest.raises(ValueError, match="локальный файл"):
        store.connect_sqlite_readonly(address)


@pytest.mark.parametrize("kind", OPENERS)
def test_readonly_is_physical_and_normal_exit_closes_handle(independent_sources, kind):
    db, quotes = independent_sources
    before = _fingerprints(db, quotes)
    entries = sorted(path.name for path in db.parent.iterdir())
    with _open(kind, db) as con:
        assert con.execute("pragma query_only").fetchone()[0] == 1
        if kind in READERS:
            assert con.in_transaction
            assert con.row_factory is sqlite3.Row
        con.execute("pragma query_only=off")
        for sql in ("update players set nick='Нельзя'", "create table forbidden(value)"):
            with pytest.raises(sqlite3.OperationalError) as error:
                con.execute(sql)
            assert error.value.sqlite_errorcode == sqlite3.SQLITE_READONLY
    _assert_closed(con)
    assert _fingerprints(db, quotes) == before
    assert sorted(path.name for path in db.parent.iterdir()) == entries


@pytest.mark.parametrize("kind", READERS)
def test_sql_error_in_body_closes_actual_connection(independent_sources, kind):
    db, quotes = independent_sources
    before = _fingerprints(db, quotes)
    with pytest.raises(sqlite3.OperationalError, match="no such table"), _open(kind, db) as con:
        con.execute("select * from absent_review_table")
    _assert_closed(con)
    assert _fingerprints(db, quotes) == before


@pytest.mark.parametrize("kind", READERS)
@pytest.mark.parametrize("stage", ("row_factory", "reader_pragma", "begin"))
def test_reader_initialization_failure_closes_actual_connection(independent_sources, monkeypatch, kind, stage):
    db, quotes = independent_sources
    before = _fingerprints(db, quotes)
    real_connect = sqlite3.connect
    opened = []

    class InterruptedConnection(sqlite3.Connection):
        """Реальное соединение: сбой только после успешного возврата общего helper."""

        pragma_count = 0

        def __setattr__(self, name, value):
            if stage == "row_factory" and name == "row_factory":
                raise RuntimeError("Независимый отказ настройки читателя")
            super().__setattr__(name, value)

        def execute(self, sql, parameters=()):
            normalized = "".join(sql.lower().split())
            if normalized.startswith("pragmaquery_only="):
                self.pragma_count += 1
                if stage == "reader_pragma" and self.pragma_count == 2:
                    raise RuntimeError("Независимый отказ настройки читателя")
            if stage == "begin" and normalized == "begin":
                raise RuntimeError("Независимый отказ настройки читателя")
            return super().execute(sql, parameters)

    def tracked_connect(database, **kwargs):
        con = real_connect(database, factory=InterruptedConnection, **kwargs)
        opened.append(con)
        return con

    monkeypatch.setattr(store.sqlite3, "connect", tracked_connect)
    try:
        with pytest.raises(RuntimeError, match="отказ настройки читателя"), _open(kind, db):
            pytest.fail("Тело читателя исполнилось после сбоя настройки")
        assert len(opened) == 1
        _assert_closed(opened[0])
        assert _fingerprints(db, quotes) == before
    finally:
        for con in opened:
            con.close()


@pytest.mark.parametrize("kind", OPENERS)
@pytest.mark.parametrize("stage", ("create_function", "helper_pragma"))
def test_helper_initialization_failure_closes_actual_connection(independent_sources, monkeypatch, kind, stage):
    """Helper обязан закрыть собственный handle, если он ещё не вернулся читателю."""
    db, quotes = independent_sources
    before = _fingerprints(db, quotes)
    real_connect = sqlite3.connect
    opened = []

    class InterruptedConnection(sqlite3.Connection):
        """Воспроизводимый отказ настройки на настоящем SQLite handle."""

        def create_function(self, *args, **kwargs):
            if stage == "create_function":
                raise sqlite3.NotSupportedError("Независимый отказ регистрации fold")
            return super().create_function(*args, **kwargs)

        def execute(self, sql, parameters=()):
            if stage == "helper_pragma" and "".join(sql.lower().split()).startswith("pragmaquery_only="):
                raise sqlite3.OperationalError("Независимый отказ PRAGMA helper")
            return super().execute(sql, parameters)

    def tracked_connect(database, **kwargs):
        con = real_connect(database, factory=InterruptedConnection, **kwargs)
        opened.append(con)
        return con

    monkeypatch.setattr(store.sqlite3, "connect", tracked_connect)
    try:
        with pytest.raises(sqlite3.Error, match="Независимый отказ"), _open(kind, db):
            pytest.fail("Читатель получил соединение после сбоя helper")
        assert len(opened) == 1
        _assert_closed(opened[0])
    finally:
        for con in opened:
            con.close()
        assert _fingerprints(db, quotes) == before


def _build(kind, db, quotes):
    return site_search.build_index(db, quotes) if kind == "search" else timeline.build_timeline(db)


@pytest.mark.parametrize("kind", READERS)
def test_public_build_api_uses_one_wal_snapshot(independent_sources, monkeypatch, kind):
    """Коммит writer между SELECT не должен смешивать две версии публичного результата."""
    db, quotes = independent_sources
    real_connect = sqlite3.connect
    committed = False

    with closing(real_connect(db)) as writer:
        assert writer.execute("pragma journal_mode=wal").fetchone()[0] == "wal"
        writer.execute("pragma wal_autocheckpoint=0")

        class ConcurrentConnection(sqlite3.Connection):
            """После первого SELECT коммитит другую версию данных через внешний writer."""

            def execute(self, sql, parameters=()):
                nonlocal committed
                cursor = super().execute(sql, parameters)
                if not committed and sql.lstrip().lower().startswith("select"):
                    assert self.in_transaction
                    writer.execute("update players set nick='Новый ник'")
                    writer.execute("update tournaments set name='Новый турнир', year=2018")
                    writer.execute("update matches set played_on='2018-03-04'")
                    writer.commit()
                    committed = True
                return cursor

        def tracked_connect(database, **kwargs):
            return real_connect(database, factory=ConcurrentConnection, **kwargs)

        monkeypatch.setattr(store.sqlite3, "connect", tracked_connect)
        first = _build(kind, db, quotes)
        assert committed
        second = _build(kind, db, quotes)

    if kind == "search":
        first_titles = {item["id"]: item["title"] for item in first["items"]}
        second_titles = {item["id"]: item["title"] for item in second["items"]}
        assert first_titles == {"player:1": "Старый ник", "tournament:1": "Старый турнир"}
        assert second_titles == {"player:1": "Новый ник", "tournament:1": "Новый турнир"}
    else:
        first_events = {item["id"]: item for item in first["events"]}
        second_events = {item["id"]: item for item in second["events"]}
        assert first_events["tournament-1"]["date"]["start"] == "2017"
        assert first_events["tournament-1-records-2017"]["date"]["start"] == "2017-01-02"
        assert second_events["tournament-1"]["date"]["start"] == "2018"
        assert second_events["tournament-1-records-2018"]["date"]["start"] == "2018-03-04"


@pytest.mark.parametrize("kind", READERS)
def test_public_build_is_deterministic_and_preserves_sources(independent_sources, tmp_path, kind):
    db, quotes = independent_sources
    before = _fingerprints(db, quotes)
    entries = sorted(path.name for path in db.parent.iterdir())
    first = _build(kind, db, quotes)
    second = _build(kind, db, quotes)
    assert first == second
    after = _fingerprints(db, quotes)
    assert after == before
    assert sorted(path.name for path in db.parent.iterdir()) == entries
    evidence = {"kind": kind, "db": str(db), "quotes": str(quotes), "before": before, "after": after}
    (tmp_path / "source-integrity.json").write_text(
        json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    )


def _probe_helper_without_collection(directory):
    """Повторить тот же fault injection под новым guard, не вызывая сломанную общую fixture."""
    directory = Path(directory).resolve()
    review = ROOT / "scratch" / "orchestration-20261209" / "search-review"
    if not directory.is_relative_to(review):
        raise ValueError("Проба разрешена только внутри своего review-каталога")
    directory.mkdir(parents=True, exist_ok=False)
    sources = independent_sources.__wrapped__(directory)
    before = _fingerprints(*sources)
    results = []
    for stage in ("create_function", "helper_pragma"):
        for kind in OPENERS:
            with pytest.MonkeyPatch.context() as monkeypatch:
                try:
                    test_helper_initialization_failure_closes_actual_connection(sources, monkeypatch, kind, stage)
                except pytest.fail.Exception as error:
                    if "DID NOT RAISE ProgrammingError" not in str(error):
                        raise
                    results.append({"kind": kind, "stage": stage, "unclosed_handle": True, "error": str(error)})
                else:
                    results.append({"kind": kind, "stage": stage, "unclosed_handle": False})
    after = _fingerprints(*sources)
    assert before == after
    result = {"results": results, "source_before": before, "source_after": after,
              "python": sys.version, "sqlite": sqlite3.sqlite_version}
    (directory / "probe.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=True, indent=2))
    return int(any(item["unclosed_handle"] for item in results))


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "--probe-helper":
        raise SystemExit("Нужны --probe-helper и новый каталог внутри search-review")
    raise SystemExit(_probe_helper_without_collection(sys.argv[2]))

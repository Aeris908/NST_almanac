"""Атомарность матчевого API: реальные гонки SQLite, отказы и офлайн-контракт PG-адаптера."""

import re
import sqlite3
import threading
from collections import namedtuple
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest

from db import api, edit, pg, store, transactions, validate


@pytest.fixture
def atomic_db(tmp_path):
    """Маленькая самостоятельная база: рабочая data/nst.db не читается и не меняется."""
    path = tmp_path / "atomic.db"
    with closing(store.connect(path)) as con:
        con.executescript((api.ROOT / "db" / "schema.sql").read_text(encoding="utf-8"))
        con.execute("insert into disciplines(id,slug,name) values (1,'soccer','Футбол')")
        con.execute("insert into tournaments(id,discipline_id,season,kind,name) "
                    "values (1,1,'Season 9','league','Season 9 лига')")
        con.execute("insert into stages(id,tournament_id,name,order_index) values (1,1,'Группа',0)")
        con.execute("insert into tournament_docs(kind,doc_key,title,payload,match_field,match_keys) "
                    "values ('team','atomic_team','Атомарный турнир',"
                    "'{\"season_year\":\"2024\",\"playoff_matches\":[]}', 'playoff_matches','[]')")
        con.execute("insert into tournament_docs(kind,doc_key,title,payload,match_field,match_keys) "
                    "values ('special','atomic_special','Пустой кубок','{\"matches\":[]}','matches','[]')")
        for number, name in enumerate(("Atomic A", "Atomic B", "Atomic C", "Atomic D", "Atomic Spare"), 1):
            con.execute("insert into players(id,slug,nick) values (?,?,?)",
                        (number, f"atomic-{number}", name))
        for mid in (1, 2, 3):
            con.execute("insert into matches(id,tournament_id,stage_id,row_set,source,source_ref,"
                        "duplicate_of,order_in_source,in_rating_pool) values (?,1,1,?,?,?,?,?,1)",
                        (mid, "pool" if mid == 2 else "catalog", "test", f"match-{mid}",
                         1 if mid == 2 else None, mid))
            for index, score in enumerate((3, 1)):
                side = (mid - 1) * 2 + index + 1
                con.execute("insert into match_sides(id,match_id,side_index,outcome,score,label) "
                            "values (?,?,?,?,?,?)", (side, mid, index, "win" if index == 0 else "loss",
                                                   score, "Atomic A" if index == 0 else "Atomic B"))
                con.execute("insert into side_players(id,side_id,player_id) values (?,?,?)",
                            (side, side, index + 1))
        con.execute("insert into match_links(match_id,kind,url) "
                    "values (1,'vk_post','https://example.test/source')")
        for task, batch, mid in ((1, "atomic_review", 1), (2, "team_archive_review", None)):
            con.execute("insert into incoming(id,batch,source,payload,verdict,matched_match_id) "
                        "values (?,?,'test','{}','conflict',?)", (task, batch, mid))
        con.commit()
    return path


def contents(path):
    """Полный снимок, включая id, часы, manual, очередь и журнал: откат должен быть точным."""
    with closing(store.connect(path)) as con:
        return {table: [tuple(row) for row in con.execute(f"select * from {table} order by id")]
                for table in transactions.LOCK_TABLES}


def light_snapshot(path):
    """Быстрый пересчёт для fault injection; настоящую витрину покрывает test_edit_api."""
    with closing(store.connect(path)) as con:
        con.row_factory = sqlite3.Row
        rows = [api.match_row(con, mid) for (mid,) in con.execute("select id from matches order by id")]
        return {"view": {"rows": rows}, "history": {}}


@pytest.fixture(autouse=True)
def fast_snapshot(monkeypatch):
    monkeypatch.setattr(api, "snapshot", light_snapshot)


Column = namedtuple("Column", "name")


class OfflineRawCursor:
    """Двойник курсора psycopg: PgCursor действительно переводит/связывает SQL над SQLite.

    Блокировки и FOR UPDATE здесь только регистрируются. Это проверка интерфейса, не замена
    теста конкурентности на настоящем PostgreSQL и не подключение к серверу.
    """

    def __init__(self, raw):
        self.raw = raw
        self.cursor = raw.sqlite.cursor()

    @property
    def description(self):
        return [Column(column[0]) for column in self.cursor.description] if self.cursor.description else None

    @property
    def rowcount(self):
        return self.cursor.rowcount

    def execute(self, sql, params=None):
        self.raw.statements.append(sql)
        if sql.startswith("LOCK TABLE "):
            assert " IN SHARE ROW EXCLUSIVE MODE" in sql
            if not self.raw.sqlite.in_transaction:
                self.raw.sqlite.execute("BEGIN IMMEDIATE")
            sql, params = "select 1 where 1 = 0", ()
        elif sql.startswith("SET TRANSACTION "):
            assert "REPEATABLE READ READ ONLY" in sql
            sql, params = "BEGIN", ()
        elif "information_schema.columns" in sql:
            columns = self.raw.sqlite.execute(f"pragma table_info({params['p1']})").fetchall()
            sql = " union all ".join("select ? as column_name, ? as data_type" for _ in columns)
            params = [value for row in columns for value in (row[1], row[2].lower())]
        else:
            sql = re.sub(r"%\((\w+)\)s", r":\1", sql)
            sql = sql.replace("lastval()", "last_insert_rowid()").replace(" FOR UPDATE", "")
        self.cursor.execute(sql, params or ())
        return self

    def fetchone(self):
        return self.cursor.fetchone()

    def fetchall(self):
        return self.cursor.fetchall()

    def fetchmany(self, size=None):
        return self.cursor.fetchmany(size) if size is not None else self.cursor.fetchmany()

    def __iter__(self):
        return iter(self.cursor)

    def close(self):
        self.cursor.close()


class OfflineRawConnection:
    """Только временный SQLite-файл; внешний commit/rollback виден тесту через счётчики."""

    def __init__(self, con):
        self.sqlite = con
        # Только форма regexp_replace, которую pg.translate использует для fold().
        self.sqlite.create_function("regexp_replace", 4,
                                    lambda text, pattern, replacement, flags: " ".join(str(text or "").split()))
        self.statements = []
        self.commits = 0
        self.rollbacks = 0

    def cursor(self):
        return OfflineRawCursor(self)

    def commit(self):
        self.commits += 1
        self.sqlite.commit()

    def rollback(self):
        self.rollbacks += 1
        self.sqlite.rollback()

    def close(self):
        self.sqlite.close()


@pytest.fixture(params=("sqlite", "pg-adapter"))
def target(request, atomic_db, monkeypatch):
    """Один API-контракт для SQLite и настоящего PgConnection без сервера/сети."""
    if request.param == "sqlite":
        return atomic_db
    original = store.connect
    url = "postgresql://offline.invalid/atomic-test"

    def connect(path=None):
        if path != url:
            return original(path)
        con = original(atomic_db)
        con.execute("PRAGMA foreign_keys = ON")
        return pg.PgConnection(OfflineRawConnection(con))

    monkeypatch.setattr(store, "connect", connect)
    return url


def new_game():
    """Новая игра затрагивает также контейнер, стадию и ссылки из решения очереди."""
    return {"doc_key": "atomic_team", "sides": ["Atomic A & Atomic B", "Atomic C & Atomic D"],
            "s1": 7, "s2": 2, "tour": "Атомарный тур", "stage": "Новый этап"}


def existing_decision():
    return {"task_id": 1, "match_id": 1, "note": "Проверено по источнику", "outcome": "overtime",
            "stage": "Новый этап", "s1": 7, "s2": 2, "video_url": "https://example.test/video"}


JOURNALED_OPERATIONS = (
    ("set-score", {"match_id": 1, "s1": 7, "s2": 2}),
    ("set-players", {"match_id": 1, "sides": ["Atomic C", "Atomic D"]}),
    ("set-source", {"match_id": 1, "note": "Источник", "links": [["video", "https://example.test/new"]]}),
    ("add-video", {"match_id": 1, "url": "https://example.test/new-video"}),
    ("set-place", {"match_id": 1, "stage": "Новая стадия", "tour": "Новый тур"}),
    ("set-date", {"match_id": 1, "played_on": "2024-06-15"}),
    ("set-phase", {"match_id": 1, "phase": "overtime", "playoff": True}),
    ("set-provenance", {"match_id": 1, "source": "new", "source_ref": "new-key"}),
    ("set-rating", {"match_id": 1, "rated": False}),
    ("rate-scope", {"season": "Season 9", "rated": False}),
    ("void", {"match_id": 1, "reason": "Не играли"}),
    ("unvoid", {"match_id": 1}),
    ("unhide", {"match_id": 2}),
    ("drop-match", {"match_id": 1}),
    ("rename-player", {"player_id": 1, "nick": "Atomic Renamed"}),
    ("merge-player", {"keep_id": 1, "drop_id": 5}),
    ("add-match", {"doc_key": "atomic_team", "sides": ["Atomic New A", "Atomic New B"], "s1": 7, "s2": 2}),
    ("add-tournament", {"doc_key": "atomic_new", "title": "Новый кубок"}),
    ("set-doc", {"doc_key": "atomic_team", "title": "Уточнённый турнир"}),
    ("drop-tournament", {"doc_key": "atomic_special"}),
)


@pytest.mark.parametrize(("operation", "args"), JOURNALED_OPERATIONS)
def test_partial_journal_failure_rolls_back_every_table(target, atomic_db, monkeypatch, operation, args):
    """Отказ после первой реальной записи журнала не оставляет также предварительных INSERT/DELETE."""
    if operation in ("unvoid", "unhide"):
        with closing(store.connect(atomic_db)) as con:
            if operation == "unvoid":
                con.execute("update matches set status='void' where id in (1,2)")
            else:
                con.execute("update matches set hidden_by=1, row_set='catalog' where id=2")
            con.commit()
    before = contents(atomic_db)
    original = edit.journal

    def broken(con, editor, changes, linked, op=""):
        assert changes
        original(con, editor, changes[:1], linked, op)
        raise RuntimeError("Обрыв журнала")

    monkeypatch.setattr(edit, "journal", broken)
    with pytest.raises(RuntimeError, match="Обрыв журнала"):
        api.mutate(operation, args, "tester", persist=True, db_path=target)
    assert contents(atomic_db) == before


def test_roster_rebuild_failure_also_removes_new_players(target, atomic_db, monkeypatch):
    before = contents(atomic_db)
    original = edit.resync_rosters

    def broken(con, mids):
        original(con, mids)
        raise RuntimeError("Обрыв после пересборки составов")

    monkeypatch.setattr(edit, "resync_rosters", broken)
    with pytest.raises(RuntimeError, match="после пересборки"):
        api.mutate("set-players", {"match_id": 1, "sides": ["Atomic New A", "Atomic New B"]},
                   "tester", persist=True, db_path=target)
    assert contents(atomic_db) == before


@pytest.mark.parametrize("operation", ("set-score", "review-existing", "review-task", "undo"))
def test_snapshot_failure_after_nested_commits_rolls_back(target, atomic_db, monkeypatch, operation):
    """Даже явный commit в review/undo не делает изменения видимыми до успешного пересчёта."""
    args = {"match_id": 1, "s1": 7, "s2": 2}
    if operation == "review-existing":
        args = existing_decision()
    elif operation == "review-task":
        args = {"task_id": 2, "decision": "save", "note": "Источник", "games": [new_game()]}
    elif operation == "undo":
        with closing(edit.connect(target)) as con:
            saved = edit.set_score(con, 1, 7, 2, "tester")
        args = {"what": "op:" + saved["op"]}
    before = contents(atomic_db)
    calls = 0

    def broken(path):
        nonlocal calls
        calls += 1
        if calls == 2:
            # На другом соединении не видны ни изменения, ни отметки об undo.
            assert contents(atomic_db) == before
            raise RuntimeError("Обрыв пересчёта")
        return light_snapshot(path)

    monkeypatch.setattr(api, "snapshot", broken)
    with pytest.raises(RuntimeError, match="Обрыв пересчёта"):
        api.mutate(operation, args, "tester", persist=True, db_path=target)
    assert calls == 2
    assert contents(atomic_db) == before


def test_response_failure_before_commit_rolls_back(target, atomic_db, monkeypatch):
    before = contents(atomic_db)

    def broken(*args):
        raise RuntimeError("Обрыв подготовки ответа")

    monkeypatch.setattr(api, "_attach_history", broken)
    with pytest.raises(RuntimeError, match="подготовки ответа"):
        api.mutate("set-score", {"match_id": 1, "s1": 7, "s2": 2}, "tester",
                   persist=True, db_path=target)
    assert contents(atomic_db) == before


@pytest.mark.parametrize("fault", ("journal", "roster", "release"))
def test_grouped_undo_failure_preserves_live_operation(target, atomic_db, monkeypatch, fault):
    with closing(edit.connect(target)) as con:
        saved = edit.set_players(con, 1, ["Atomic C", "Atomic D"], "tester")
    if fault == "journal":
        with closing(store.connect(atomic_db)) as con:
            con.execute(f"create trigger atomic_undo_fault before update of reverted_at on corrections "
                        f"when new.id = {saved['journal'][-2]} begin select raise(ABORT,'Обрыв undo'); end")
            con.commit()
    else:
        name = "resync_rosters" if fault == "roster" else "release_unedited"
        original = getattr(edit, name)

        def broken(*args):
            original(*args)
            raise RuntimeError("Обрыв undo")

        monkeypatch.setattr(edit, name, broken)
    before = contents(atomic_db)
    with pytest.raises((RuntimeError, sqlite3.IntegrityError), match="Обрыв undo"):
        api.mutate("undo", {"what": "op:" + saved["op"]}, "tester", persist=True, db_path=target)
    assert contents(atomic_db) == before


def test_grouped_undo_restores_deleted_rows_on_both_adapters(target, atomic_db):
    """Восстановление exists использует описание SELECT, а не игнорируемый PG-адаптером PRAGMA."""
    before = contents(atomic_db)
    saved = api.mutate("drop-match", {"match_id": 1}, "tester", persist=True, db_path=target)
    back = api.mutate("undo", {"what": "op:" + saved["op"]}, "tester", persist=True, db_path=target)
    assert set(back["reverted"]) == set(saved["journal"])
    after = contents(atomic_db)
    assert {key: value for key, value in after.items() if key != "corrections"} == {
        key: value for key, value in before.items() if key != "corrections"}


def test_api_rate_scope_returns_match_id_and_grouped_undo(target, atomic_db):
    """В ответ API должен попадать id матча, не объект Row, непригодный для следующего SELECT."""
    before = api.revision(target)
    saved = api.mutate("rate-scope", {"season": "Season 9", "rated": False}, "tester",
                       persist=True, expect=before, db_path=target)
    assert saved["persisted"] and saved["journal"] and saved["match"]["id"] == 1
    with closing(store.connect(atomic_db)) as con:
        assert con.execute("select sum(in_rating_pool) from matches").fetchone()[0] == 0
    back = api.mutate("undo", {"what": "op:" + saved["op"]}, "tester", persist=True,
                      expect=saved["revision_after"], db_path=target)
    assert set(back["reverted"]) == set(saved["journal"])
    assert api.revision(target) == before


@pytest.mark.parametrize("text", ("001", "-001", "None", "0", "", "01e2"))
def test_undo_preserves_numeric_looking_text(target, text):
    with closing(edit.connect(target)) as con:
        con.execute("update matches set note=? where id=1", (text,))
        con.commit()
        saved = edit.set_source(con, 1, "tester", note="Уточнено")
        edit.undo(con, "op:" + saved["op"])
        row = con.execute("select note from matches where id=1").fetchone()
        assert row[0] == text
        assert isinstance(row[0], str)


NON_SCORE_WRITES = (
    "update matches set note='Источник' where id=1",
    "update matches set played_on='2024-06-15', date_precision='exact' where id=1",
    "update matches set phase='overtime', is_playoff=1 where id=1",
    "update matches set in_rating_pool=0 where id=1",
    "update matches set source_text='Дословный отчёт', source_ref='new-ref' where id=1",
    "update matches set tour='Новый тур', league='Новая лига' where id=1",
    "update players set nick='Atomic Renamed' where id=1",
    "update match_sides set roster='Atomic C', label='Atomic C' where id=1",
    "update match_sides set outcome='none' where id=1",
    "update side_players set player_id=3 where id=1",
    "update tournament_docs set title='Новое название', payload='{}' where id=1",
    "update match_links set url='https://example.test/revised' where id=1",
    "update incoming set verdict='same', payload='{\"note\":\"Решено\"}' where id=1",
    "insert into player_aliases(alias,player_id) values ('Другой ник',1)",
)


@pytest.mark.parametrize("sql", NON_SCORE_WRITES)
def test_stale_expect_covers_non_score_state(target, atomic_db, sql):
    old = api.revision(target)
    with closing(store.connect(atomic_db)) as con:
        con.execute(sql)
        con.commit()
    assert api.revision(target) != old
    before = contents(atomic_db)
    for operation, args in (("set-score", {"match_id": 1, "s1": 7, "s2": 2}), ("undo", {"what": "last"})):
        with pytest.raises(edit.EditError, match="база изменилась с момента предпросмотра"):
            api.mutate(operation, args, "tester", persist=True, expect=old, db_path=target)
        assert contents(atomic_db) == before


def test_revision_ignores_clocks_and_resynced_seat_ids_but_tracks_live_intent(atomic_db):
    before = api.revision(atomic_db)
    with closing(edit.connect(atomic_db)) as con:
        con.execute("update players set updated_at='2099-01-01 00:00:00'")
        con.execute("update side_players set id=id+100")
        con.commit()
        assert api.revision(atomic_db) == before
        ids = edit.journal(con, "tester", [("matches", 1, "in_rating_pool", 1, 1)], [], "intent")
        con.commit()
        assert api.revision(atomic_db) != before
        con.execute("update corrections set reverted_at='2026-12-08 00:00:00' where id=?", (ids[0],))
        con.commit()
        assert api.revision(atomic_db) == before


def test_low_level_cli_contract_commits_success_and_rolls_back_failure(target, atomic_db):
    before = contents(atomic_db)
    with closing(edit.connect(target)) as con:
        with pytest.raises(edit.EditError, match="дважды"):
            edit.set_players(con, 1, ["Atomic New A & Atomic New A", "Atomic New B"], "tester")
        con.commit()  # следующая команда не должна случайно зафиксировать часть отказавшей правки
        assert contents(atomic_db) == before
        result = edit.set_score(con, 1, 7, 2, "tester")
        with closing(store.connect(atomic_db)) as reader:
            assert reader.execute("select score from match_sides where id=1").fetchone()[0] == 7
            assert reader.execute("select count(*) from corrections where op=?", (result["op"],)).fetchone()[0] \
                == len(result["journal"])


def test_caught_nested_rollback_cannot_commit(atomic_db):
    before = contents(atomic_db)
    with closing(edit.connect(atomic_db)) as con, pytest.raises(transactions.TransactionAborted), \
            transactions.atomic(con) as transaction:
        edit.set_score(transaction, 1, 7, 2, "tester")
        transaction.rollback()
        transaction.commit()
    assert contents(atomic_db) == before


def test_api_has_one_commit_after_all_review_writes(target, atomic_db, monkeypatch):
    roots = []
    original = edit.connect

    class CommitProbe(ConnectionProbe):
        def __init__(self, con):
            self.statements = []
            super().__init__(con, self.statements.append)
            self.commits = 0

        def commit(self):
            self.commits += 1
            self.connection.commit()

    def connect(path=None):
        con = original(path)
        if path == target:
            con = CommitProbe(con)
            roots.append(con)
        return con

    monkeypatch.setattr(edit, "connect", connect)
    saved = api.mutate("review-existing", existing_decision(), "tester", persist=True, db_path=target)
    assert len(roots) == 1 and roots[0].commits == 1
    if store.is_pg(target):
        assert roots[0].statements[0].startswith("LOCK TABLE corrections,")
    else:
        assert roots[0].statements[0] == "BEGIN IMMEDIATE"
    assert saved["journal"] and len({row[-1] for row in contents(atomic_db)["corrections"]}) == 1


class ConnectionProbe:
    """Наблюдение за SQLite без изменения общего store.connect и без таймеров ожидания."""

    def __init__(self, connection, on_execute):
        self.connection = connection
        self.on_execute = on_execute

    def __getattr__(self, name):
        return getattr(self.connection, name)

    def execute(self, statement, params=()):
        self.on_execute(statement)
        return self.connection.execute(statement, params)


def test_commit_failure_rolls_back_entire_api_operation(target, atomic_db, monkeypatch):
    """Отказ внешней фиксации после готового ответа также приводит к rollback."""
    before = contents(atomic_db)
    original = edit.connect
    attempted = []

    class BrokenCommit(ConnectionProbe):
        def commit(self):
            attempted.append(True)
            raise RuntimeError("Отказ внешнего commit")

    def connect(path=None):
        return BrokenCommit(original(path), lambda _: None)

    monkeypatch.setattr(edit, "connect", connect)
    with pytest.raises(RuntimeError, match="Отказ внешнего commit"):
        api.mutate("review-existing", existing_decision(), "tester", persist=True, db_path=target)
    assert attempted == [True]
    assert contents(atomic_db) == before


@pytest.mark.parametrize("journal_mode", ("DELETE", "WAL"))
@pytest.mark.parametrize("second_operation", ("set-score", "undo"))
def test_sqlite_concurrent_stale_expect_is_checked_after_writer_lock(
        atomic_db, monkeypatch, journal_mode, second_operation):
    """Второй запрос действительно ждёт первого writer, затем отвергает тот же старый expect."""
    with closing(store.connect(atomic_db)) as con:
        con.execute(f"PRAGMA journal_mode = {journal_mode}")
    expected = api.revision(atomic_db)
    first_snapshot = threading.Event()
    second_lock = threading.Event()
    second_checked = threading.Event()
    release_first = threading.Event()
    role = threading.local()
    original_connect = edit.connect
    original_check = api._check_expect

    def observe(sql):
        if role.name == "second" and sql == "BEGIN IMMEDIATE":
            second_lock.set()

    def connect(path=atomic_db):
        return ConnectionProbe(original_connect(path), observe)

    def checked(con, expect):
        if role.name == "second":
            second_checked.set()
        return original_check(con, expect)

    def snapshot(path):
        if role.name == "first" and not first_snapshot.is_set():
            first_snapshot.set()
            assert release_first.wait(10), "Первый запрос не получил разрешение завершиться"
        return light_snapshot(path)

    def run(name, score):
        role.name = name
        try:
            operation = "set-score" if name == "first" else second_operation
            args = {"what": "last"} if operation == "undo" else {"match_id": 1, "s1": score, "s2": 2}
            return api.mutate(operation, args, name,
                              persist=True, expect=expected, db_path=atomic_db)
        except edit.EditError as error:
            return error

    monkeypatch.setattr(edit, "connect", connect)
    monkeypatch.setattr(api, "_check_expect", checked)
    monkeypatch.setattr(api, "snapshot", snapshot)
    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(run, "first", 7)
        try:
            assert first_snapshot.wait(10)
            second = executor.submit(run, "second", 8)
            assert second_lock.wait(10)
            assert not second_checked.is_set(), "expect проверен до получения блокировки записи"
        finally:
            release_first.set()
        saved, rejected = first.result(timeout=10), second.result(timeout=10)
    assert saved["persisted"] and saved["revision"] == expected
    assert second_checked.is_set()
    assert isinstance(rejected, edit.EditError) and "база изменилась" in str(rejected)
    assert api.revision(atomic_db) == saved["revision_after"]
    with closing(store.connect(atomic_db)) as con:
        assert con.execute("select score from match_sides where id=1").fetchone()[0] == 7
        assert con.execute("select count(*) from corrections").fetchone()[0] == len(saved["journal"])


def test_revision_reads_one_sqlite_wal_snapshot(atomic_db, monkeypatch):
    """Другой writer коммитится между таблицами отпечатка, но ревизия не смешивает два среза."""
    with closing(store.connect(atomic_db)) as con:
        con.execute("PRAGMA journal_mode = WAL")
    before = api.revision(atomic_db)
    original = store.connect
    changed = False

    class ReadProbe(ConnectionProbe):
        def execute(self, sql, params=()):
            nonlocal changed
            cursor = self.connection.execute(sql, params)
            if sql.startswith("select * from disciplines") and not changed:
                changed = True
                with closing(original(atomic_db)) as writer:
                    writer.execute("update matches set note='Другой срез' where id=1")
                    writer.execute("update players set nick='Atomic Renamed' where id=1")
                    writer.commit()
            return cursor

        @property
        def row_factory(self):
            return self.connection.row_factory

        @row_factory.setter
        def row_factory(self, factory):
            self.connection.row_factory = factory

    monkeypatch.setattr(store, "connect", lambda path=None: ReadProbe(original(path), lambda _: None))
    assert api.revision(atomic_db) == before
    assert changed and api.revision(atomic_db) != before


def test_copy_and_preview_revision_belong_to_the_same_state(atomic_db, monkeypatch):
    before = api.revision(atomic_db)
    original = api._clone

    def clone(source, target):
        original(source, target)
        with closing(edit.connect(source)) as con:
            edit.set_source(con, 1, "other", note="После создания копии")

    monkeypatch.setattr(api, "_clone", clone)
    result = api.mutate("set-score", {"match_id": 1, "s1": 7, "s2": 2}, "tester", db_path=atomic_db)
    assert not result["persisted"] and not result["journal"]
    assert result["revision"] == before
    assert result["revision_after"] != before
    assert result["match"].get("note") != "После создания копии"


def test_canonical_snapshot_tables_are_all_locked_and_validator_stays_clean(atomic_db):
    with closing(store.connect(atomic_db)) as con:
        tables = {row[0] for row in con.execute("select name from sqlite_master where type='table'")}
        assert tables == set(transactions.LOCK_TABLES)
        assert not con.execute("PRAGMA foreign_key_check").fetchall()
        assert all(not con.execute(sql).fetchall() for _, sql in validate.CHECKS)
    assert validate.run(atomic_db) == 0


def test_full_fixture_passes_validator_after_write_and_grouped_undo(db_path):
    """Проектный валидатор проверяет также полный тестовый срез, не рабочую базу."""
    assert validate.run(db_path) == 0
    before = api.revision(db_path)
    with closing(store.connect(db_path)) as con:
        mid = con.execute("select m.id from matches m join match_sides s on s.match_id=m.id "
                          "where m.status='played' and m.phase='regular' and m.hidden_by is null "
                          "and s.score is not null order by m.id limit 1").fetchone()[0]
    saved = api.mutate("set-score", {"match_id": mid, "s1": 7, "s2": 2}, "tester",
                       persist=True, expect=before, db_path=db_path)
    assert validate.run(db_path) == 0
    api.mutate("undo", {"what": "op:" + saved["op"]}, "tester", persist=True,
               expect=saved["revision_after"], db_path=db_path)
    assert api.revision(db_path) == before
    assert validate.run(db_path) == 0

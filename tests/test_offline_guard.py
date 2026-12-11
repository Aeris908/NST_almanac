"""Авторские регрессии offline guard: только synthetic-файлы и сетевые tripwire."""

import json
import os
import socket
import sqlite3
import subprocess
import sys
from contextlib import closing

import pytest
import run_offline

FILE_ERROR = "Offline-проверки не читают секреты и рабочую БД"
NETWORK_ERROR = "Внешняя сеть отключена во время offline-проверки"
_tripwire_active = False


def _tripwire(event, args):
    if _tripwire_active and event in {"socket.getnameinfo", "socket.sendmsg"}:
        raise AssertionError("Авторский предохранитель остановил пропущенный вызов до ОС")


sys.addaudithook(_tripwire)


@pytest.fixture
def network_tripwire():
    global _tripwire_active
    _tripwire_active = True
    try:
        yield
    finally:
        _tripwire_active = False


@pytest.fixture
def synthetic_protected(tmp_path):
    path = tmp_path / "protected.db"
    with closing(sqlite3.connect(path)) as con:
        con.execute("create table synthetic_marker(value text)")
        con.execute("insert into synthetic_marker values ('synthetic-only')")
        con.commit()
    run_offline._protected_db.add(path)
    try:
        yield path
    finally:
        run_offline._protected_db.discard(path)


@pytest.fixture
def synthetic_env(tmp_path):
    source = tmp_path / "synthetic-placeholder.txt"
    source.write_text("SYNTHETIC_ONLY_NOT_A_SECRET\n", encoding="utf-8")
    target = tmp_path / ".env"
    os.replace(source, target)
    return target


@pytest.mark.parametrize("flags", [0, socket.NI_NUMERICHOST | socket.NI_NUMERICSERV])
def test_reverse_lookup_is_closed_even_with_numeric_flags(network_tripwire, flags):
    with pytest.raises(OSError, match=NETWORK_ERROR):
        socket.getnameinfo(("203.0.113.9", 443), flags)


def test_sendmsg_dispatch_runs_before_independent_tripwire(network_tripwire):
    with pytest.raises(OSError, match=NETWORK_ERROR):
        sys.audit("socket.sendmsg", None, ("203.0.113.9", 9999))


@pytest.mark.skipif(not hasattr(socket.socket, "sendmsg"), reason="Нужен реальный Linux sendmsg")
def test_real_sendmsg_is_blocked_before_os(network_tripwire):
    with (socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock,
          pytest.raises(OSError, match=NETWORK_ERROR)):
        sock.sendmsg([b"synthetic-only"], [], 0, ("203.0.113.9", 9999))


def test_connected_loopback_sendmsg_dispatch_needs_no_dns():
    class ConnectedLoopback:
        def getpeername(self):
            return ("127.0.0.1", 9999)

    run_offline._audit("socket.sendmsg", (ConnectedLoopback(), None))
    run_offline._audit("socket.getnameinfo", (("::1", 443, 0, 0), 0))


@pytest.mark.parametrize("uri", [False, True])
@pytest.mark.parametrize("entry", ["connection", "cursor", "script", "cursor-script"])
@pytest.mark.parametrize("literal", [False, True])
def test_attach_is_closed_for_all_execution_paths(synthetic_protected, uri, entry, literal):
    target = synthetic_protected.as_uri() + "?mode=ro" if uri else str(synthetic_protected)
    with closing(sqlite3.connect(":memory:", uri=True)) as con:
        sql = "attach database " + ("'" + target.replace("'", "''") + "'" if literal else "?") + " as sentinel"
        receiver = con.cursor() if entry.startswith("cursor") else con
        with pytest.raises(PermissionError, match=FILE_ERROR):
            if "script" in entry:
                receiver.executescript(sql)
            else:
                receiver.execute(sql, () if literal else (target,))
        assert con.execute("pragma database_list").fetchall() == [(0, "main", "")]
        assert con.execute("select 17").fetchone() == (17,)


def test_public_connection_constructor_cannot_bypass_attach(synthetic_protected):
    with closing(sqlite3.Connection(":memory:")) as con, pytest.raises(PermissionError, match=FILE_ERROR):
        con.execute("attach ? as sentinel", (str(synthetic_protected),))


def test_dbapi2_connect_cannot_bypass_attach(synthetic_protected):
    with closing(sqlite3.dbapi2.connect(":memory:")) as con, pytest.raises(PermissionError, match=FILE_ERROR):
        con.execute("attach ? as sentinel", (str(synthetic_protected),))


def test_cursor_returned_by_native_shortcut_still_cannot_attach(synthetic_protected):
    with closing(sqlite3.connect(":memory:")) as con:
        cursor = con.execute("select 1")
        with pytest.raises((PermissionError, sqlite3.DatabaseError)):
            cursor.execute("attach ? as sentinel", (str(synthetic_protected),))
        assert con.execute("pragma database_list").fetchall() == [(0, "main", "")]


def test_attach_policy_is_explicitly_fail_closed_for_allowed_paths(tmp_path):
    with closing(sqlite3.connect(":memory:")) as con, pytest.raises(PermissionError, match=FILE_ERROR):
        con.execute("attach ? as ordinary", (str(tmp_path / "ordinary.db"),))
    assert not (tmp_path / "ordinary.db").exists()


def test_vacuum_internal_temporary_attach_remains_available(tmp_path):
    with closing(sqlite3.connect(tmp_path / "ordinary.db")) as con:
        con.executescript("create table ordinary(value); insert into ordinary values (31);")
        con.execute("vacuum")
        assert con.execute("select value from ordinary").fetchone() == (31,)
        assert con.execute("pragma integrity_check").fetchone() == ("ok",)


def test_vacuum_into_cannot_create_a_protected_file(tmp_path):
    protected = tmp_path / "protected-vacuum.db"
    run_offline._protected_db.add(protected)
    try:
        with closing(sqlite3.connect(":memory:")) as con, pytest.raises(PermissionError, match=FILE_ERROR):
            con.execute("vacuum into ?", (str(protected),))
        assert not protected.exists()
    finally:
        run_offline._protected_db.discard(protected)


def test_user_authorizer_is_composed_and_can_be_reset(synthetic_protected):
    reads = []

    def authorize(action, table, column, *_):
        if action == sqlite3.SQLITE_READ:
            reads.append((table, column))
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    with closing(sqlite3.connect(":memory:")) as con:
        con.execute("create table ordinary(value)")
        con.set_authorizer(authorize)
        with pytest.raises(sqlite3.DatabaseError):
            con.execute("select value from ordinary")
        assert reads == [("ordinary", "value")]
        con.set_authorizer(None)
        assert con.execute("select * from ordinary").fetchall() == []
        with pytest.raises(PermissionError, match=FILE_ERROR):
            con.execute("attach ? as sentinel", (str(synthetic_protected),))
        with pytest.raises(TypeError):
            con.set_authorizer(object())
        assert con.execute("select 23").fetchone() == (23,)


def test_factories_mock_row_factory_backup_and_context_remain_native(tmp_path, monkeypatch):
    calls = []

    class Connection(sqlite3.Connection):
        def execute(self, sql, *args, **kwargs):
            calls.append(sql)
            return super().execute(sql, *args, **kwargs)

    class Cursor(sqlite3.Cursor):
        pass

    real_connect = sqlite3.connect

    def mock_connect(*args, **kwargs):
        return real_connect(*args, factory=Connection, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", mock_connect)
    with closing(sqlite3.connect(tmp_path / "ordinary.db")) as source:
        assert isinstance(source, sqlite3.Connection)
        assert isinstance(source, Connection)
        source.row_factory = sqlite3.Row
        source.execute("create table ordinary(value)")
        with source:
            source.executemany("insert into ordinary values (?)", [(1,), (2,)])
        with pytest.raises(RuntimeError, match="Синтетический откат"), source:
            source.execute("insert into ordinary values (99)")
            raise RuntimeError("Синтетический откат")
        cursor = source.cursor(factory=Cursor)
        assert isinstance(cursor, Cursor)
        assert cursor.connection is source
        assert [row["value"] for row in cursor.execute("select value from ordinary")] == [1, 2]
        with closing(sqlite3.connect(":memory:")) as target:
            source.backup(target)
            assert target.execute("select sum(value) from ordinary").fetchone()[0] == 3
    assert "create table ordinary(value)" in calls
    with pytest.raises(sqlite3.ProgrammingError):
        source.execute("select 1")


def test_hardlink_identity_survives_link_chain_and_rename(synthetic_env, tmp_path):
    first = tmp_path / "first.txt"
    second = tmp_path / "second.txt"
    renamed = tmp_path / "renamed.txt"
    os.link(synthetic_env, first)
    os.link(first, second)
    os.replace(second, renamed)
    for alias in (first, renamed):
        with pytest.raises(PermissionError, match=FILE_ERROR):
            alias.read_bytes()


def test_database_hardlink_and_sqlite_uri_are_closed(synthetic_protected, tmp_path):
    alias = tmp_path / "ordinary.db"
    os.link(synthetic_protected, alias)
    with pytest.raises(PermissionError, match=FILE_ERROR):
        sqlite3.connect(alias.as_uri() + "?mode=ro", uri=True)


def test_ordinary_hardlink_still_works(tmp_path):
    source = tmp_path / "ordinary.txt"
    source.write_text("synthetic-only", encoding="utf-8")
    alias = tmp_path / "ordinary-alias.txt"
    os.link(source, alias)
    assert alias.read_text(encoding="utf-8") == "synthetic-only"


def test_child_cleans_extended_secret_names_and_keeps_observed_alias_guard(synthetic_env, tmp_path):
    alias = tmp_path / "child-alias.txt"
    os.link(synthetic_env, alias)
    names = ("OPENAI_API_KEY", "AWS_SECRET_ACCESS_KEY", "PGPASSWORD", "SYNTHETIC_PRIVATE_KEY",
             "SYNTHETIC_CREDENTIALS", "SYNTHETIC_TOKEN", "SYNTHETIC_SECRET", "SYNTHETIC_PASSWORD")
    program = f"""
import json, os
from pathlib import Path
blocked = False
try:
    Path({str(alias)!r}).read_bytes()
except PermissionError:
    blocked = True
print(json.dumps({{'present': [name for name in {names!r} if name in os.environ], 'blocked': blocked}}))
"""
    result = subprocess.run(
        [sys.executable, "-B", "-c", program], cwd=run_offline.ROOT,
        env={**os.environ, **dict.fromkeys(names, "synthetic-placeholder-not-a-secret")},
        capture_output=True, text=True, encoding="utf-8", check=False,
    )
    assert result.returncode == 0
    assert result.stderr == ""
    assert json.loads(result.stdout) == {"present": [], "blocked": True}


def test_denylist_does_not_promise_to_recognize_arbitrary_secret_names():
    assert not run_offline._secret_name("SYNTHETIC_UNCLASSIFIED_VALUE")
    assert not run_offline._secret_name("NST_TEST_DB")
    assert run_offline._secret_name("openai_api_key")

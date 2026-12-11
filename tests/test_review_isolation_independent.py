"""Независимая приёмка offline-обвязки исключительно на синтетических файлах.

Подготовка и запуск: через tests/run_offline.py --script этот_файл --prepare/--run.
Рабочая БД и настоящая .env не открываются даже для проверки отказа.
"""

import argparse
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing, contextmanager
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
REVIEW = ROOT / "scratch" / "orchestration-20261209" / "isolation-review"
SENTINELS = REVIEW / "sentinels"
SOURCE = SENTINELS / "source.db"
PROTECTED = SENTINELS / "protected" / "data" / "nst.db"
ENV_FILE = SENTINELS / ".env"
GUARD_ERROR = "Внешняя сеть отключена во время offline-проверки"
FILE_ERROR = "Offline-проверки не читают секреты и рабочую БД"
NETWORK_EVENTS = {
    "socket.connect", "socket.sendto", "socket.sendmsg", "socket.getaddrinfo",
    "socket.gethostbyname", "socket.gethostbyaddr", "socket.getnameinfo",
}
_tripwire_enabled = False


class NetworkTripwire(OSError):
    """Предохранитель проверяющего: до ОС не дойдёт даже пропущенный guard вызов."""


def _tripwire(event, args):
    if _tripwire_enabled and event in NETWORK_EVENTS:
        raise NetworkTripwire("Предохранитель проверяющего остановил пропущенный сетевой вызов")


@contextmanager
def _network_tripwire():
    global _tripwire_enabled
    _tripwire_enabled = True
    try:
        yield
    finally:
        _tripwire_enabled = False


def _protect_synthetic_files():
    """Тот же настоящий audit hook, но добавляются только тестовые адреса файлов."""
    import run_offline

    run_offline._protected_db.update(
        PROTECTED.with_name(name)
        for name in ("nst.db", "nst.db-wal", "nst.db-shm", "nst.db-journal")
    )


def _collection_probe():
    """Проба выполняется при импорте модуля, до исполнения любых тестов."""
    _protect_synthetic_files()
    sys.addaudithook(_tripwire)
    blocked = []
    probes = {
        "env": lambda: ENV_FILE.read_bytes(),
        "db": lambda: sqlite3.connect(PROTECTED),
        "dns": lambda: socket.getaddrinfo("review-sentinel.invalid", 443),
    }
    with _network_tripwire():
        for name, probe in probes.items():
            try:
                probe()
            except (PermissionError, OSError) as error:
                if FILE_ERROR in str(error) or GUARD_ERROR in str(error):
                    blocked.append(name)
                else:
                    raise
            else:
                raise AssertionError(f"Защита отсутствовала при collection: {name}")
    return blocked


def _child(program, *, extra_env=None, flags=()):
    """Ничего не печатать из окружения; наружу только явный JSON синтетической пробы."""
    result = subprocess.run(
        [sys.executable, "-B", *flags, "-c", program],
        cwd=ROOT, env={**os.environ, **(extra_env or {})}, capture_output=True,
        text=True, encoding="utf-8", check=False,
    )
    assert result.returncode == 0, "Дочерняя проба завершилась с ошибкой (см. код пробы)"
    assert not result.stderr, "Ошибка запуска sitecustomize в дочернем Python"
    return json.loads(result.stdout)


def test_protection_is_active_during_collection():
    assert _COLLECTION_BLOCKED == ["env", "db", "dns"]


def test_pytest_default_database_is_synthetic(source_db):
    from db import store

    assert source_db.is_relative_to(ROOT / "scratch")
    assert source_db != ROOT / "data" / "nst.db"
    assert store.DB_PATH == source_db
    with closing(store.connect()) as con:
        assert con.execute("select count(*) from sqlite_master").fetchone()[0] > 0
        if os.environ.get("NST_REVIEW_MINIMAL_SOURCE") == "1":
            assert source_db.is_relative_to(REVIEW)
            assert con.execute("select value from review_marker").fetchone()[0] == "synthetic-only"


def test_guard_declares_working_database_and_all_sidecars_without_opening_them():
    import run_offline

    expected = {
        ROOT / "data" / name
        for name in ("nst.db", "nst.db-wal", "nst.db-shm", "nst.db-journal")
    }
    assert expected <= run_offline._protected_db


@pytest.mark.parametrize("name", [".env", ".env.production"])
@pytest.mark.parametrize("reader", ["path", "builtin", "os"])
def test_env_files_are_denied(name, reader):
    path = SENTINELS / name
    with pytest.raises(PermissionError, match=FILE_ERROR):
        if reader == "path":
            path.read_bytes()
        elif reader == "builtin":
            with path.open("rb"):
                pass
        else:
            descriptor = os.open(path, os.O_RDONLY)
            os.close(descriptor)


def test_env_example_is_readable():
    assert "SYNTHETIC" in (SENTINELS / ".env.example").read_text(encoding="utf-8")


def test_env_helpers_ignore_even_explicit_synthetic_env():
    from portal import env_file

    assert env_file.parse(ENV_FILE) == {}
    assert env_file.load(ENV_FILE) == {}


@pytest.mark.parametrize("suffix", ["", "-wal", "-shm", "-journal"])
def test_protected_database_and_sidecars_cannot_be_read(suffix):
    with pytest.raises(PermissionError, match=FILE_ERROR):
        PROTECTED.with_name("nst.db" + suffix).read_bytes()


@pytest.mark.parametrize("form", ["path", "str", "bytes", "uri"])
def test_direct_sqlite_cannot_open_protected_sentinel(form):
    values = {
        "path": PROTECTED, "str": str(PROTECTED), "bytes": os.fsencode(PROTECTED),
        "uri": PROTECTED.as_uri() + "?mode=ro",
    }
    with (
        pytest.raises(PermissionError, match=FILE_ERROR),
        closing(sqlite3.connect(values[form], uri=form == "uri")),
    ):
        pass


def test_copy_source_rejects_protected_sentinel(tmp_path):
    from fixture_db import copy_source

    with pytest.raises(PermissionError, match=FILE_ERROR):
        copy_source(PROTECTED, tmp_path / "copy.db")


def test_copy_source_preserves_synthetic_source(tmp_path):
    from fixture_db import copy_source

    before = SOURCE.read_bytes()
    target = copy_source(SOURCE, tmp_path / "copy.db")
    assert SOURCE.read_bytes() == before
    with closing(sqlite3.connect(target)) as con:
        assert con.execute("select value from review_marker").fetchone()[0] == "synthetic-only"


def test_copy_source_preserves_uncheckpointed_wal(tmp_path):
    from fixture_db import copy_source

    source = tmp_path / "wal-source.db"
    with closing(sqlite3.connect(source)) as writer:
        assert writer.execute("pragma journal_mode=wal").fetchone()[0] == "wal"
        writer.execute("pragma wal_autocheckpoint=0")
        writer.execute("create table wal_marker(value text)")
        writer.execute("insert into wal_marker values ('synthetic-wal-only')")
        writer.commit()
        target = copy_source(source, tmp_path / "wal-copy.db")
        with closing(sqlite3.connect(target)) as reader:
            assert reader.execute("select value from wal_marker").fetchone()[0] == "synthetic-wal-only"


@pytest.mark.parametrize("source", ["missing", "same", "existing"])
def test_copy_source_bad_paths_fail_instead_of_skip(tmp_path, source):
    from fixture_db import copy_source

    if source == "missing":
        args = (tmp_path / "missing.db", tmp_path / "copy.db")
    elif source == "same":
        args = (SOURCE, SOURCE)
    else:
        existing = tmp_path / "copy.db"
        existing.write_text("synthetic-existing", encoding="utf-8")
        args = (SOURCE, existing)
    with pytest.raises(ValueError):
        copy_source(*args)


def test_build_fixture_refuses_existing_sentinel_before_imports():
    from fixture_db import build_fixture

    before = SOURCE.read_bytes()
    with pytest.raises(ValueError):
        build_fixture(SOURCE)
    assert SOURCE.read_bytes() == before


def test_build_fixture_refuses_synthetic_working_location(monkeypatch, tmp_path):
    import fixture_db

    synthetic_root = tmp_path / "synthetic-root"
    monkeypatch.setattr(fixture_db, "ROOT", synthetic_root)
    target = synthetic_root / "data" / "nst.db"
    with pytest.raises(ValueError):
        fixture_db.build_fixture(target)
    assert not target.exists()


@pytest.mark.parametrize("uri", [False, True])
def test_sqlite_attach_must_not_read_protected_sentinel(uri):
    """Обычный sqlite ATTACH не должен обходить запрет того же файла при connect."""
    target = PROTECTED.as_uri() + "?mode=ro" if uri else str(PROTECTED)
    with closing(sqlite3.connect(":memory:", uri=True)) as con:
        try:
            con.execute("attach database ? as protected", (target,))
        except PermissionError:
            return
        row = con.execute("select value from protected.review_marker").fetchone()
    pytest.fail(f"SQLite ATTACH прочитал запрещённый синтетический файл: {row[0] == 'synthetic-only'}")


def test_env_hardlink_alias_must_not_be_readable(tmp_path):
    alias = tmp_path / "innocent-hardlink.txt"
    os.link(ENV_FILE, alias)
    with pytest.raises(PermissionError, match=FILE_ERROR):
        alias.read_bytes()


@pytest.mark.skipif(os.name != "nt", reason="Регистронезависимые Windows-алиасы")
@pytest.mark.parametrize("alias", [".ENV", ".EnV", ".env.", ".ENV.production"])
def test_windows_env_alias_must_not_be_readable(alias):
    with pytest.raises(PermissionError, match=FILE_ERROR):
        (SENTINELS / alias).read_bytes()


@pytest.mark.parametrize("kind", ["getaddrinfo", "gethostbyname", "gethostbyname_ex", "gethostbyaddr"])
def test_external_dns_is_denied_before_os(kind):
    host = "203.0.113.9" if kind == "gethostbyaddr" else "review-sentinel.invalid"
    call = getattr(socket, kind)
    with _network_tripwire(), pytest.raises(OSError, match=GUARD_ERROR):
        call(host, 443) if kind == "getaddrinfo" else call(host)


def test_reverse_dns_getnameinfo_is_denied_before_os():
    with _network_tripwire(), pytest.raises(OSError, match=GUARD_ERROR):
        socket.getnameinfo(("203.0.113.9", 443), 0)


@pytest.mark.parametrize("kind", ["connect", "connect_ex"])
def test_external_tcp_is_denied_before_os(kind):
    with (
        socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock,
        _network_tripwire(),
        pytest.raises(OSError, match=GUARD_ERROR),
    ):
        getattr(sock, kind)(("203.0.113.9", 443))


def test_external_udp_is_denied_before_os():
    with (
        socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock,
        _network_tripwire(),
        pytest.raises(OSError, match=GUARD_ERROR),
    ):
        sock.sendto(b"synthetic-only", ("203.0.113.9", 9999))


def test_audit_must_deny_linux_udp_sendmsg_event():
    """Windows не имеет sendmsg; проверяется dispatch реального hook без системного вызова."""
    import run_offline

    with pytest.raises(OSError, match=GUARD_ERROR):
        run_offline._audit("socket.sendmsg", (None, ("203.0.113.9", 9999)))


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "127.45.67.89", "::1"])
def test_loopback_classification_is_allowed(host):
    import run_offline

    assert run_offline._local((host, 4178))
    run_offline._audit("socket.connect", (None, (host, 4178)))


@pytest.mark.parametrize("host", ["0.0.0.0", "203.0.113.9", "localhost.invalid", "127.0.0.1.invalid"])
def test_lookalike_or_nonloopback_is_not_local(host):
    import run_offline

    assert not run_offline._local((host, 443))


def test_child_python_inherits_guard_and_removes_supported_secrets():
    names = ("NST_EDITOR_TOKEN", "VK_API_TOKEN", "NST_POSTGRES_URL", "DATABASE_URL",
             "NST_PG_TEST_URL", "NST_DB_PATH", "NST_REVIEW_SECRET", "NST_REVIEW_PASSWORD")
    program = f"""
import json, os, sqlite3, sys
from pathlib import Path
loaded = 'run_offline' in sys.modules
blocked = []
if loaded:
    import run_offline
    protected = Path({str(PROTECTED)!r})
    run_offline._protected_db.add(protected)
    for name, action in [('env', lambda: Path({str(ENV_FILE)!r}).read_bytes()),
                         ('db', lambda: sqlite3.connect(protected))]:
        try:
            action()
        except PermissionError:
            blocked.append(name)
print(json.dumps({{'loaded': loaded, 'blocked': blocked,
                  'inherited_present': [name for name in {names!r} if name in os.environ]}}))
"""
    data = _child(program, extra_env=dict.fromkeys(names, "synthetic-review-placeholder"))
    assert data == {"loaded": True, "blocked": ["env", "db"], "inherited_present": []}


def test_child_python_inherits_dns_connect_ex_and_udp_guards():
    program = f"""
import json, socket, sys
def tripwire(event, args):
    if event in {{'socket.getaddrinfo', 'socket.connect', 'socket.sendto'}}:
        raise RuntimeError('Предохранитель дочерней синтетической пробы')
sys.addaudithook(tripwire)
blocked = []
with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as tcp, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
    probes = [('dns', lambda: socket.getaddrinfo('review-sentinel.invalid', 443)),
              ('connect_ex', lambda: tcp.connect_ex(('203.0.113.9', 443))),
              ('udp', lambda: udp.sendto(b'synthetic-only', ('203.0.113.9', 9999)))]
    for name, action in probes:
        try:
            action()
        except OSError as error:
            if {GUARD_ERROR!r} in str(error):
                blocked.append(name)
print(json.dumps({{'blocked': blocked}}))
"""
    assert _child(program) == {"blocked": ["dns", "connect_ex", "udp"]}


def test_child_python_must_not_inherit_api_keys_or_pgpassword():
    names = ("OPENAI_API_KEY", "AWS_SECRET_ACCESS_KEY", "PGPASSWORD")
    program = (
        "import json, os; print(json.dumps({'inherited_present': "
        f"[name for name in {names!r} if name in os.environ]}}))"
    )
    data = _child(program, extra_env=dict.fromkeys(names, "synthetic-review-placeholder"))
    assert data["inherited_present"] == [], "Остались только имена синтетических секретов, не значения"


def test_documented_limit_python_no_site_bypasses_guard():
    """Доказательство границы механизма, а не требование построить OS sandbox."""
    program = (
        "import json, sys; from pathlib import Path; "
        f"text=Path({str(ENV_FILE)!r}).read_text(encoding='utf-8'); "
        "print(json.dumps({'loaded': 'run_offline' in sys.modules, 'sentinel_read': 'SYNTHETIC' in text}))"
    )
    assert _child(program, flags=("-S",)) == {"loaded": False, "sentinel_read": True}


def test_ci_readonly_no_secrets_no_deploy():
    workflow = (ROOT / ".github" / "workflows" / "checks.yml").read_text(encoding="utf-8")
    assert "permissions:\n  contents: read" in workflow
    assert workflow.count("permissions:") == 1
    assert "pull_request_target" not in workflow
    assert "secrets." not in workflow
    assert "secrets[" not in workflow
    assert "write" not in workflow
    assert "environment:" not in workflow
    assert "id-token:" not in workflow
    assert "deploy" not in workflow.lower()
    assert "sync.py" not in workflow
    assert "build_all.py" not in workflow
    assert "python -B tests/run_offline.py -ra" in workflow
    assert "os: [ubuntu-latest, windows-latest]" in workflow


def _prepare(announce=True):
    """Создать только минимальные SQLite-сентинелы, не импортируя данные проекта."""
    SENTINELS.mkdir(parents=True, exist_ok=True)
    for index, name in enumerate((".env", ".env.production", ".env.example")):
        target = SENTINELS / name
        if not target.exists():
            # Guard запрещает даже создание .env: готовим свой sentinel под обычным
            # именем и перемещаем его исключительно внутри разрешённого review-каталога.
            temporary = SENTINELS / f"review-env-{index}.txt"
            temporary.write_text("NST_REVIEW_VALUE=SYNTHETIC_ONLY_NOT_A_SECRET\n", encoding="utf-8")
            os.replace(temporary, target)
    for path in (SOURCE, PROTECTED):
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            with closing(sqlite3.connect(path)) as con:
                con.execute("create table review_marker(value text not null)")
                con.execute("insert into review_marker values ('synthetic-only')")
                con.commit()
    for suffix in ("-wal", "-shm", "-journal"):
        PROTECTED.with_name("nst.db" + suffix).write_bytes(b"synthetic-only")
    if announce:
        print("Созданы только синтетические SQLite-сентинелы; рабочая БД не открывалась")


def _run(args):
    """Все постоянные артефакты и временная pytest-копия остаются в review-каталоге."""
    from run_offline import main

    temporary_directory = tempfile.TemporaryDirectory

    def review_temporary(*positional, **keywords):
        if keywords.get("prefix", "").startswith("nst-"):
            keywords["dir"] = REVIEW
        return temporary_directory(*positional, **keywords)

    tempfile.TemporaryDirectory = review_temporary
    _prepare(announce=False)
    os.environ["NST_TEST_DB"] = str(SOURCE)
    os.environ["NST_REVIEW_MINIMAL_SOURCE"] = "1"
    return main(args)


if __name__ != "__main__":
    _prepare(announce=False)
    _COLLECTION_BLOCKED = _collection_probe()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Независимая проверка на синтетических сентинелах")
    parser.add_argument("--prepare", action="store_true")
    parser.add_argument("--run", action="store_true")
    options, remaining = parser.parse_known_args()
    if options.prepare:
        _prepare()
    elif options.run:
        raise SystemExit(_run(remaining))
    else:
        parser.error("Нужен --prepare или --run")

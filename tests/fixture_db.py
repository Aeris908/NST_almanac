"""Воспроизводимый тестовый срез из схемы и закоммиченных носителей.

Не запускает сборку сайта, коллекторы, sync и wiki-импорт. Счета и provenance
приносят штатные импортёры; только служебные часы заменяются фиксированной датой.
"""

import hashlib
import json
import sqlite3
import tempfile
from contextlib import ExitStack, closing, contextmanager
from pathlib import Path
from unittest.mock import patch

from run_offline import ROOT, install_sandbox

FIXED_TIME = "2000-01-01 00:00:00"


@contextmanager
def close_connections():
    """Закрыть также соединения старых импортёров/валидаторов без собственного finally."""
    from db import store

    connect = store.connect
    with ExitStack() as resources:
        def tracked(path=None):
            con = connect(path)
            resources.callback(con.close)
            return con
        with patch.object(store, "connect", tracked):
            yield


def build_fixture(path):
    """Создать новый файл; существующие файлы, особенно рабочая БД, не перезаписывать."""
    install_sandbox()
    path = Path(path).resolve()
    if path == ROOT / "data" / "nst.db" or path.exists():
        raise ValueError("Тестовая БД создаётся только по новому временному пути")
    path.parent.mkdir(parents=True, exist_ok=True)
    from db import store

    with patch.object(store, "DB_PATH", path), close_connections():
        from db import build_db

        con = build_db.open_db(path)
        try:
            con.execute("insert into disciplines(id,slug,name) values (1,'soccer','Футбол Goal 3')")
            build_db.import_pool(con, build_db.bfa.all_matches)
            build_db.import_aliases(con)
            con.commit()
        finally:
            con.close()

        # prepare_site_data читает пул при импорте; к этому моменту схема и пул уже готовы.
        from db import (
            close_cup_pairs,
            close_early_mirrors,
            close_sportcup_pairs,
            import_live,
            import_stores,
        )
        from db.import_acme_basketball import CARRIER, import_carrier

        load = import_stores.dataset.load
        close_cup = close_cup_pairs.main
        close_early = close_early_mirrors.main
        # Явный путь важен и при второй сборке в том же процессе: прежние параметры уже захвачены.
        with ExitStack() as stack:
            stack.enter_context(patch.object(import_stores.dataset, "load", lambda **options: load(path, **options)))
            stack.enter_context(patch.object(close_sportcup_pairs, "DB_PATH", path))
            stack.enter_context(patch.object(close_cup_pairs, "main", lambda: close_cup(path)))
            stack.enter_context(patch.object(close_early_mirrors, "main", lambda: close_early(path)))
            import_stores.main(["--db", str(path)])
        import_live.load(path)

        con = store.connect(path)
        try:
            build_db.import_aliases(con)
            build_db.fold_duplicate_cards(con)
            import_carrier(con, json.loads(CARRIER.read_text(encoding="utf-8")))
            for (table,) in con.execute("select name from sqlite_master where type='table'").fetchall():
                columns = {row[1] for row in con.execute(f'pragma table_info("{table}")')}
                for column in sorted(columns & {"created_at", "updated_at", "fetched_at"}):
                    con.execute(f'update "{table}" set "{column}"=? where "{column}" is not null',
                                (FIXED_TIME,))
            con.commit()
            if con.execute("pragma integrity_check").fetchone()[0] != "ok":
                raise AssertionError("Нарушена целостность тестового среза")
            if con.execute("pragma foreign_key_check").fetchall():
                raise AssertionError("Нарушены внешние ключи тестового среза")
            con.execute("vacuum")
        finally:
            con.close()
    return path


def copy_source(source, target):
    """Снять согласованную SQLite-копию NST_TEST_DB, не потеряв WAL-страницы."""
    source = Path(source).resolve()
    target = Path(target).resolve()
    if not source.is_file():
        raise ValueError("NST_TEST_DB должен указывать на существующий SQLite-файл")
    if target.exists() or source == target:
        raise ValueError("Копии тестового среза нужен новый путь")
    with (
        closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as reader,
        closing(sqlite3.connect(target)) as writer,
    ):
        reader.backup(writer)
    return target


def youth_archive_root(directory):
    """Форма старого dump для youth-тестов, но текст — дословно из committed-кэша."""
    from portal.youth_sources import TOPIC_ID

    cached = json.loads((ROOT / "vk_soccer_comments_cache.json").read_text(encoding="utf-8"))
    comments = cached[str(TOPIC_ID)]
    if not comments:
        raise AssertionError("В закоммиченном кэше отсутствует тема молодёжного турнира")
    directory = Path(directory)
    target = directory / "data" / "vk_dump_fixture" / "comments"
    target.mkdir(parents=True)
    (target / f"{TOPIC_ID}.json").write_text(
        json.dumps({"comments": comments}, ensure_ascii=False), encoding="utf-8"
    )
    return directory


def logical_digest(path):
    """Отпечаток всех таблиц со стабильным порядком строк, включая служебные часы."""
    digest = hashlib.sha256()
    with closing(sqlite3.connect(Path(path).as_uri() + "?mode=ro", uri=True)) as con:
        tables = [row[0] for row in con.execute(
            "select name from sqlite_master where type='table' order by name")]
        for table in tables:
            rows = sorted(con.execute(f'select * from "{table}"').fetchall(), key=repr)
            digest.update(json.dumps([table, rows], ensure_ascii=False,
                                     separators=(",", ":")).encode("utf-8"))
    return digest.hexdigest()


def main():
    """Две независимые сборки, валидатор и проверка запрета сети/секретов/рабочей БД."""
    import argparse
    import os
    import socket
    import subprocess
    import sys

    install_sandbox()
    parser = argparse.ArgumentParser(description="Воспроизводимый тестовый срез без рабочей БД")
    parser.add_argument("--output", type=Path, help="создать один срез по новому пути")
    args = parser.parse_args()
    if args.output:
        path = build_fixture(args.output)
        from db import store, validate, verify_db

        with patch.object(store, "DB_PATH", path), close_connections():
            if validate.run(path) or verify_db.main():
                raise SystemExit(1)
        print(f"SHA-256 содержимого: {logical_digest(path)}")
        return
    names = ("NST_EDITOR_TOKEN", "NST_POSTGRES_URL", "DATABASE_URL", "VK_API_TOKEN", "NST_PG_TEST_URL")
    program = (
        "import os; from portal.env_file import secret; "
        f"assert all(name not in os.environ for name in {names!r}); "
        "os.environ['NST_EDITOR_TOKEN']='offline-test-fake'; "
        "assert secret('NST_EDITOR_TOKEN')=='offline-test-fake'"
    )
    subprocess.run([sys.executable, "-B", "-c", program], cwd=ROOT, check=True,
                   env={**os.environ, **dict.fromkeys(names, "offline-test-placeholder")})
    with tempfile.TemporaryDirectory(prefix="nst-fixture-check-", dir=ROOT / "scratch") as temporary:
        first = Path(temporary) / "first.db"
        second = Path(temporary) / "second.db"
        # Разные процессы и hash seed выявляют зависимость от set/hash-порядка и кэшей импорта.
        for seed, path in enumerate((first, second), 1):
            # sitecustomize наследует guard. Повторный запуск runner как __main__
            # создаёт второй модуль и рекурсивный SQLite-authorizer.
            subprocess.run([
                sys.executable, "-B", str(ROOT / "tests" / "fixture_db.py"),
                "--output", str(path),
            ], cwd=ROOT, env={**os.environ, "PYTHONHASHSEED": str(seed)}, check=True)
        assert logical_digest(first) == logical_digest(second), "Содержимое срезов различается"
        assert first.read_bytes() == second.read_bytes(), "Файлы тестовой БД не воспроизводятся побайтово"
        copied = copy_source(first, Path(temporary) / "copied.db")
        assert logical_digest(first) == logical_digest(copied), "SQLite backup потерял данные"
        probes = [
            lambda: (ROOT / ".env").read_bytes(),
            lambda: sqlite3.connect(ROOT / "data" / "nst.db"),
            lambda: socket.getaddrinfo("api.vk.com", 443),
            lambda: socket.create_connection(("203.0.113.1", 443)),
        ]
        for probe in probes:
            try:
                probe()
            except (PermissionError, OSError):
                continue
            raise AssertionError("Offline-защита пропустила запрещённый доступ")
        print(f"Тестовая БД воспроизводится побайтово; SHA-256 содержимого: {logical_digest(first)}")
        print("Защита: чтение .env, рабочей БД, внешний DNS и внешние соединения запрещены")
        print("Унаследованные секреты очищаются в дочернем Python; тестовые подмены доступны")


if __name__ == "__main__":
    main()

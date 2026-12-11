"""Общая обвязка: воспроизводимый срез из носителей и копия на каждый тест.

Рабочий `data/nst.db` тесты не читают — `edit.connect` открывает копию во временном каталоге, и операция,
которая что-то сломает, останется внутри одного теста. Копия стоит доли секунды (база ~2 МБ),
поэтому соблашна «открыть одну базу на весь прогон» сознательно не было: общее соединение прятало
бы следы правки между тестами.

Строки ищутся свойствами («матч с двумя числами и без дубля»), а не фиксированными id: id
пересоздаёт каждая сборка, и тест с номером строки протух бы в тот день, когда он нужнее всего.
"""

import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from run_offline import install_sandbox

install_sandbox()

from fixture_db import build_fixture, copy_source, youth_archive_root

# `updated_at` правка меняет всегда (журнал его пишется), поэтому в сверку «до ↔ после отката»
# он входить не должен — иначе каждый тест падал бы на колонке, которая и не обещала возврата.
VOLATILE = {"updated_at"}
# У каждой таблицы срез берёт `id`: он ловит и «строка уехала», и «строка вернулась под другим
# номером» после отката удаления. Исключение — состав стороны: `resync_rosters` пересобирает его
# заново, и номера строк заведомо новые. Возврат id покрывает отдельный тест на слияние игроков.
RESYNCED = {"side_players"}
FINGERPRINT_TABLES = ("tournaments", "stages", "players", "player_aliases", "tournament_docs",
                      "matches", "match_sides", "side_players", "match_links",
                      "wiki_articles", "wiki_revisions")


def pytest_configure(config):
    """До collection все пути по умолчанию указывают на тестовый, а не рабочий файл."""
    directory = ROOT / "scratch"
    directory.mkdir(exist_ok=True)
    temporary = tempfile.TemporaryDirectory(prefix="nst-pytest-", dir=directory)
    config.add_cleanup(temporary.cleanup)
    target = Path(temporary.name) / "source.db"
    source = os.environ.get("NST_TEST_DB")
    config._nst_source_db = copy_source(source, target) if source else build_fixture(target)
    from db import store

    # Импортёры уже загружены helper'ом; остальные модули импортируются после этого hook.
    # Параметры по умолчанию старых функций остаются на том же временном файле.
    store.DB_PATH = target
    for module in list(sys.modules.values()):
        if getattr(module, "__name__", "").startswith(("db.", "portal.")) and hasattr(module, "DB_PATH"):
            module.DB_PATH = target


@pytest.fixture(scope="session")
def source_db(pytestconfig):
    """Полный временный срез; NST_TEST_DB допускает явную локальную альтернативу."""
    return pytestconfig._nst_source_db


@pytest.fixture(scope="module", autouse=True)
def archived_youth_comments(request, source_db):
    """Старый тест ищет ignored dump: даём ему тот же исходный текст из носителя Git.

    Подменяется только корень поиска файлов, не group_stage и не результат разбора.
    Рабочие дампы не читаются; CSV календаря и сводки остаются закоммиченными.
    """
    if Path(request.module.__file__).name != "test_youth_group.py":
        yield
        return
    directory = youth_archive_root(source_db.parent / "youth-source")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(request.module, "ROOT", directory)
        yield


@pytest.fixture
def db_path(tmp_path, source_db):
    from db import build_db

    target = tmp_path / "nst.db"
    shutil.copy(source_db, target)
    con = build_db.open_db(target)
    # Вики-тесты начинают с пустого раздела; живая база остаётся нетронутой.
    con.execute("delete from wiki_revisions")
    con.execute("delete from wiki_articles")
    con.commit()
    con.close()
    return target


@pytest.fixture
def con(db_path):
    from db import edit

    connection = edit.connect(db_path)
    try:
        yield connection
    finally:
        connection.close()


@pytest.fixture
def find(con):
    """Тестовый срез обязан покрывать запрос; отсутствие данных — ошибка, не skip."""
    def _find(sql, params=(), what="нужная строка"):
        row = con.execute(sql, params).fetchone()
        if row is None:
            pytest.fail(f"в тестовой БД нет: {what}")
        return row[0] if len(row) == 1 else tuple(row)
    return _find


@pytest.fixture
def fingerprint(con):
    def _fingerprint():
        state = {}
        for table in FINGERPRINT_TABLES:
            columns = [row[1] for row in con.execute(f"pragma table_info({table})")
                       if row[1] not in VOLATILE]
            taken = [name for name in columns if table not in RESYNCED or name != "id"]
            rows = con.execute(f"select {', '.join(taken)} from {table}").fetchall()
            # `str(Row)` печатает адрес объекта, а не значения: снимать надо в tuple.
            state[table] = sorted(str(tuple(row)) for row in rows)
        return state
    return _fingerprint


@pytest.fixture
def unchanged():
    """Сравнение двух снимков с коротким отчётом: на таком объёме данных pytest печатает
    «Full output truncated», а человеку нужна таблица и пара разъехавшихся строк."""
    def _unchanged(before, after):
        if before == after:
            return
        for table in before:
            if before[table] == after[table]:
                continue
            gone = [row for row in before[table] if row not in after[table]][:3]
            fresh = [row for row in after[table] if row not in before[table]][:3]
            raise AssertionError(f"расхождение в {table}: пропало {gone}, появилось {fresh}")
        raise AssertionError("наборы таблиц различаются, хотя каждая таблица совпала")
    return _unchanged


@pytest.fixture
def undone(con, fingerprint, unchanged):
    """Откат последней операции и сверка: база ровно такая, какой была до правки.

    `manual` и `roster` снимаются самим откатом (`release_unedited`), поэтому возврат сверяется
    по всему срезу данных, а не по одному полю.
    """
    from db import edit

    baseline={r[0] for r in con.execute("select id from corrections where reverted_at is null")}
    def _undone(before):
        result = edit.undo(con, "last")
        assert result["entries"], "откатывать нечего: операция не записала ни одного поля"
        assert {r[0] for r in con.execute("select id from corrections where reverted_at is null")} == baseline
        unchanged(fingerprint(), before)
        return result
    return _undone

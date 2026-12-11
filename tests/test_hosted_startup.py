"""Регрессии границы импорта hosted API и ленивых legacy-структур."""

import json
import os
import subprocess
from pathlib import Path


def project_root():
    """Найти checkout независимо от того, лежит ли кандидат в scratch или в tests/."""
    for parent in Path(__file__).resolve().parents:
        if (parent / "api" / "handler.py").is_file() and (parent / "prepare_site_data.py").is_file():
            return parent
    raise AssertionError("Не найден корень проекта")


def test_handler_import_does_not_probe_local_sqlite_before_pg_binding(tmp_path):
    """Свежий Python-процесс импортирует handler без локальной SQLite и видит сезоны."""
    root = project_root()
    workspace = tmp_path / "clean-workspace"
    workspace.mkdir()
    marker = workspace / "forbidden-access.marker"
    forbidden_db = root / "data" / "nst.db"
    synthetic_url = "postgresql://synthetic.invalid/nst"

    # sitecustomize — только offline guard: он запрещает сеть, SQLite и metadata/read probe
    # рабочего файла; код продукта и portal-модули в дочернем процессе остаются настоящими.
    (workspace / "sitecustomize.py").write_text(
        """from pathlib import Path
import os
import socket
import sqlite3

import portal.env_file as env_file

env_file.ENV_PATH = Path(os.environ["NST_STARTUP_CLEAN_WORKSPACE"]) / "missing.env"
forbidden = Path(os.environ["NST_STARTUP_FORBIDDEN_DB"]).resolve()
marker = Path(os.environ["NST_STARTUP_MARKER"])
original_exists = Path.exists
original_is_file = Path.is_file

def same_path(path):
    return path.resolve() == forbidden

def fail(kind):
    marker.write_text(kind, encoding="utf-8")
    raise AssertionError("запрещённый hosted startup probe: " + kind)

def guarded_exists(self):
    if same_path(self):
        fail("Path.exists")
    return original_exists(self)

def guarded_is_file(self):
    if same_path(self):
        fail("Path.is_file")
    return original_is_file(self)

def guarded_sqlite(*args, **kwargs):
    fail("sqlite3.connect")

def guarded_socket(*args, **kwargs):
    raise OSError("внешняя сеть отключена")

Path.exists = guarded_exists
Path.is_file = guarded_is_file
sqlite3.connect = guarded_sqlite
socket.socket.connect = guarded_socket
socket.create_connection = guarded_socket
""",
        encoding="utf-8",
    )

    env = dict(os.environ)
    for name in ("NST_DB_PATH", "NST_POSTGRES_URL", "VK_API_TOKEN", "NODE_PATH", "NODE_OPTIONS"):
        env.pop(name, None)
    env.update(
        {
            "PYTHONPATH": os.pathsep.join((str(workspace), str(root))),
            "PYTHONNOUSERSITE": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "NST_STARTUP_CLEAN_WORKSPACE": str(workspace),
            "NST_STARTUP_FORBIDDEN_DB": str(forbidden_db),
            "NST_STARTUP_MARKER": str(marker),
            "NST_POSTGRES_URL": synthetic_url,
        }
    )
    # `-I` намеренно игнорирует PYTHONPATH, поэтому пути и guard подключаются явно
    # в самом fresh-process bootstrap до первого импорта продукта.
    probe = (
        "import json\n"
        "import os\n"
        "import sys\n"
        f"sys.path[:0] = [{str(workspace)!r}, {str(root)!r}]\n"
        "import sitecustomize\n"
        "import api.handler as handler\n"
        "import prepare_site_data\n"
        "print(json.dumps({'bound': str(handler._bound[0]), 'cwd': os.getcwd(), "
        "'seasons': len(prepare_site_data.seasons_data)}))\n"
    )
    result = subprocess.run(
        [os.environ.get("PYTHON", "python"), "-I", "-B", "-c", probe],
        cwd=workspace,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    payload = json.loads(result.stdout)
    assert payload["bound"] == synthetic_url
    assert payload["cwd"] == str(workspace)
    assert payload["seasons"] > 0
    assert not marker.exists(), marker.read_text(encoding="utf-8") if marker.exists() else ""
    assert not (workspace / "data" / "nst.db").exists()


def test_legacy_stats_follow_db_path_and_reuse_only_matching_cache(tmp_path, monkeypatch):
    """Проверить последовательность db_a → db_b → db_a для всех legacy-имён."""
    import prepare_site_data
    from db import store

    db_a = (tmp_path / "db_a.sqlite").resolve()
    db_b = (tmp_path / "db_b.sqlite").resolve()
    calls = []

    def synthetic_pool(path):
        canonical = Path(path).resolve()
        calls.append(canonical)
        label = canonical.stem
        return [{"p1": label, "p2": f"opponent-{label}", "s1": 1, "s2": 0, "season": label}]

    monkeypatch.setattr(prepare_site_data, "pool_from_db", synthetic_pool)
    monkeypatch.setattr(prepare_site_data, "_LEGACY_STATS_CACHE", {})

    # Явные вызовы проходят db_a → db_b → db_a, сохраняя разные объекты срезов.
    stats_a = prepare_site_data.legacy_player_stats(db_a)
    stats_b = prepare_site_data.legacy_player_stats(db_b)
    stats_a_again = prepare_site_data.legacy_player_stats(str(db_a))

    assert stats_a_again is stats_a
    assert stats_b is not stats_a
    assert set(stats_a[0]) == {"db_a", "opponent-db_a"}
    assert set(stats_b[0]) == {"db_b", "opponent-db_b"}
    assert stats_a[0]["db_a"][0]["season"] == "db_a"
    assert stats_b[0]["db_b"][0]["season"] == "db_b"
    assert stats_a[1]["db_a"]["reg_w"] == 1
    assert stats_b[1]["db_b"]["reg_w"] == 1
    assert calls == [db_a, db_b]

    # Path/str, относительный путь и путь с '..' получают тот же ключ SQLite.
    monkeypatch.chdir(tmp_path)
    (tmp_path / "nested").mkdir()
    assert prepare_site_data.legacy_player_stats(Path(db_a.name)) is stats_a
    assert prepare_site_data.legacy_player_stats(str(Path("nested") / ".." / db_a.name)) is stats_a

    # PEP 562 каждый раз разрешает имя по текущему store.DB_PATH, не записывая его в globals().
    monkeypatch.setattr(store, "DB_PATH", db_a)
    assert prepare_site_data.legacy_player_stats() is stats_a
    matches_a = prepare_site_data.player_matches
    addon_a = prepare_site_data.player_stats_addon
    monkeypatch.setattr(store, "DB_PATH", db_b)
    assert prepare_site_data.legacy_player_stats() is stats_b
    matches_b = prepare_site_data.player_matches
    addon_b = prepare_site_data.player_stats_addon
    monkeypatch.setattr(store, "DB_PATH", db_a)
    assert prepare_site_data.legacy_player_stats() is stats_a
    matches_a_again = prepare_site_data.player_matches
    addon_a_again = prepare_site_data.player_stats_addon

    assert matches_a is stats_a[0]
    assert addon_a is stats_a[1]
    assert matches_b is stats_b[0]
    assert addon_b is stats_b[1]
    assert matches_a_again is matches_a
    assert addon_a_again is addon_a
    assert "player_matches" not in prepare_site_data.__dict__
    assert "player_stats_addon" not in prepare_site_data.__dict__
    assert calls == [db_a, db_b]


def test_legacy_player_stats_are_still_available_at_call_time(db_path, monkeypatch):
    """Локальный legacy-потребитель получает те же структуры после явного вызова."""
    import prepare_site_data
    from db import store

    monkeypatch.setattr(store, "DB_PATH", db_path)
    player_matches, player_stats_addon = prepare_site_data.legacy_player_stats(db_path)

    assert player_matches
    assert player_stats_addon
    assert prepare_site_data.player_matches is player_matches
    assert prepare_site_data.player_stats_addon is player_stats_addon

"""Три новых раздела получают один явный срез, а не рабочую базу по умолчанию."""

import runpy
import shutil
import sys
from pathlib import Path

import build_all
import build_archive_pages as archive


def test_archive_generators_share_snapshot_and_staging(monkeypatch, tmp_path):
    calls = []
    source = tmp_path / "protected.db"
    output = tmp_path / "prepared-site"

    def search(target, *, db_path):
        calls.append(("search", db_path, target))
        return {"counts": {}}

    def players(db_path, *, output_dir):
        calls.append(("players", db_path, output_dir))
        return {"pages": 2}

    def timeline(db_path, target):
        calls.append(("timeline", db_path, target))
        return {"stats": {"events": 3}}

    monkeypatch.setattr(archive, "build_search", search)
    monkeypatch.setattr(archive, "build_players", players)
    monkeypatch.setattr(archive, "build_timeline", timeline)
    result = archive.main(source, output)
    assert calls == [("search", source, output), ("players", source, output / "player"),
                     ("timeline", source, output / "timeline.html")]
    assert result["players"]["pages"] == 2
    assert not source.exists()
    assert not output.exists()


def test_archive_cli_defaults_to_its_script_copy_not_calling_directory(monkeypatch, tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    script = workspace / "build_archive_pages.py"
    shutil.copy2(archive.__file__, script)
    caller = tmp_path / "caller"
    caller.mkdir()
    source = workspace / "data/nst.db"
    calls = []

    def search(output, *, db_path):
        calls.append(("search", db_path, output))
        return {}

    def players(db_path, *, output_dir):
        calls.append(("players", db_path, output_dir))
        return {"pages": 1}

    def timeline(db_path, output):
        calls.append(("timeline", db_path, output))
        return {"stats": {"events": 2}}

    monkeypatch.setattr("build_search_page.build_page", search)
    monkeypatch.setattr("build_player_pages.build_pages", players)
    monkeypatch.setattr("build_timeline_page.build_page", timeline)
    monkeypatch.setattr(sys, "argv", [str(script), "--db", str(source)])
    monkeypatch.chdir(caller)

    runpy.run_path(str(script), run_name="__main__")

    assert calls == [("search", str(source), workspace),
                     ("players", str(source), workspace / "player"),
                     ("timeline", str(source), workspace / "timeline.html")]
    assert not list(caller.iterdir())
    assert not source.exists()


def test_release_schedules_archive_once_after_analysis_and_catalog(monkeypatch, tmp_path):
    calls = []
    environment = {"NST_RUN_LIVE_TESTS": "0"}

    def forbid_secret(*args):
        raise AssertionError("нельзя читать секреты")

    monkeypatch.setattr(build_all.subprocess, "run", lambda command, **options: calls.append((command, options)))
    monkeypatch.setattr(build_all, "secret", forbid_secret)

    build_all.build_pages(from_store=True, root=tmp_path, environment=environment, offline=True)

    scripts = [Path(command[1]).name for command, _ in calls]
    assert scripts.count("build_archive_pages.py") == 1
    assert scripts.index("build_master_table.py") < scripts.index("build_players_page.py") < scripts.index("build_archive_pages.py")
    assert scripts.index("build_acme_basketball_page.py") < scripts.index("build_archive_pages.py")
    assert scripts.index("build_wiki.py") < scripts.index("build_archive_pages.py")
    assert not set(build_all.STORE_STEPS) & {Path(command[1]).relative_to(tmp_path).as_posix() for command, _ in calls}
    for command, options in calls:
        assert Path(command[1]).is_relative_to(tmp_path)
        assert options == {"cwd": tmp_path, "check": True, "env": environment}

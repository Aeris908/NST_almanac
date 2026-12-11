"""Независимые adversarial-пробы ownership и лексики путей публикации."""

import builtins
import hashlib
import io
import json
import shutil
from pathlib import Path

import pytest
from release_inputs import BUILD_INPUTS, materialize_source

from portal import file_publish, release


def _write_evidence(path, value):
    """Сохранить actual-входы и результат проверки внутри reviewer basetemp."""
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _inventory(root):
    return {
        path.relative_to(root).as_posix(): {
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "mtime_ns": path.stat().st_mtime_ns,
        }
        for path in sorted(root.rglob("*")) if path.is_file()
    }


def _forbid_mutations(patch):
    """Любая запись до отказа — самостоятельное нарушение preflight."""
    calls = []

    def forbidden(*args, **kwargs):
        calls.append((args, kwargs))
        raise AssertionError("файловая мутация выполнена до отказа preflight")

    for name in ("mkdir", "replace", "rename", "unlink", "rmdir", "write_bytes", "write_text"):
        patch.setattr(Path, name, forbidden)
    patch.setattr(file_publish.tempfile, "mkdtemp", forbidden)
    patch.setattr(file_publish.shutil, "copy2", forbidden)
    return calls


def _tree_state(root):
    """Снять содержимое и метаданные дерева без следования по ссылкам."""
    result = {".": ("dir", root.stat().st_mtime_ns)}
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root).as_posix()
        info = path.lstat()
        if path.is_dir():
            result[relative] = ("dir", info.st_mtime_ns)
        else:
            result[relative] = ("file", path.read_bytes(), info.st_mtime_ns)
    return result


def _prepared_pair(tmp_path):
    staged, target = tmp_path / "staged", tmp_path / "target"
    staged.mkdir()
    target.mkdir()
    (staged / "unchanged.txt").write_bytes(b"stage sentinel")
    (target / "unchanged.txt").write_bytes(b"target sentinel")
    return staged, target


@pytest.mark.parametrize(
    ("files", "owned", "manifest_name"),
    [
        pytest.param({"App.js", "app.js"}, set(), ".manifest.json", id="files-full"),
        pytest.param({"new.js"}, {"Old/App.js", "Old/app.js"}, ".manifest.json", id="owned-only"),
        pytest.param({"App.js"}, {"app.js"}, ".manifest.json", id="files-owned"),
        pytest.param({"Manifest.json"}, set(), "manifest.JSON", id="manifest-path"),
        pytest.param({"new.js"}, {"Manifest.json"}, "manifest.JSON", id="manifest-owned"),
        pytest.param({"Assets/app.js"}, {"assets/app.js"}, ".manifest.json", id="nested-directory-file-owned"),
        pytest.param({"Assets/App.js", "assets/app.js"}, set(), ".manifest.json", id="nested-directory-files"),
    ],
)
@pytest.mark.parametrize("backup_mode", ["default", "explicit"])
def test_casefold_conflicts_reject_before_any_filesystem_change(
    tmp_path, monkeypatch, files, owned, manifest_name, backup_mode
):
    staged, target = _prepared_pair(tmp_path)
    for root, names in ((staged, files), (target, owned | {manifest_name})):
        for name in sorted(names):
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(("исходный файл " + name).encode("utf-8"))
    before_staged, before_target = _tree_state(staged), _tree_state(target)
    before_inventory = _inventory(tmp_path)
    explicit_backup = target / "recovery"
    options = {"backup_parent": explicit_backup} if backup_mode == "explicit" else {}
    with monkeypatch.context() as patch:
        calls = _forbid_mutations(patch)
        with pytest.raises(ValueError, match="регистр") as failed:
            file_publish.replace_files(staged, target, files, owned, manifest_name, **options)

    assert not calls
    assert _tree_state(staged) == before_staged
    assert _tree_state(target) == before_target
    assert not explicit_backup.exists()
    assert not list(tmp_path.glob(".target-backup-*"))
    assert _inventory(tmp_path) == before_inventory
    _write_evidence(tmp_path / "preflight-evidence.json", {
        "files": sorted(files), "owned": sorted(owned), "manifest": manifest_name,
        "backup_mode": backup_mode, "error": str(failed.value), "mutations": len(calls),
        "before": before_inventory, "after": _inventory(tmp_path),
    })


@pytest.mark.parametrize("backup_mode", ["default", "explicit"])
def test_identical_case_in_files_and_owned_remains_publishable(tmp_path, backup_mode):
    staged, target = tmp_path / "staged", tmp_path / "target"
    staged.mkdir()
    target.mkdir()
    (staged / "assets/app.js").parent.mkdir()
    (staged / "assets/app.js").write_bytes(b"new exact-case asset")
    (target / "assets/app.js").parent.mkdir()
    (target / "assets/app.js").write_bytes(b"old exact-case asset")
    options = {"backup_parent": target / "recovery"} if backup_mode == "explicit" else {}

    file_publish.replace_files(
        staged, target, {"assets/app.js"}, {"assets/app.js"}, ".manifest.json", **options
    )

    assert (target / "assets/app.js").read_bytes() == b"new exact-case asset"
    assert (target / ".manifest.json").read_text(encoding="utf-8") == (
        '{\n  "version": 1,\n  "files": [\n    "assets/app.js"\n  ]\n}\n'
    )
    assert not list((target if backup_mode == "explicit" else tmp_path).glob(".target-backup-*"))


@pytest.mark.parametrize("location", ["backup", "staged", "target"])
@pytest.mark.parametrize(
    "components",
    [
        pytest.param(("bad.",), id="trailing-dot-final"),
        pytest.param(("bad ",), id="trailing-space-final"),
        pytest.param(("bad.", "child"), id="trailing-dot-intermediate"),
        pytest.param(("bad ", "child"), id="trailing-space-intermediate"),
        pytest.param(("bad.", "..", "safe"), id="trailing-dot-normalized-away"),
        pytest.param(("bad ", "..", "safe"), id="trailing-space-normalized-away"),
        pytest.param(("safe", "..", "bad."), id="trailing-dot-after-dot-segment"),
        pytest.param(("safe", "..", "bad "), id="trailing-space-after-dot-segment"),
    ],
)
def test_invalid_original_path_component_rejects_before_any_mkdir(
    tmp_path, monkeypatch, components, location
):
    staged, target = _prepared_pair(tmp_path)
    (staged / "index.html").write_bytes(b"new page")
    (target / "index.html").write_bytes(b"old page")
    before_staged, before_target = _tree_state(staged), _tree_state(target)
    original_path = tmp_path.joinpath(*components)
    before_inventory = _inventory(tmp_path)
    with monkeypatch.context() as patch:
        calls = _forbid_mutations(patch)
        with pytest.raises(ValueError, match="небезопасное имя") as failed:
            file_publish.replace_files(
                original_path if location == "staged" else staged,
                original_path if location == "target" else target,
                {"index.html"}, set(), ".manifest.json",
                backup_parent=original_path if location == "backup" else target / "recovery",
            )

    assert not calls
    assert _tree_state(staged) == before_staged
    assert _tree_state(target) == before_target
    assert not list(tmp_path.glob(".target-backup-*"))
    assert _inventory(tmp_path) == before_inventory
    _write_evidence(tmp_path / "path-preflight-evidence.json", {
        "original": str(original_path), "location": location, "error": str(failed.value),
        "mutations": len(calls), "before": before_inventory, "after": _inventory(tmp_path),
    })


@pytest.mark.parametrize("path_kind", ["relative", "absolute", "dot-segments"])
def test_ordinary_relative_absolute_and_dot_segment_backup_paths_still_work(
    tmp_path, monkeypatch, path_kind
):
    staged, target = tmp_path / "staged", tmp_path / "target"
    staged.mkdir()
    target.mkdir()
    (staged / "index.html").write_bytes(b"new page")
    (target / "index.html").write_bytes(b"old page")
    monkeypatch.chdir(tmp_path)
    if path_kind == "relative":
        backup_parent = Path("relative-backup")
        expected = tmp_path / "relative-backup"
    elif path_kind == "absolute":
        backup_parent = tmp_path / "absolute-backup"
        expected = backup_parent
    else:
        backup_parent = Path("dot-segment/../dot-segment-backup")
        expected = tmp_path / "dot-segment-backup"

    file_publish.replace_files(
        staged, target, {"index.html"}, set(), ".manifest.json", backup_parent=backup_parent
    )

    assert (target / "index.html").read_bytes() == b"new page"
    assert (target / ".manifest.json").is_file()
    assert expected.is_dir()
    assert not list(expected.glob(".target-backup-*"))


@pytest.mark.parametrize("path_kind", ["relative", "absolute", "dot-segments"])
def test_checked_path_preserves_ordinary_path_contract_without_creating_anything(
    tmp_path, monkeypatch, path_kind
):
    monkeypatch.chdir(tmp_path)
    path = {"relative": Path("normal/child"), "absolute": tmp_path / "normal/child",
            "dot-segments": Path("normal/../normal/./child")}[path_kind]
    before = _tree_state(tmp_path)
    with monkeypatch.context() as patch:
        calls = _forbid_mutations(patch)
        assert release.checked_path(path) == tmp_path / "normal/child"
    assert not calls
    assert _tree_state(tmp_path) == before


def test_public_wiki_keeps_default_sibling_backup_contract(tmp_path, monkeypatch):
    import build_wiki

    output = tmp_path / "wiki"
    observed = []
    original = build_wiki.replace_files

    def capture(staged, directory, files, owned, manifest_name, **options):
        assert not options, "вики неожиданно передала explicit backup_parent"
        observed.append((Path(staged).parent, Path(directory).parent))
        return original(staged, directory, files, owned, manifest_name, **options)

    monkeypatch.setattr(build_wiki, "replace_files", capture)
    build_wiki._write_output(output, {"index.html": "первая страница", "stale.html": "старая"})
    build_wiki._write_output(output, {"index.html": "вторая страница"})
    assert observed == [(tmp_path, tmp_path), (tmp_path, tmp_path)]
    assert (output / "index.html").read_text(encoding="utf-8") == "вторая страница"
    assert not (output / "stale.html").exists()
    assert not list(tmp_path.glob(".wiki-backup-*"))


def test_complete_prepare_only_saves_actual_staged_files(source_db, tmp_path, monkeypatch):
    """Повторить неизменённый pipeline, дополнительно сохранив все actual-входы."""
    from test_review_release_final import (
        test_independent_fresh_nested_prepare_only_complete_candidate,
    )

    original_identity = release.code_identity
    saved = tmp_path / "actual-staged-files"

    def preserve_inputs(root, workspace):
        shutil.copytree(workspace, saved)
        return original_identity(root, workspace)

    monkeypatch.setattr(release, "code_identity", preserve_inputs)
    test_independent_fresh_nested_prepare_only_complete_candidate(source_db, tmp_path, monkeypatch)
    inventory = json.loads((tmp_path / "evidence/actual-staged-inputs.json").read_text(encoding="utf-8"))
    actual = {
        path.relative_to(saved).as_posix(): {
            "size": path.stat().st_size, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        }
        for path in sorted(saved.rglob("*")) if path.is_file()
    }
    assert inventory == actual
    expected = json.loads((tmp_path / "evidence/expected-staged-inputs.json").read_text(encoding="utf-8"))
    assert actual == expected
    assert set(actual) == set(BUILD_INPUTS) | {"data/nst.db"}
    import build_all

    assert {script for _, script in build_all.BUILDERS} | set(build_all.ASSETS) <= set(actual)
    assert {"db/schema.sql", "portal/build_guard.py", "templates/player_page.html",
            "data/acme_basketball.json", "data/sportcup_games.json", "data/vk_live_matches.json",
            "data/gsheet_season1/1579784569.csv", "special_tournaments/penalty3.csv",
            "vk_soccer_comments_cache.json", "wiki/assets/wiki.js", "wiki/admin/index.html"} <= set(actual)
    assert not any(Path(name).name.startswith(".env") for name in actual)
    _write_evidence(tmp_path / "actual-staged-files-inventory.json", actual)


def _synthetic_release_source(directory):
    """Подставить только синтетические байты каждого обязательного класса входов."""
    for name in BUILD_INPUTS:
        path = directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(("synthetic input: " + name).encode("utf-8"))


def test_release_inputs_never_read_ignored_backup_json(tmp_path, monkeypatch):
    source, target = tmp_path / "source", tmp_path / "selected"
    _synthetic_release_source(source)
    backup = source / "data/backups/nst-before-wiki-synthetic.json"
    backup.parent.mkdir()
    backup.write_bytes(b"synthetic backup: must never be read")
    (source / ".gitignore").write_text("data/backups/\n", encoding="utf-8")
    attempted = []

    def guard(original):
        def open_checked(file, *args, **kwargs):
            if isinstance(file, (str, bytes, Path)) and Path(file) == backup:
                attempted.append(str(file))
                pytest.fail("materializer прочитал ignored JSON-бэкап")
            return original(file, *args, **kwargs)
        return open_checked

    monkeypatch.setattr(builtins, "open", guard(builtins.open))
    monkeypatch.setattr(io, "open", guard(io.open))
    expected = materialize_source(source, target)
    assert not attempted
    assert set(expected) == set(BUILD_INPUTS)
    assert {path.relative_to(target).as_posix() for path in target.rglob("*") if path.is_file()} == set(BUILD_INPUTS)
    assert not (target / "data/backups").exists()


@pytest.mark.parametrize("missing", [
    "build_archive_pages.py", "data/acme_basketball.json", "templates/player_page.html",
    "wiki/assets/wiki.js", "wiki/admin/index.html",
])
def test_release_inputs_reject_missing_required_input_before_copy(tmp_path, monkeypatch, missing):
    source, target = tmp_path / "source", tmp_path / "selected"
    _synthetic_release_source(source)
    (source / missing).unlink()

    def forbidden(*args, **kwargs):
        pytest.fail("materializer читал входы до полной проверки перечня")

    monkeypatch.setattr(Path, "read_bytes", forbidden)
    with pytest.raises(ValueError, match="нет обязательного входа") as error:
        materialize_source(source, target)
    assert missing in str(error.value)
    assert not target.exists()

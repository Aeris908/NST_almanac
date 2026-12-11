"""Независимая приёмка релиза: границы backup, аварийный откат и настоящая сборка."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

import pytest
from release_inputs import materialize_source

import build_all
import build_search_page
from db import edit, wiki
from portal import file_publish, release

ROOT = Path(__file__).resolve().parents[1]
REVIEW = ROOT / "scratch/orchestration-20261209/release-review"
MANIFEST = ".test-manifest.json"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def inventory(directory):
    """Опись без использования проверяемого inventory/helper."""
    return {path.relative_to(directory).as_posix(): {
        "size": path.stat().st_size, "sha256": digest(path.read_bytes()),
    } for path in sorted(directory.rglob("*")) if path.is_file()}


def save_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
                    encoding="utf-8")


def pair(tmp_path):
    staged, target = tmp_path / "staged", tmp_path / "workspace"
    staged.mkdir()
    target.mkdir()
    for name, data in {"a.html": b"new-a", "nested/b.html": b"new-b"}.items():
        path = staged / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(data)
    for name, data in {"a.html": b"old-a", "nested/b.html": b"old-b",
                       "stale.html": b"old-stale", "foreign.txt": b"foreign",
                       MANIFEST: b'{"version":1,"files":["stale.html"]}'}.items():
        path = target / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(data)
    return staged, target


@pytest.mark.parametrize("location", ["staged", "staged-child", "published", "published-child", "manifest"])
def test_backup_parent_never_uses_stage_or_published_file(tmp_path, location):
    staged, target = pair(tmp_path)
    before_stage, before_target = inventory(staged), inventory(target)
    parent = {"staged": staged, "staged-child": staged / "new/child",
              "published": target / "a.html", "published-child": target / "a.html/child",
              "manifest": target / MANIFEST}[location]
    with pytest.raises(ValueError):
        file_publish.replace_files(staged, target, {"a.html", "nested/b.html"}, {"stale.html"},
                                   MANIFEST, backup_parent=parent)
    assert inventory(staged) == before_stage
    assert inventory(target) == before_target
    assert not (staged / "new").exists()


@pytest.mark.parametrize("name", ["NUL.txt", "COM9.log", "LPT1", "con", "bad.", "bad ",
                                  "stream:ads", "quote\"name", "wild*card", "question?", "pipe|name"])
def test_backup_parent_windows_names_fail_before_any_mkdir(tmp_path, monkeypatch, name):
    staged, target = pair(tmp_path)
    before = inventory(tmp_path)

    def forbidden(*args, **kwargs):
        pytest.fail("mkdir вызван до проверки небезопасного backup_parent")

    monkeypatch.setattr(Path, "mkdir", forbidden)
    # WinError 123 на lstat запрещённого имени тоже безопасен: до mkdir не дошли.
    with pytest.raises((ValueError, OSError)):
        file_publish.replace_files(staged, target, {"a.html"}, set(), MANIFEST,
                                   backup_parent=tmp_path / name)
    assert inventory(tmp_path) == before


@pytest.mark.parametrize("mode", ["default", "explicit"])
def test_manifest_failure_restores_owned_stale_and_preserves_foreign(tmp_path, monkeypatch, mode):
    staged, target = pair(tmp_path)
    before = inventory(target)
    original = Path.replace
    observed = []

    def fail_manifest(path, destination):
        if Path(destination) == target / MANIFEST:
            observed.extend(target.glob(".workspace-backup-*"))
            observed.extend(tmp_path.glob(".workspace-backup-*"))
            raise OSError("независимый отказ manifest")
        return original(path, destination)

    monkeypatch.setattr(Path, "replace", fail_manifest)
    options = {"backup_parent": target} if mode == "explicit" else {}
    with pytest.raises(OSError, match="независимый отказ manifest"):
        file_publish.replace_files(staged, target, {"a.html", "nested/b.html"},
                                   {"stale.html"}, MANIFEST, **options)
    assert inventory(target) == before
    assert observed and observed[0].parent == (target if mode == "explicit" else tmp_path)
    assert not list(tmp_path.rglob(".workspace-backup-*"))


def test_explicit_backup_failed_restore_retains_full_originals_and_reports_every_failure(tmp_path, monkeypatch):
    staged, target = pair(tmp_path)
    before = inventory(target)
    original_replace, original_copy = Path.replace, shutil.copy2
    restoring = False

    def fail_manifest(path, destination):
        nonlocal restoring
        if Path(destination) == target / MANIFEST:
            restoring = True
            raise OSError("сбой публикации manifest")
        return original_replace(path, destination)

    def fail_restore(source, destination, *args, **kwargs):
        if restoring and Path(destination) in {target / "a.html", target / "stale.html"}:
            raise OSError("независимый отказ restore")
        return original_copy(source, destination, *args, **kwargs)

    monkeypatch.setattr(Path, "replace", fail_manifest)
    monkeypatch.setattr(file_publish.shutil, "copy2", fail_restore)
    with pytest.raises(RuntimeError) as failed:
        file_publish.replace_files(staged, target, {"a.html", "nested/b.html"},
                                   {"stale.html"}, MANIFEST, backup_parent=target / "recovery")
    backup, = (target / "recovery").glob(".workspace-backup-*")
    assert str(backup) in str(failed.value)
    assert "a.html" in str(failed.value) and "stale.html" in str(failed.value)
    assert inventory(backup) == {key: value for key, value in before.items() if key != "foreign.txt"}
    assert (target / "nested/b.html").read_bytes() == b"old-b"
    assert (target / "foreign.txt").read_bytes() == b"foreign"
    save_json(tmp_path / "emergency-evidence.json", {"error": str(failed.value), "backup": str(backup),
                                                   "originals": before, "saved": inventory(backup)})


@pytest.mark.skipif(os.name != "nt", reason="настоящие Windows junction")
@pytest.mark.parametrize("location", ["backup", "backup-ancestor", "staged-ancestor", "target-ancestor"])
def test_real_junction_preflight_leaves_both_trees_untouched(tmp_path, monkeypatch, location):
    staged, target = pair(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "sentinel.txt").write_bytes(b"synthetic-only")
    link = tmp_path / "junction"
    before = inventory(outside), inventory(staged), inventory(target)
    subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(outside)],
                   check=True, capture_output=True)
    options = {"backup_parent": target}
    if location == "backup":
        options["backup_parent"] = link
    elif location == "backup-ancestor":
        options["backup_parent"] = link / "nested"
    elif location == "staged-ancestor":
        staged = link / "staged"
    else:
        target = link / "target"
    # Проверяется lstat-fallback, а не только Python 3.12 is_junction().
    monkeypatch.setattr(Path, "is_junction", lambda self: False, raising=False)
    try:
        with pytest.raises(ValueError, match="ссылк"):
            file_publish.replace_files(staged, target, {"a.html"}, set(), MANIFEST, **options)
        assert inventory(outside) == before[0]
        assert inventory(tmp_path / "staged") == before[1]
        assert inventory(tmp_path / "workspace") == before[2]
    finally:
        link.rmdir()


def test_file_symlink_backup_preflight(tmp_path):
    staged, target = pair(tmp_path)
    actual = tmp_path / "actual"
    actual.mkdir()
    linked = tmp_path / "linked"
    try:
        linked.symlink_to(actual, target_is_directory=True)
    except OSError as error:
        pytest.skip(f"Настоящий symlink недоступен: {error}")
    before = inventory(target)
    try:
        with pytest.raises(ValueError, match="ссылк"):
            file_publish.replace_files(staged, target, {"a.html"}, set(), MANIFEST, backup_parent=linked)
        assert inventory(target) == before
        assert not list(actual.iterdir())
    finally:
        linked.unlink()


def test_backup_parent_outside_workspace_is_still_denied_in_real_child(tmp_path):
    workspace = tmp_path / "guarded"
    workspace.mkdir()
    staged, target = pair(workspace)
    before = inventory(target)
    environment = release.build_environment(workspace, offline=True)
    program = f'''
from pathlib import Path
import sys
sys.path.insert(0, {str(ROOT)!r})
from portal.file_publish import replace_files
outside = Path({str(tmp_path / "forbidden")!r})
for operation in (
    lambda: outside.write_bytes(b"forbidden"),
    lambda: replace_files(Path({str(staged)!r}), Path({str(target)!r}),
                          {{"a.html"}}, set(), {MANIFEST!r}, backup_parent=outside),
):
    try:
        operation()
    except PermissionError as error:
        assert "workspace" in str(error)
    else:
        raise AssertionError("запись вне workspace прошла guard")
'''
    process = subprocess.run([sys.executable, "-B", "-X", "utf8", "-c", program], cwd=workspace,
                             env=environment, capture_output=True, encoding="utf-8", check=False)
    assert process.returncode == 0, process.stdout + process.stderr
    assert inventory(target) == before
    assert not (tmp_path / "forbidden").exists()


def test_wiki_foreign_ownership_still_refuses_before_staging(db_path, tmp_path, monkeypatch):
    import build_wiki

    output = tmp_path / "wiki"
    output.mkdir()
    (output / "foreign.html").write_bytes(b"not-owned")
    before = inventory(output)

    def forbidden(*args, **kwargs):
        pytest.fail("publisher вызван для чужого HTML")

    monkeypatch.setattr(build_wiki, "replace_files", forbidden)
    with pytest.raises(ValueError, match="не принадлежит"):
        build_wiki.main(db_path=db_path, output_dir=output)
    assert inventory(output) == before


@pytest.mark.skipif(os.name != "nt", reason="реальный case-insensitive NTFS ownership")
@pytest.mark.parametrize("mode", ["default", "explicit"])
def test_windows_case_only_owned_name_never_deletes_new_published_file(tmp_path, mode):
    staged, target = tmp_path / "staged", tmp_path / "target"
    staged.mkdir()
    target.mkdir()
    (staged / "App.js").write_bytes(b"new-published-asset")
    (target / "app.js").write_bytes(b"old-owned-asset")
    before_stage, before_target = inventory(staged), inventory(target)
    options = {"backup_parent": target} if mode == "explicit" else {}
    try:
        file_publish.replace_files(staged, target, {"App.js"}, {"app.js"}, MANIFEST, **options)
    except ValueError:
        # Отказ до записи тоже безопасен: case-only rename может требовать оператора.
        assert inventory(staged) == before_stage
        assert inventory(target) == before_target
        return
    manifest = json.loads((target / MANIFEST).read_text(encoding="utf-8"))
    missing = [name for name in manifest["files"] if not (target / name).is_file()]
    save_json(tmp_path / "case-only-evidence.json", {"manifest": manifest, "missing": missing,
                                                   "actual": inventory(target), "mode": mode})
    assert not missing, f"Успешная публикация удалила новый owned-файл: {missing}"
    assert (target / "App.js").read_bytes() == b"new-published-asset"


@pytest.mark.skipif(os.name != "nt", reason="реальный case-only переход compiled admin")
def test_real_admin_copy_case_only_asset_update_never_leaves_broken_manifest(tmp_path):
    source, target = tmp_path / "source/admin", tmp_path / "target/admin"
    (source / "assets").mkdir(parents=True)
    (source / "index.html").write_text('<script src="assets/app.js"></script>', encoding="utf-8")
    (source / "assets/app.js").write_bytes(b"old-compiled-asset")
    build_all._copy_admin(source, target)
    (source / "assets/app.js").unlink()
    (source / "assets/App.js").write_bytes(b"new-compiled-asset")
    (source / "index.html").write_text('<script src="assets/App.js"></script>', encoding="utf-8")
    before = inventory(target)
    try:
        build_all._copy_admin(source, target)
    except ValueError:
        assert inventory(target) == before
        return
    manifest = json.loads((target / build_all.ADMIN_MANIFEST).read_text(encoding="utf-8"))
    missing = [name for name in manifest["files"] if not (target / name).is_file()]
    save_json(tmp_path / "case-only-admin-evidence.json", {"manifest": manifest, "missing": missing,
                                                         "actual": inventory(target)})
    assert not missing, f"Compiled admin успешно скопирован без своих assets: {missing}"
    assert (target / "assets/App.js").read_bytes() == b"new-compiled-asset"


def test_search_hash_and_unrelated_files_survive_manifest_failure(source_db, tmp_path, monkeypatch):
    output = tmp_path / "search"
    quotes = tmp_path / "quotes.json"
    quotes.write_text("[]", encoding="utf-8")
    first = build_search_page.build_page(output, db_path=source_db, quotes_path=quotes)
    (output / "foreign.txt").write_bytes(b"must-keep")
    (output / "site-data/foreign.json").write_bytes(b"{}")
    before = inventory(output)
    old_source = digest(source_db.read_bytes()), source_db.stat().st_mtime_ns
    quotes.write_text('[{"id":1,"author":"Ревью","text":"Новое"}]', encoding="utf-8")
    old_quotes = quotes.read_bytes(), quotes.stat().st_mtime_ns
    original = Path.replace

    def fail_manifest(path, destination):
        if Path(destination) == output / build_search_page.MANIFEST:
            raise OSError("независимый отказ поиска")
        return original(path, destination)

    monkeypatch.setattr(Path, "replace", fail_manifest)
    with pytest.raises(OSError, match="независимый отказ поиска"):
        build_search_page.build_page(output, db_path=source_db, quotes_path=quotes)
    assert inventory(output) == before
    assert first["index"].is_file()
    assert old_source == (digest(source_db.read_bytes()), source_db.stat().st_mtime_ns)
    assert old_quotes == (quotes.read_bytes(), quotes.stat().st_mtime_ns)
    assert not any(path.is_dir() for path in output.glob(".nst-search-*"))
    assert not list(output.glob(".search-backup-*"))


class LocalResources(HTMLParser):
    """Извлекает реально загружаемые CSS/JS/icon, без ссылок навигации."""

    def __init__(self):
        super().__init__()
        self.urls = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        url = attrs.get("src") if tag in {"script", "img", "audio", "source"} else None
        if tag == "link" and set(attrs.get("rel", "").split()) & {"stylesheet", "icon"}:
            url = attrs.get("href")
        if url and not urlsplit(url).scheme and not url.startswith("//"):
            self.urls.append(unquote(urlsplit(url).path))


def test_independent_fresh_nested_prepare_only_complete_candidate(source_db, tmp_path, monkeypatch):
    """Настоящие генераторы без подмены: candidate сохраняется в своём basetemp."""
    source_before = digest(source_db.read_bytes()), source_db.stat().st_mtime_ns
    source_logical = release.database_fingerprint(source_db)
    generated = {*build_all.PAGES, *build_all.GENERATED_FILES}
    carrier_source = tmp_path / "carrier-source"
    source_inputs = materialize_source(ROOT, carrier_source)
    outer = tmp_path / "outer-project"
    with release.build_workspace(carrier_source, source_db, generated=generated,
                                 assets=build_all.ASSETS, from_store=True) as copied:
        shutil.copytree(copied, outer)
    database = outer / "data/nst.db"
    monkeypatch.setattr(edit, "_now", lambda: "2026-01-02 03:04:05")
    article = wiki.create({"slug": "review-release-final", "title": "Публикация первая",
                           "body_html": "<p>Текст первой публикации</p>"},
                          "Независимый ревьюер", db_path=database)["article"]
    wiki.publish(article["id"], "Независимый ревьюер", expect=1, db_path=database)
    wiki.save(article["id"], {"title": "Последняя опубликованная ревизия",
                             "body_html": "<p>REVIEW_PUBLIC_REVISION_TWO</p>"},
              "Независимый ревьюер", expect=1, db_path=database)
    wiki.publish(article["id"], "Независимый ревьюер", expect=2, db_path=database)
    wiki.save(article["id"], {"title": "REVIEW_UNPUBLISHED_REVISION_THREE",
                             "body_html": "<p>REVIEW_DRAFT_BODY_THREE</p>"},
              "Независимый ревьюер", expect=2, db_path=database)
    # Дата первой публикации искусственно позже: приоритет у номера ревизии.
    connection = build_all.store.connect(database)
    try:
        connection.execute("update wiki_revisions set published_at='2099-01-01' where article_id=? and revision=1",
                           (article["id"],))
        connection.commit()
    finally:
        connection.close()
    target = outer / "deploy"
    target.mkdir(exist_ok=True)
    (target / "active.html").write_bytes(b"SYNTHETIC_ACTIVE_DEPLOY_DO_NOT_REPLACE")
    release.write_manifest(target, {"code": "synthetic-old", "data": "synthetic-old"})
    for name in (*build_all.PAGES, *build_all.GENERATED_FILES, "player/stale.html",
                 "site-data/stale.json", "wiki/stale-public.html"):
        path = outer / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"SYNTHETIC_OUTER_GENERATED_DO_NOT_COPY")
    protected = {path: (digest(path.read_bytes()), path.stat().st_mtime_ns)
                 for path in outer.rglob("*") if path.is_file()}
    outer_logical = release.database_fingerprint(database)
    evidence = tmp_path / "evidence"
    evidence.mkdir()
    save_json(evidence / "selected-source-inputs.json", {
        "source_root": str(ROOT), "files": source_inputs,
    })
    from fixture_db import copy_source

    expected_database = copy_source(database, tmp_path / "expected-snapshot.db")
    expected_inputs = {**source_inputs, "data/nst.db": {
        "size": expected_database.stat().st_size, "sha256": digest(expected_database.read_bytes()),
    }}
    save_json(evidence / "expected-staged-inputs.json", expected_inputs)
    save_json(evidence / "outer-inputs-before.json", inventory(outer))
    original_identity, original_builders = release.code_identity, build_all.build_pages
    calls = []

    def capture_inputs(root, workspace):
        actual = inventory(workspace)
        assert actual == expected_inputs
        save_json(evidence / "actual-staged-inputs.json", actual)
        for name in ("build_all.py", "build_archive_pages.py", "build_search_page.py", "build_wiki.py",
                     "portal/release.py", "portal/build_guard.py", "portal/file_publish.py", "db/store.py",
                     "portal/site_search.py", "portal/timeline.py", "portal/player_pages.py"):
            saved = evidence / "executed-source" / name
            saved.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(workspace / name, saved)
            assert (workspace / name).read_bytes() == (outer / name).read_bytes()
        result = original_identity(root, workspace)
        canonical = lambda value: digest(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                                    separators=(",", ":")).encode("utf-8"))
        assert result["inputs_sha256"] == canonical(actual)
        assert result["sha256"] == canonical({name: value for name, value in actual.items()
                                               if not name.startswith(("data/", "audio/", "deploy/"))})
        assert not any(name in actual for name in generated)
        assert not any(name.startswith("player/") or name == "site-data/stale.json" for name in actual)
        calls.append(str(workspace))
        return result

    def builders_and_checks(*args, **kwargs):
        workspace, environment = kwargs["root"], kwargs["environment"]
        # Проверка исполняемой копии guard, а не только ROOT до/после.
        assert (workspace / ".nst-build-guard/_nst_build_guard.py").read_bytes() == (outer / "portal/build_guard.py").read_bytes()
        probe = f'''
from pathlib import Path
outside = Path({str(outer / "forbidden-generated.txt")!r})
try:
    outside.write_bytes(b"forbidden")
except PermissionError:
    pass
else:
    raise AssertionError("release guard пропустил запись во внешний root")
'''
        commands = [[sys.executable, "-B", "-X", "utf8", "-c", probe]]
        for number, command in enumerate(commands):
            process = subprocess.run(command, cwd=workspace, env=environment, capture_output=True,
                                     encoding="utf-8", check=False)
            (evidence / f"guard-probe-{number}.log").write_text(process.stdout + process.stderr, encoding="utf-8")
            assert process.returncode == 0, process.stdout + process.stderr
        original_builders(*args, **kwargs)
        checked = []
        for script in ("db/validate.py", "db/verify_db.py"):
            command = [sys.executable, "-B", "-X", "utf8", str(workspace / script)]
            process = subprocess.run(command, cwd=workspace, env=environment, capture_output=True,
                                     encoding="utf-8", check=False)
            (evidence / (Path(script).stem + ".log")).write_text(process.stdout + process.stderr, encoding="utf-8")
            checked.append({"argv": command, "exit": process.returncode})
            assert process.returncode == 0, process.stdout + process.stderr
        save_json(evidence / "validation-commands.json", checked)

    def no_secret(*args, **kwargs):
        pytest.fail("offline-сборка запросила секрет")

    monkeypatch.setattr(build_all, "ROOT", outer)
    monkeypatch.setattr(build_all, "DEPLOY_DIR", target)
    monkeypatch.setattr(build_all, "secret", no_secret)
    monkeypatch.setattr(release, "code_identity", capture_inputs)
    monkeypatch.setattr(build_all, "build_pages", builders_and_checks)
    result = build_all.build_release(from_store=True, offline=True, prepare_only=True,
                                     database=database, target=target)
    assert len(calls) == 1 and Path(calls[0]).is_relative_to(outer / "scratch")
    assert result.previous is None and result.directory != target
    assert result.directory.parent == target.parent
    actual_files = inventory(result.directory)
    ready_manifest = result.directory / release.MANIFEST_NAME
    manifest = json.loads(ready_manifest.read_text(encoding="utf-8"))
    assert manifest["files"] == {name: value for name, value in actual_files.items() if name != release.MANIFEST_NAME}
    assert release.verify_bundle(result.directory) == manifest
    (evidence / "ready-manifest.json").write_bytes(ready_manifest.read_bytes())
    save_json(evidence / "ready-actual-inventory.json", actual_files)
    assert set(build_all.PAGES) | set(build_all.ASSETS) <= set(manifest["files"])
    players = [name for name in manifest["files"] if name.startswith("player/") and name.endswith(".html")]
    assert len(players) == 128
    assert "player/stale.html" not in actual_files and "site-data/stale.json" not in actual_files
    assert "search-index.json" not in actual_files
    search_html = (result.directory / "search.html").read_text(encoding="utf-8")
    index_name, = re.findall(r'data-index-url="(site-data/search-[0-9a-f]{64}\.json)"', search_html)
    index_bytes = (result.directory / index_name).read_bytes()
    assert index_name == f"site-data/search-{digest(index_bytes)}.json"
    search = json.loads(index_bytes)
    assert search["counts"]["player"] == 128
    assert any(item["kind"] == "article" and item["title"] == "Последняя опубликованная ревизия"
               for item in search["items"])
    public = (result.directory / "wiki/review-release-final.html").read_text(encoding="utf-8")
    assert "REVIEW_PUBLIC_REVISION_TWO" in public and "Текст первой публикации" not in public
    for name in ("search.html", "timeline.html", "wiki/index.html", "wiki/catalog-index.json",
                 "wiki/search-index.json", "wiki/review-release-final.html"):
        text = (result.directory / name).read_text(encoding="utf-8")
        assert "REVIEW_UNPUBLISHED_REVISION_THREE" not in text
        assert "REVIEW_DRAFT_BODY_THREE" not in text
        assert "SYNTHETIC_OUTER_GENERATED_DO_NOT_COPY" not in text
    assert "Хронология" in (result.directory / "timeline.html").read_text(encoding="utf-8")
    admin_files = [name for name in manifest["files"] if name.startswith("wiki/admin/assets/")]
    assert admin_files and "wiki/admin/index.html" in manifest["files"]
    for name in ("search.html", "timeline.html", "wiki/index.html", "wiki/review-release-final.html",
                 "wiki/admin/index.html", *players):
        page = result.directory / name
        parser = LocalResources()
        parser.feed(page.read_text(encoding="utf-8"))
        assert parser.urls, name
        for url in parser.urls:
            path = (result.directory / url.lstrip("/")) if url.startswith("/") else page.parent / url
            assert path.resolve().is_relative_to(result.directory)
            assert path.is_file(), (name, url)
    for path, value in protected.items():
        assert (digest(path.read_bytes()), path.stat().st_mtime_ns) == value, str(path)
    assert inventory(target) == {name.removeprefix("deploy/"): value for name, value in
                                 json.loads((evidence / "outer-inputs-before.json").read_text(encoding="utf-8")).items()
                                 if name.startswith("deploy/")}
    assert not (outer / "forbidden-generated.txt").exists()
    assert not list((outer / "scratch").glob("nst-release-*"))
    assert manifest["source_data"] == outer_logical
    assert release.database_fingerprint(database) == outer_logical
    assert (digest(source_db.read_bytes()), source_db.stat().st_mtime_ns) == source_before
    assert release.database_fingerprint(source_db) == source_logical
    summary = {"candidate": str(result.directory), "manifest_sha256": digest(ready_manifest.read_bytes()),
               "staged_inventory_sha256": digest((evidence / "actual-staged-inputs.json").read_bytes()),
               "players": len(players), "search_index": index_name, "search_index_bytes": len(index_bytes),
               "candidate_files": len(manifest["files"]), "code": manifest["code"],
               "source_data": manifest["source_data"], "data": manifest["data"],
               "source_fixture_sha256": source_before[0], "outer_db_sha256": protected[database][0],
               "preserved_outer_files": len(protected), "validation": "23+7 и verify: exit 0"}
    save_json(evidence / "summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True))

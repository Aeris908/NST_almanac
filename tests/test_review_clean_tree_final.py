"""Независимые синтетические границы путей и ancestor-resolution clean-tree."""

import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
import run_offline

ROOT = Path(__file__).resolve().parents[1]


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _dependencies(root):
    """Своя цепочка со scoped-пакетом; никаких реальных node_modules не меняем."""
    admin = root / "wiki/admin"
    manifest = {"devDependencies": {"jsdom": "1.0.0"}}
    packages = {"": manifest,
                "node_modules/jsdom": {"version": "1.0.0", "dependencies": {"@review/runtime": "2.0.0"}},
                "node_modules/@review/runtime": {"version": "2.0.0"}}
    _write(admin / "package.json", json.dumps(manifest))
    _write(admin / "package-lock.json", json.dumps({"lockfileVersion": 3, "packages": packages}))
    for key, entry in packages.items():
        if not key:
            continue
        metadata = {"name": key.removeprefix("node_modules/"), "version": entry["version"]}
        _write(admin / key / "package.json", json.dumps(metadata))
        _write(admin / key / "index.js", "module.exports = 'locked-only';\n")
    return admin


def _directory_alias(path, target):
    """Настоящая Windows junction или Unix symlink, исключительно внутри tmp_path."""
    if os.name == "nt":
        result = subprocess.run(["cmd", "/d", "/c", "mklink", "/J", str(path), str(target)],
                                capture_output=True, text=True, check=False, timeout=20)
        assert result.returncode == 0, result.stdout + result.stderr
        assert path.is_junction()
    else:
        path.symlink_to(target, target_is_directory=True)
        assert path.is_symlink()


@pytest.mark.parametrize("location", ["wiki", "admin", "scope", "modules", "package", "descendant"])
def test_directory_aliases_fail_before_any_materialization(tmp_path, monkeypatch, location):
    """Недостающий охват: alias промежуточного каталога, а не только пакета/потомка."""
    source, target = tmp_path / "source", tmp_path / "copy"
    admin = _dependencies(source)
    paths = {"wiki": source / "wiki", "admin": admin,
             "scope": admin / "node_modules/@review", "modules": admin / "node_modules",
             "package": admin / "node_modules/jsdom", "descendant": admin / "node_modules/jsdom/lib"}
    alias = paths[location]
    if location == "descendant":
        _write(alias / "runtime.js", "module.exports = 1;\n")
    # Scope-target остаётся внутри node_modules: обычный resolve().is_relative_to
    # этого не отличает от настоящего каталога.
    relocated = (alias.parent / "review-scope-storage") if location == "scope" else source / "review-storage"
    alias.rename(relocated)
    _directory_alias(alias, relocated)
    monkeypatch.setattr(run_offline, "ROOT", source)
    try:
        with pytest.raises(RuntimeError, match="Node-зависимост"):
            run_offline._copy_node_dependencies(target)
        assert not (target / "wiki/admin/node_modules").exists()
    finally:
        if os.name == "nt":
            alias.rmdir()
        else:
            alias.unlink()


def test_clean_child_cannot_use_ancestor_extraneous_optional_runtime(tmp_path, monkeypatch):
    """NODE_PATH=unset недостаточно: Node по умолчанию обходит ancestor node_modules."""
    source = tmp_path / "source"
    admin = _dependencies(source)
    _write(admin / "node_modules/jsdom/index.js", """
try { module.exports = require('review-optional-runtime'); }
catch (error) { if (error.code !== 'MODULE_NOT_FOUND') throw error; module.exports = 'without-optional'; }
""")
    _write(source / "node_modules/review-optional-runtime/index.js",
           "module.exports = 'wrong-checkout-ancestor';\n")
    _write(source / "tests/run_offline.py", (ROOT / "tests/run_offline.py").read_text(encoding="utf-8"))
    _write(source / "portal/__init__.py", "")
    _write(source / "portal/env_file.py", "")
    _write(source / "tests/probe.py", """
import os, subprocess
from pathlib import Path
import run_offline
assert Path(__file__).resolve().is_relative_to(run_offline.ROOT)
assert 'NODE_PATH' not in os.environ and 'NODE_OPTIONS' not in os.environ
program = '''
const assert = require('node:assert/strict');
const path = require('node:path');
const file = require.resolve('jsdom', {paths:[path.join(process.argv[1],'wiki/admin')]});
assert.ok(file.startsWith(path.join(process.argv[1],'wiki/admin/node_modules') + path.sep));
assert.equal(require(file), 'without-optional', 'Запрещён fallback к extraneous другого checkout');
'''
subprocess.run(['node', '-e', program, str(run_offline.ROOT)], check=True, timeout=30)
""")
    (source / "scratch").mkdir()
    listed = ["wiki/admin/package.json", "wiki/admin/package-lock.json", "tests/run_offline.py",
              "tests/probe.py", "portal/__init__.py", "portal/env_file.py"]
    execute = subprocess.run

    def controlled_run(argv, **kwargs):
        if argv[:2] == ["git", "ls-files"]:
            return SimpleNamespace(stdout=("\0".join(listed) + "\0").encode())
        return execute(argv, **kwargs)

    monkeypatch.setattr(run_offline, "ROOT", source)
    monkeypatch.setattr(subprocess, "run", controlled_run)
    assert run_offline.run_clean_tree(["--script", "tests/probe.py"]) == 0


def test_real_jsdom_optional_canvas_cannot_escape_the_copy(tmp_path, monkeypatch):
    """Та же ancestor-ошибка в настоящем jsdom, без замены его исходного кода."""
    source = tmp_path / "source"
    run_offline._copy_node_dependencies(source)
    for name in ("package.json", "package-lock.json"):
        _write(source / "wiki/admin" / name, (ROOT / "wiki/admin" / name).read_text(encoding="utf-8"))
    _write(source / "node_modules/@napi-rs/canvas/index.js",
           "module.exports = { independentReviewMarker: 'ancestor-extraneous' };\n")
    _write(source / "tests/run_offline.py", (ROOT / "tests/run_offline.py").read_text(encoding="utf-8"))
    _write(source / "portal/__init__.py", "")
    _write(source / "portal/env_file.py", "")
    _write(source / "tests/probe.py", """
import subprocess
import run_offline
program = '''
const assert = require('node:assert/strict');
const path = require('node:path');
const filename = require.resolve('jsdom', {paths:[path.join(process.argv[1],'wiki/admin')]});
assert.ok(filename.startsWith(path.join(process.argv[1],'wiki/admin/node_modules') + path.sep));
const {JSDOM} = require(filename);
const dom = new JSDOM('<p>Независимая проба</p>');
assert.equal(dom.window.document.querySelector('p').textContent, 'Независимая проба');
const utils = require(path.join(path.dirname(filename),'jsdom/utils.js'));
assert.equal(utils.Canvas, null, 'Настоящий jsdom не должен загрузить unlocked ancestor canvas');
dom.window.close();
'''
subprocess.run(['node', '-e', program, str(run_offline.ROOT)], check=True, timeout=60)
""")
    (source / "scratch").mkdir()
    listed = ["wiki/admin/package.json", "wiki/admin/package-lock.json", "tests/run_offline.py",
              "tests/probe.py", "portal/__init__.py", "portal/env_file.py"]
    execute = subprocess.run

    def controlled_run(argv, **kwargs):
        if argv[:2] == ["git", "ls-files"]:
            return SimpleNamespace(stdout=("\0".join(listed) + "\0").encode())
        return execute(argv, **kwargs)

    monkeypatch.setattr(run_offline, "ROOT", source)
    monkeypatch.setattr(subprocess, "run", controlled_run)
    assert run_offline.run_clean_tree(["--script", "tests/probe.py"]) == 0

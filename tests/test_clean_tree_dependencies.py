"""Авторские регрессии locked Node-зависимостей без сети и чужого исходного кода."""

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


def _synthetic_dependencies(root):
    """Минимальная установленная цепочка; пакет вне lock не должен копироваться."""
    admin = root / "wiki/admin"
    manifest = {"devDependencies": {"jsdom": "1.0.0"}}
    packages = {"": manifest,
                "node_modules/jsdom": {"version": "1.0.0", "dependencies": {"nested": "2.0.0"}},
                "node_modules/jsdom/node_modules/nested": {"version": "2.0.0"}}
    _write(admin / "package.json", json.dumps(manifest))
    _write(admin / "package-lock.json", json.dumps({"lockfileVersion": 3, "packages": packages}))
    for name, entry in packages.items():
        if name:
            package_name = name.rsplit("node_modules/", 1)[-1]
            _write(admin / name / "package.json", json.dumps({"name": package_name,
                                                             "version": entry["version"]}))
            _write(admin / name / "index.js", "module.exports = 'synthetic-only';\n")
    _write(admin / "node_modules/extraneous/index.js", "throw Error('Не должен исполняться');\n")
    return admin


def test_only_locked_runtime_closure_is_materialized(tmp_path, monkeypatch):
    source, target = tmp_path / "source", tmp_path / "copy"
    admin = _synthetic_dependencies(source)
    monkeypatch.setattr(run_offline, "ROOT", source)
    run_offline._copy_node_dependencies(target)
    installed = target / "wiki/admin/node_modules"
    assert (installed / "jsdom/package.json").read_bytes() == (admin / "node_modules/jsdom/package.json").read_bytes()
    assert (installed / "jsdom/node_modules/nested/package.json").is_file()
    assert not (installed / "extraneous").exists()


@pytest.mark.parametrize("defect", ["missing", "version", "manifest", "link"])
def test_dependency_defects_fail_explicitly_before_child(tmp_path, monkeypatch, defect):
    source, target = tmp_path / "source", tmp_path / "copy"
    admin = _synthetic_dependencies(source)
    manifest = admin / "node_modules/jsdom/package.json"
    if defect == "missing":
        manifest.rename(manifest.with_suffix(".saved"))
    if defect == "version":
        _write(manifest, json.dumps({"name": "jsdom", "version": "99.0.0"}))
    if defect == "manifest":
        _write(admin / "package.json", json.dumps({"devDependencies": {"jsdom": "99.0.0"}}))
    if defect == "link":
        lock = json.loads((admin / "package-lock.json").read_text(encoding="utf-8"))
        lock["packages"]["node_modules/jsdom"]["link"] = True
        _write(admin / "package-lock.json", json.dumps(lock))
    monkeypatch.setattr(run_offline, "ROOT", source)
    with pytest.raises(RuntimeError, match="Node-зависимост"):
        run_offline._copy_node_dependencies(target)
    assert not (target / "wiki/admin/node_modules").exists()


def test_real_jsdom_resolves_and_executes_from_the_copy(tmp_path):
    run_offline._copy_node_dependencies(tmp_path)
    program = """
const assert = require('node:assert/strict');
const path = require('node:path');
const root = process.argv[1];
const filename = require.resolve('jsdom', {paths:[path.join(root, 'wiki/admin')]});
assert.ok(filename.startsWith(path.join(root, 'wiki/admin/node_modules') + path.sep));
const {JSDOM} = require(filename);
const dom = new JSDOM('<p>Из чистой копии</p>');
assert.equal(dom.window.document.querySelector('p').textContent, 'Из чистой копии');
dom.window.close();
console.log('locked jsdom: OK');
"""
    result = subprocess.run(["node", "-e", program, str(tmp_path)], cwd=tmp_path,
                            capture_output=True, text=True, encoding="utf-8", check=False,
                            env={name: value for name, value in os.environ.items()
                                 if name not in {"NODE_PATH", "NODE_OPTIONS"}}, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.strip() == "locked jsdom: OK"


def test_clean_tree_selects_copied_code_and_locked_dependencies(tmp_path, monkeypatch):
    """Запускается настоящий дочерний runner, не подмена pytest или Node-resolver."""
    source = tmp_path / "project"
    _synthetic_dependencies(source)
    _write(source / "tests/run_offline.py", (ROOT / "tests/run_offline.py").read_text(encoding="utf-8"))
    _write(source / "portal/__init__.py", "")
    _write(source / "portal/env_file.py", "")
    _write(source / "copied_product.py", "VALUE = 'clean-copy'\n")
    report = tmp_path / "probe.json"
    probe = f"""
import json, os, sqlite3, subprocess, sys
from pathlib import Path
import copied_product
import run_offline
root = run_offline.ROOT
assert root != Path({str(source)!r})
assert copied_product.VALUE == 'clean-copy'
assert Path(copied_product.__file__).is_relative_to(root)
assert not (root / 'data/nst.db').exists()
assert 'NODE_PATH' not in os.environ
assert 'NODE_OPTIONS' not in os.environ
assert 'SYNTHETIC_API_KEY' not in os.environ
with __import__('contextlib').closing(sqlite3.connect(':memory:')) as connection:
    try:
        connection.execute('attach ? as forbidden', (str(root / 'synthetic.db'),))
    except PermissionError:
        pass
    else:
        raise AssertionError('Защита SQLite ATTACH не унаследована')
program = "const p=require('node:path'); console.log(require.resolve('jsdom',{{paths:[p.join(process.argv[1],'wiki/admin')]}}));"
resolved = subprocess.check_output(['node', '-e', program, str(root)], text=True).strip()
assert Path(resolved).is_relative_to(root / 'wiki/admin/node_modules')
subprocess.run([sys.executable, '-B', '-c', "import os; assert os.environ.get('NST_RUN_LIVE_TESTS') == '0'; assert 'SYNTHETIC_API_KEY' not in os.environ"], check=True)
Path({str(report)!r}).write_text(json.dumps({{'root':str(root),'resolved':resolved}}), encoding='utf-8')
"""
    _write(source / "tests/probe.py", probe)
    (source / "scratch").mkdir()
    listed = ["tests/run_offline.py", "tests/probe.py", "portal/__init__.py",
              "portal/env_file.py", "copied_product.py", "wiki/admin/package.json",
              "wiki/admin/package-lock.json"]
    execute = subprocess.run

    def local_run(argv, **kwargs):
        if argv[:2] == ["git", "ls-files"]:
            return SimpleNamespace(stdout=("\0".join(listed) + "\0").encode("utf-8"))
        # Если случайно импортируется исходный checkout, это значение сломает пробу.
        _write(source / "copied_product.py", "VALUE = 'wrong-checkout'\n")
        return execute(argv, **kwargs)

    monkeypatch.setattr(run_offline, "ROOT", source)
    monkeypatch.setattr(subprocess, "run", local_run)
    monkeypatch.setenv("NODE_PATH", str(tmp_path / "wrong-node-modules"))
    monkeypatch.setenv("NODE_OPTIONS", "--require=не-должен-загрузиться.cjs")
    monkeypatch.setenv("SYNTHETIC_API_KEY", "synthetic-placeholder-not-a-secret")
    assert run_offline.run_clean_tree(["--script", "tests/probe.py"]) == 0
    assert json.loads(report.read_text(encoding="utf-8"))["root"] != str(source)


def test_ci_installs_locked_dom_dependencies_before_offline_tests():
    workflow = (ROOT / ".github/workflows/checks.yml").read_text(encoding="utf-8")
    offline = workflow.split("  offline:", 1)[1].split("  browser:", 1)[0]
    command = "npm --prefix wiki/admin ci --ignore-scripts"
    assert command in offline
    assert offline.index(command) < offline.index("python -B tests/run_offline.py")


def test_locked_jsdom_closure_has_versions_and_integrity():
    """Lock остаётся единственным источником версий для чистой установки CI."""
    admin = ROOT / "wiki/admin"
    package = json.loads((admin / "package.json").read_text(encoding="utf-8"))
    packages = json.loads((admin / "package-lock.json").read_text(encoding="utf-8"))["packages"]
    assert package["devDependencies"]["jsdom"] == packages[""]["devDependencies"]["jsdom"]
    pending, checked = ["jsdom"], set()
    while pending:
        name = pending.pop()
        if name in checked:
            continue
        checked.add(name)
        entry = packages["node_modules/" + name]
        assert entry["version"] and entry["resolved"].startswith("https://registry.npmjs.org/")
        assert entry["integrity"].startswith("sha512-")
        assert not entry.get("link")
        pending.extend(entry.get("dependencies", {}))

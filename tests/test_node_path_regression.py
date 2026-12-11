"""Настоящие clean-child Node/ESM/jsdom и вложенные вызовы без внешних пакетов."""

import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
import run_offline

ROOT = Path(__file__).resolve().parents[1]
PROBE = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {pathToFileURL} = require('node:url');
const {createRequire} = require('node:module');
const [root, outside, marker] = process.argv.slice(2);
const missing = action => assert.throws(action, {code:'MODULE_NOT_FOUND'});
(async () => {
  const filename = require.resolve('jsdom', {paths:[path.join(root, 'wiki/admin')]});
  assert.ok(filename.startsWith(path.join(root, 'wiki/admin/node_modules') + path.sep));
  const {JSDOM} = require(filename);
  const dom = new JSDOM('<p>Настоящий дочерний jsdom</p>');
  assert.equal(dom.window.document.querySelector('p').textContent, 'Настоящий дочерний jsdom');
  assert.equal(require(path.join(path.dirname(filename), 'jsdom/utils.js')).Canvas, null);
  dom.window.close();
  missing(() => require('node-path-ancestor'));
  missing(() => require.resolve('node-path-ancestor'));
  missing(() => require.resolve('node-path-ancestor', {paths:[outside]}));
  missing(() => require(path.join(outside, 'outside.cjs')));
  missing(() => createRequire(path.join(outside, 'entry.cjs'))('node-path-ancestor'));
  await assert.rejects(import(pathToFileURL(path.join(outside, 'outside.mjs'))), {code:'MODULE_NOT_FOUND'});
  await assert.rejects(import('node-path-ancestor'), error =>
    error.code === 'MODULE_NOT_FOUND' || error.code === 'ERR_MODULE_NOT_FOUND');
  assert.equal(fs.existsSync(marker), false, 'Чужой модуль не должен исполняться');
  console.log('jsdom/cjs/esm: OK');
})().catch(error => {console.error(error);process.exitCode = 1;});
"""
ENTRY = r"""
const assert = require('node:assert/strict');
const path = require('node:path');
const cp = require('node:child_process');
const [mode, root, outside, marker] = process.argv.slice(2);
const filename = path.join(root, 'tests/nested.cjs');
const argv = [filename, root, outside, marker];
const options = {cwd:root, env:{}, encoding:'utf8'};
function check(stdout) {assert.equal(stdout.trim(), 'jsdom/cjs/esm: OK');}
if (mode === 'execFileSync') check(cp.execFileSync(process.execPath, argv, options));
if (mode === 'spawnSync') {
  const result = cp.spawnSync(process.execPath, argv, options);
  assert.equal(result.status, 0, result.stderr); check(result.stdout);
}
if (mode === 'execFile') cp.execFile(process.execPath, argv, options, (error, stdout, stderr) => {
  assert.ifError(error); assert.equal(stderr, ''); check(stdout);
});
if (mode === 'spawn' || mode === 'fork') {
  const child = mode === 'spawn' ? cp.spawn(process.execPath, argv, options)
    : cp.fork(filename, argv.slice(1), {...options, execArgv:[], silent:true});
  let stdout = '', stderr = '';
  child.stdout.on('data', data => {stdout += data;});
  child.stderr.on('data', data => {stderr += data;});
  child.on('error', error => {throw error;});
  child.on('exit', code => {assert.equal(code, 0, stderr); check(stdout);});
}
if (mode === 'worker') {
  const {Worker} = require('node:worker_threads');
  const worker = new Worker(filename, {env:{}, execArgv:[], argv:argv.slice(1), stdout:true, stderr:true});
  let stdout = '', stderr = '';
  worker.stdout.on('data', data => {stdout += data;});
  worker.stderr.on('data', data => {stderr += data;});
  worker.on('error', error => {throw error;});
  worker.on('exit', code => {assert.equal(code, 0, stderr); check(stdout);});
}
"""

API_PROBE = r"""
const assert = require('node:assert/strict');
const path = require('node:path');
const cp = require('node:child_process');
const {promisify} = require('node:util');
const {Worker, SHARE_ENV} = require('node:worker_threads');
const [mode, root] = process.argv.slice(2);
const childFile = path.join(root, 'api-child.cjs');
function worker(options) {return new Promise((resolve, reject) => {
  const child = new Worker(childFile, options);
  child.once('message', resolve); child.once('error', reject);
});}
(async () => {
  if (mode === 'NODE-PATH-API-01-execFile-promisify') {
    const pending = promisify(cp.execFile)(process.execPath, [childFile],
      {env:{API_VALUE:'execFile'}, encoding:'utf8'});
    assert.ok(pending.child);
    const result = await pending;
    assert.deepEqual(Object.keys(result).sort(), ['stderr', 'stdout']);
    assert.equal(JSON.parse(result.stdout).value, 'execFile');
    assert.equal(result.stderr, '');
  }
  if (mode === 'NODE-PATH-API-02-exec-promisify') {
    const pending = promisify(cp.exec)('"' + process.execPath + '" "' + childFile + '"',
      {env:{API_VALUE:'exec'}, encoding:'utf8'});
    assert.ok(pending.child);
    const result = await pending;
    assert.deepEqual(Object.keys(result).sort(), ['stderr', 'stdout']);
    assert.equal(JSON.parse(result.stdout).value, 'exec'); assert.equal(result.stderr, '');
  }
  if (mode === 'NODE-PATH-API-03-worker-inherit-execArgv') {
    const result = await worker({env:{}, argv:[]});
    assert.equal(result.conditions, true);
  }
  if (mode === 'NODE-PATH-API-04-worker-SHARE_ENV') {
    process.env.API_VALUE = 'shared-parent';
    const result = await worker({env:SHARE_ENV, execArgv:[]});
    assert.equal(result, 'shared-parent');
    assert.equal(process.env.API_SHARED_RESULT, 'shared-child');
  }
  if (mode === 'NODE-PATH-API-05-fork-absent-args') {
    const child = cp.fork(path.join(root, 'api-fork.cjs'), undefined,
      {env:{API_VALUE:'fork-absent'}, execArgv:[], silent:true});
    const result = await new Promise((resolve, reject) => {
      child.once('message', resolve); child.once('error', reject);
    });
    assert.deepEqual(result.argv, []); assert.equal(result.value, 'fork-absent');
    child.disconnect();
  }
  console.log(mode + ': OK');
})().catch(error => {console.error(error);process.exitCode=1;});
"""


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.mark.parametrize("mode", ["direct", "python-child", "execFileSync", "spawnSync",
                                  "execFile", "spawn", "fork", "worker"])
def test_real_clean_node_and_nested_calls_reject_outside_modules(tmp_path, monkeypatch, mode):
    """Исполняется настоящий copied runner и locked jsdom; poison только synthetic."""
    source = tmp_path / "source"
    run_offline._copy_node_dependencies(source)
    for name in ("package.json", "package-lock.json"):
        _write(source / "wiki/admin" / name, (ROOT / "wiki/admin" / name).read_text(encoding="utf-8"))
    marker = tmp_path / "must-not-execute.txt"
    poison = f"require('node:fs').writeFileSync({json.dumps(str(marker))}, 'executed');\n"
    _write(source / "node_modules/node-path-ancestor/index.js", poison)
    _write(source / "outside.cjs", poison)
    _write(source / "outside.mjs", f"import fs from 'node:fs'; fs.writeFileSync({json.dumps(str(marker))}, 'executed');\n")
    _write(source / "tests/run_offline.py", (ROOT / "tests/run_offline.py").read_text(encoding="utf-8"))
    _write(source / "portal/__init__.py", "")
    _write(source / "portal/env_file.py", "")
    _write(source / "tests/nested.cjs", PROBE)
    _write(source / "tests/entry.cjs", ENTRY)
    program = f"""
import os
import subprocess
import sys
import run_offline
assert 'NODE_PATH' not in os.environ and 'NODE_OPTIONS' not in os.environ
root = str(run_offline.ROOT)
argv = ['node', 'tests/nested.cjs', root, {str(source)!r}, {str(marker)!r}]
if {mode!r} not in ('direct', 'python-child'):
    argv = ['node', 'tests/entry.cjs', {mode!r}, root, {str(source)!r}, {str(marker)!r}]
if {mode!r} == 'python-child':
    code = 'import subprocess; subprocess.run(' + repr(argv) + ', check=True, timeout=90)'
    argv = [sys.executable, '-B', '-c', code]
subprocess.run(argv, check=True, timeout=120)
"""
    _write(source / "tests/probe.py", program)
    (source / "scratch").mkdir()
    listed = ["wiki/admin/package.json", "wiki/admin/package-lock.json", "tests/run_offline.py",
              "tests/nested.cjs", "tests/entry.cjs", "tests/probe.py", "portal/__init__.py",
              "portal/env_file.py"]
    execute = subprocess.run

    def controlled_run(argv, **kwargs):
        if argv[:2] == ["git", "ls-files"]:
            return SimpleNamespace(stdout=("\0".join(listed) + "\0").encode())
        return execute(argv, **kwargs)

    monkeypatch.setattr(run_offline, "ROOT", source)
    monkeypatch.setattr(subprocess, "run", controlled_run)
    assert run_offline.run_clean_tree(["--script", "tests/probe.py"]) == 0
    assert not marker.exists()


@pytest.mark.parametrize("mode", [
    "NODE-PATH-API-01-execFile-promisify",
    "NODE-PATH-API-02-exec-promisify",
    "NODE-PATH-API-03-worker-inherit-execArgv",
    "NODE-PATH-API-04-worker-SHARE_ENV",
    "NODE-PATH-API-05-fork-absent-args",
])
def test_guarded_node_api_compatibility(tmp_path, mode):
    """Проверяет пять исправлений совместимости в изолированной копии Node."""
    root = tmp_path / "api-compat"
    root.mkdir()
    # В общем clean-tree прогоне вложенная копия проходит ту же проверку зависимостей.
    run_offline._copy_node_dependencies(root)
    _write(root / "guard.cjs", (ROOT / "tests/node_runtime_guard.cjs").read_text(encoding="utf-8"))
    _write(root / "api-probe.cjs", API_PROBE)
    _write(tmp_path / "outside.cjs", "throw new Error('Внешний модуль исполнился');\n")
    _write(root / "api-child.cjs", """const {parentPort, isMainThread} = require('node:worker_threads');
require('node:assert/strict').throws(() => require('../outside.cjs'), {code:'MODULE_NOT_FOUND'});
const data = {value: process.env.API_VALUE || null,
              conditions: process.execArgv.includes('--conditions=review-condition')};
if (isMainThread) process.stdout.write(JSON.stringify(data));
else {
  if (process.env.API_VALUE === 'shared-parent') {
    process.env.API_SHARED_RESULT = 'shared-child';
    parentPort.postMessage(process.env.API_VALUE);
  } else parentPort.postMessage(data);
}
""")
    _write(root / "api-fork.cjs", "require('node:assert/strict').throws(() => require('../outside.cjs'), {code:'MODULE_NOT_FOUND'}); process.send({argv:process.argv.slice(2), value:process.env.API_VALUE});\n")
    env = dict(os.environ)
    for name in list(env):
        if name.upper() in {"NODE_OPTIONS", "NODE_PATH", "NST_TEST_NODE_ROOT"}:
            env.pop(name)
    env["NST_TEST_NODE_ROOT"] = str(root)
    argv = ["node", "--conditions=review-condition"]
    # В clean-tree runner сам передаёт preload вложенной копии; подключаем его один раз.
    if not os.environ.get("NST_TEST_NODE_ROOT"):
        argv.extend(["--no-global-search-paths", "--require", str(root / "guard.cjs")])
    result = subprocess.run([
        *argv, str(root / "api-probe.cjs"), mode, str(root),
    ], cwd=root, env=env, capture_output=True, text=True, encoding="utf-8", timeout=40, check=False)
    assert result.returncode == 0, result.stdout + result.stderr

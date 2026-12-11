"""Staging и rollback-backup не выходят из workspace; восстановление не ослаблено."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import build_search_page
from portal import file_publish, release

ROOT = Path(__file__).resolve().parents[1]


def test_search_staging_and_backup_work_at_guarded_workspace_root(tmp_path, source_db):
    workspace = tmp_path / 'workspace'
    workspace.mkdir()
    database = workspace / 'input.db'
    release.snapshot_database(source_db, database)
    quotes = workspace / 'quotes.json'
    quotes.write_text('[]', encoding='utf-8')
    before = {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in (database, quotes)}
    environment = release.build_environment(workspace, offline=True)
    program = f'''
import sys
import tempfile
from pathlib import Path
sys.path.insert(0, {str(ROOT)!r})
from build_search_page import build_page
root = Path({str(workspace)!r})
try:
    tempfile.mkdtemp(prefix='.forbidden-sibling-', dir=root.parent)
except PermissionError:
    pass
else:
    raise AssertionError('исходный sibling-баг прошёл guard')
for _ in range(2):
    build_page(root, db_path=root / 'input.db', quotes_path=root / 'quotes.json')
'''
    process = subprocess.run([sys.executable, '-B', '-X', 'utf8', '-c', program], cwd=workspace,
                             env=environment, capture_output=True, text=True, encoding='utf-8', check=False)
    assert process.returncode == 0, process.stdout + process.stderr
    manifest = json.loads((workspace / '.nst-search-manifest.json').read_text(encoding='utf-8'))
    assert all((workspace / name).is_file() for name in manifest['files'])
    assert before == {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in before}
    assert not any(path.is_dir() for path in workspace.glob('.nst-search-*'))
    assert not list(workspace.glob('.workspace-backup-*'))
    assert not list(tmp_path.glob('.forbidden-sibling-*'))


@pytest.mark.parametrize('failure', ['backup-copy', 'publish', 'restore'])
def test_explicit_backup_preserves_copy_and_failed_rollback_contract(tmp_path, monkeypatch, failure):
    staged, target = tmp_path / 'staged', tmp_path / 'workspace'
    staged.mkdir()
    target.mkdir()
    for name in ('a.html', 'b.html', 'c.html'):
        (staged / name).write_text(f'новый {name}', encoding='utf-8')
        (target / name).write_text(f'старый {name}', encoding='utf-8')
    before = {path.name: path.read_bytes() for path in target.iterdir()}
    copy, replace = shutil.copy2, Path.replace
    restoring = False

    def fail_publish(path, destination):
        nonlocal restoring
        if failure != 'backup-copy' and Path(destination) == target / 'c.html':
            restoring = True
            raise OSError('отказ переключения')
        return replace(path, destination)

    def fail_copy(source, destination, *args, **kwargs):
        if failure == 'backup-copy' and Path(source) == target / 'a.html':
            raise OSError('отказ копирования backup')
        if failure == 'restore' and restoring and Path(destination) == target / 'b.html':
            raise OSError('отказ восстановления')
        return copy(source, destination, *args, **kwargs)

    monkeypatch.setattr(Path, 'replace', fail_publish)
    monkeypatch.setattr(file_publish.shutil, 'copy2', fail_copy)
    with pytest.raises(RuntimeError if failure == 'restore' else OSError) as failed:
        file_publish.replace_files(staged, target, set(before), set(), '.manifest.json', backup_parent=target)
    backups = list(target.glob('.workspace-backup-*'))
    if failure == 'restore':
        saved, = backups
        assert str(saved) in str(failed.value)
        assert 'резервная копия сохранена' in str(failed.value)
        assert {path.name: path.read_bytes() for path in saved.iterdir()} == before
        assert (target / 'a.html').read_bytes() == before['a.html']
        assert (target / 'b.html').read_text(encoding='utf-8') == 'новый b.html'
    else:
        assert not backups
        assert {path.name: path.read_bytes() for path in target.iterdir()} == before


@pytest.mark.parametrize('location', ['staged', 'file', 'unsafe-name', 'junction'])
def test_backup_parent_preflight_does_not_touch_target(tmp_path, monkeypatch, location):
    staged, target = tmp_path / 'staged', tmp_path / 'target'
    staged.mkdir()
    target.mkdir()
    (staged / 'index.html').write_text('новая', encoding='utf-8')
    (target / 'index.html').write_text('старая', encoding='utf-8')
    parent = {'staged': staged / 'nested', 'file': target / 'index.html' / 'nested',
              'unsafe-name': tmp_path / 'NUL.txt', 'junction': tmp_path / 'linked'}[location]
    if location == 'junction':
        is_link = release._is_link
        monkeypatch.setattr(release, '_is_link', lambda path: path == parent or is_link(path))
    with pytest.raises(ValueError):
        file_publish.replace_files(staged, target, {'index.html'}, set(), '.manifest.json', backup_parent=parent)
    assert [path.name for path in target.iterdir()] == ['index.html']
    assert (target / 'index.html').read_text(encoding='utf-8') == 'старая'
    assert (staged / 'index.html').read_text(encoding='utf-8') == 'новая'


@pytest.mark.parametrize('backup_mode', ['default', 'explicit'])
def test_case_only_ownership_refuses_before_publishing(tmp_path, backup_mode):
    staged, target = tmp_path / 'staged', tmp_path / 'target'
    staged.mkdir()
    target.mkdir()
    (staged / 'App.js').write_bytes(b'new')
    (target / 'app.js').write_bytes(b'old-owned')
    before_staged = {path.relative_to(staged).as_posix(): path.read_bytes()
                     for path in staged.rglob('*') if path.is_file()}
    before_target = {path.relative_to(target).as_posix(): path.read_bytes()
                     for path in target.rglob('*') if path.is_file()}
    backup_parent = target / 'recovery'
    options = {'backup_parent': backup_parent} if backup_mode == 'explicit' else {}

    with pytest.raises(ValueError, match='регистр'):
        file_publish.replace_files(staged, target, {'App.js'}, {'app.js'}, '.manifest.json', **options)

    assert before_staged == {path.relative_to(staged).as_posix(): path.read_bytes()
                             for path in staged.rglob('*') if path.is_file()}
    assert before_target == {path.relative_to(target).as_posix(): path.read_bytes()
                             for path in target.rglob('*') if path.is_file()}
    assert not backup_parent.exists()
    assert not list(tmp_path.glob('.target-backup-*'))


@pytest.mark.parametrize('name', ['bad.', 'bad '])
def test_backup_parent_rejects_original_trailing_dot_or_space_before_mkdir(
        tmp_path, monkeypatch, name):
    staged, target = tmp_path / 'staged', tmp_path / 'target'
    staged.mkdir()
    target.mkdir()
    (staged / 'index.html').write_bytes(b'new')
    (target / 'index.html').write_bytes(b'old')
    before_staged = {path.relative_to(staged).as_posix(): path.read_bytes()
                     for path in staged.rglob('*') if path.is_file()}
    before_target = {path.relative_to(target).as_posix(): path.read_bytes()
                     for path in target.rglob('*') if path.is_file()}

    def forbidden(*args, **kwargs):
        pytest.fail('mkdir вызван до проверки исходного компонента backup_parent')

    monkeypatch.setattr(Path, 'mkdir', forbidden)
    with pytest.raises(ValueError):
        file_publish.replace_files(staged, target, {'index.html'}, set(), '.manifest.json',
                                   backup_parent=tmp_path / name)

    assert before_staged == {path.relative_to(staged).as_posix(): path.read_bytes()
                             for path in staged.rglob('*') if path.is_file()}
    assert before_target == {path.relative_to(target).as_posix(): path.read_bytes()
                             for path in target.rglob('*') if path.is_file()}


@pytest.mark.parametrize('failure', ['staging', 'publish', 'restore'])
def test_search_failure_cleans_new_output_but_keeps_failed_restore_backup(tmp_path, monkeypatch, failure):
    output = tmp_path / 'bundle'
    index = {'version': 1, 'counts': dict.fromkeys(('player', 'tournament', 'article', 'quote'), 0), 'items': []}
    monkeypatch.setattr(build_search_page, 'build_index', lambda *args: index)
    options = {'db_path': tmp_path / 'input.db', 'quotes_path': tmp_path / 'quotes.json'}
    before = None
    if failure == 'restore':
        build_search_page.build_page(output, **options)
        before = {path.relative_to(output): path.read_bytes() for path in output.rglob('*') if path.is_file()}
        index['items'].append({'маркер': 'новый индекс'})
    write, replace, copy = Path.write_bytes, Path.replace, shutil.copy2
    restoring = False

    def fail_write(path, data):
        if failure == 'staging' and path.name == 'search.css':
            raise OSError('отказ записи staging')
        return write(path, data)

    def fail_publish(path, destination):
        nonlocal restoring
        if Path(destination) == output / build_search_page.MANIFEST:
            restoring = True
            raise OSError('отказ манифеста')
        return replace(path, destination)

    def fail_restore(source, destination, *args, **kwargs):
        if failure == 'restore' and restoring and Path(destination) == output / 'search.html':
            raise OSError('отказ восстановления поиска')
        return copy(source, destination, *args, **kwargs)

    monkeypatch.setattr(Path, 'write_bytes', fail_write)
    monkeypatch.setattr(Path, 'replace', fail_publish)
    monkeypatch.setattr(file_publish.shutil, 'copy2', fail_restore)
    with pytest.raises(RuntimeError if failure == 'restore' else OSError) as failed:
        build_search_page.build_page(output, **options)
    if failure == 'restore':
        saved, = output.glob('.bundle-backup-*')
        assert str(saved) in str(failed.value)
        assert all(((saved / name) if (saved / name).exists() else (output / name)).read_bytes() == data
                   for name, data in before.items())
        assert not any(path.is_dir() for path in output.glob('.nst-search-*'))
    else:
        assert not output.exists()

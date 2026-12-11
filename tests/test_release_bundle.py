"""Цельный релиз: защищённые входы, контрольные суммы и Windows-совместимый откат."""

import hashlib
import json
import os
import re
import sqlite3
import subprocess
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

import pytest

import build_all
from portal import file_publish, release


def tree_bytes(directory):
    return {name: path.read_bytes() for name, path in release.files_in(directory).items()}


def test_release_includes_archive_pages_assets_and_fresh_player_directory():
    assert {'search.html', 'timeline.html'} <= set(build_all.PAGES)
    assert {'search.js', 'search.css', 'player-pages.css', 'timeline.css', 'avatars.js'} <= set(build_all.ASSETS)
    assert 'player' in build_all.BUNDLE_DIRECTORIES
    assert {'search-index.json', '.nst-search-manifest.json'} <= set(build_all.GENERATED_FILES)
    assert 'search-index.json' not in build_all.PAGES


def database(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    connection.executescript((Path(build_all.__file__).parent / 'db/schema.sql').read_text(encoding='utf-8'))
    connection.execute("insert into incoming(batch, source, payload, fetched_at) values ('fixture', 'fixture', '{}', '2026-01-01')")
    connection.commit()
    connection.close()


GENERATOR = '''"""Тестовый генератор пишет только по __file__ и cwd своей копии."""
import hashlib
import json
import os
import socket
import sqlite3
from pathlib import Path

root = Path(__file__).resolve().parent
assert root == Path.cwd()
assert not (root / '.env').exists()
assert not (root / '.env.example').exists()
assert not os.environ.get('VK_API_TOKEN')
assert not os.environ.get('NST_EDITOR_TOKEN')
assert not os.environ.get('NST_POSTGRES_URL')
assert not os.environ.get('NST_DB_PATH')
assert not (root / 'search.html').exists()
assert not (root / 'timeline.html').exists()
assert not (root / 'search-index.json').exists()
assert not (root / '.nst-search-manifest.json').exists()
assert not (root / 'player').exists()
try:
    socket.getaddrinfo('example.invalid', 443)
except OSError as error:
    assert 'отключена' in str(error)
else:
    raise AssertionError('сеть не заблокирована')
connection = sqlite3.connect(root / 'data/nst.db')
connection.execute("update incoming set payload = ?", (json.dumps({'review': 1}),))
connection.commit()
connection.close()
(root / 'index.html').write_text('новая главная site-data/new.json', encoding='utf-8')
Path('queue.html').write_text('новая очередь', encoding='utf-8')
Path('nekketsu_master_table.json').write_text('{"новая":true}', encoding='utf-8')
(root / 'audio').mkdir(exist_ok=True)
(root / 'audio/playlist.json').write_text('{}', encoding='utf-8')
(root / 'audio/playlist-manifest.js').write_text('window.playlist={}', encoding='utf-8')
(root / 'site-data').mkdir()
(root / 'site-data/new.json').write_text('{}', encoding='utf-8')
index = b'{"version":1,"items":[]}'
index_name = 'site-data/search-' + hashlib.sha256(index).hexdigest() + '.json'
(root / index_name).write_bytes(index)
(root / 'search.html').write_text('<main data-index-url="' + index_name + '"></main>', encoding='utf-8')
(root / 'timeline.html').write_text('новая хронология', encoding='utf-8')
(root / 'player').mkdir()
(root / 'player/fixture.html').write_text('новый игрок', encoding='utf-8')
(root / 'wiki/index.html').write_text('новая вики', encoding='utf-8')
(root / 'wiki/catalog-index.json').write_text('[]', encoding='utf-8')
(root / 'wiki/search-index.json').write_text('[]', encoding='utf-8')
(root / 'wiki/sitemap.xml').write_text('<urlset/>', encoding='utf-8')
(root / 'wiki/.nst-wiki-manifest.json').write_text(json.dumps({
    'version': 1, 'files': ['index.html', 'catalog-index.json', 'search-index.json', 'sitemap.xml']
}), encoding='utf-8')
'''


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    root = tmp_path / 'source'
    root.mkdir()
    database(root / 'data/nst.db')
    (root / 'generate.py').write_text(GENERATOR, encoding='utf-8')
    for name in ('index.html', 'queue.html', 'search.html', 'timeline.html', 'search-index.json', '.nst-search-manifest.json',
                 'nekketsu_master_table.json', 'avatars.js', 'app.js', 'search.js', 'search.css',
                 'player-pages.css', 'timeline.css'):
        (root / name).write_text(f'прежний {name}', encoding='utf-8')
    (root / '.env.example').write_text('НЕ_СЕКРЕТ=не_копировать', encoding='utf-8')
    for name in ('audio', 'site-data', 'player', 'wiki/assets', 'wiki/admin/assets', 'deploy'):
        (root / name).mkdir(parents=True, exist_ok=True)
    (root / 'site-data/old.json').write_text('прежний чанк', encoding='utf-8')
    (root / 'player/stale.html').write_text('прежний игрок', encoding='utf-8')
    for name in ('wiki/assets/wiki.js', 'wiki/assets/wiki.css', 'wiki/admin/index.html',
                 'wiki/admin/assets/admin.js', 'audio/playlist.json'):
        (root / name).write_text(f'вход {name}', encoding='utf-8')
    for name in ('index.html', 'queue.html', 'acme-basketball.js', 'acme-basketball.css'):
        (root / 'deploy' / name).write_text(f'пользовательское улучшение {name}', encoding='utf-8')
    monkeypatch.setattr(build_all, 'ROOT', root)
    monkeypatch.setattr(build_all, 'DEPLOY_DIR', root / 'deploy')
    monkeypatch.setattr(build_all.store, 'DB_PATH', root / 'data/nst.db')
    monkeypatch.setattr(build_all, 'BUILDERS', (('Тестовый генератор', 'generate.py'),))
    monkeypatch.setattr(build_all, 'PAGES', ('index.html', 'queue.html', 'search.html', 'timeline.html'))
    monkeypatch.setattr(build_all, 'ASSETS', ('avatars.js', 'app.js', 'search.js', 'search.css',
                                           'player-pages.css', 'timeline.css'))
    monkeypatch.setattr(build_all, 'secret', lambda *args: pytest.fail('секреты читать нельзя'))
    return root


def test_prepare_only_never_changes_source_database_queue_or_generated_files(sandbox, monkeypatch):
    root = sandbox
    before = tree_bytes(root)
    source_fingerprint = release.database_fingerprint(root / 'data/nst.db')
    monkeypatch.setenv('VK_API_TOKEN', 'тестовый_маркер_не_секрет')
    monkeypatch.setenv('NST_EDITOR_TOKEN', 'тестовый_маркер_не_секрет')
    monkeypatch.setenv('NST_POSTGRES_URL', 'не_подключаться')
    monkeypatch.setenv('NST_DB_PATH', str(root / 'data/nst.db'))
    result = build_all.build_release(from_store=True, offline=True, prepare_only=True)

    manifest = release.verify_bundle(result.directory)
    assert result.previous is None
    assert result.directory.name.startswith('.deploy-ready-')
    assert manifest['code']['sha256'] and manifest['code']['inputs_sha256']
    assert manifest['source_data'] == source_fingerprint
    assert manifest['data']['sha256'] != source_fingerprint['sha256']
    assert set(manifest['files']) == set(tree_bytes(result.directory)) - {release.MANIFEST_NAME}
    assert manifest['files']['avatars.js']['sha256'] == release.sha256_file(root / 'avatars.js')
    assert {'wiki/catalog-index.json', 'wiki/search-index.json', 'wiki/admin/index.html',
            'site-data/new.json', 'search.html', 'timeline.html', 'player/fixture.html',
            'search.js', 'search.css', 'player-pages.css', 'timeline.css'} <= set(manifest['files'])
    search_index, = (name for name in manifest['files'] if name.startswith('site-data/search-'))
    assert search_index in (result.directory / 'search.html').read_text(encoding='utf-8')
    assert 'site-data/old.json' not in manifest['files']
    assert 'search-index.json' not in manifest['files']
    assert '.nst-search-manifest.json' not in manifest['files']
    assert 'player/stale.html' not in manifest['files']
    assert not any(name.startswith(('data/', 'scratch/')) or name == '.env' for name in manifest['files'])
    assert all((root / name).read_bytes() == content for name, content in before.items())
    assert not list((root / 'scratch').glob('nst-release-*'))


@pytest.mark.parametrize('failure', ['generator', 'copy', 'manifest', 'missing', 'wiki-manifest', 'chunk',
                                     'search-page', 'timeline-page', 'search-index', 'player-directory',
                                     'search-asset', 'player-asset', 'timeline-asset'])
def test_failed_preparation_preserves_entire_old_deploy_and_source(sandbox, monkeypatch, failure):
    root = sandbox
    if failure == 'generator':
        with (root / 'generate.py').open('a', encoding='utf-8') as stream:
            stream.write("\nraise RuntimeError('ошибка генератора')\n")
    elif failure == 'copy':
        original = build_all.shutil.copy2

        def fail_copy(source, target, *args, **kwargs):
            if Path(target).name == 'queue.html' and '.deploy-stage-' in str(target):
                raise OSError('ошибка копирования')
            return original(source, target, *args, **kwargs)

        monkeypatch.setattr(build_all.shutil, 'copy2', fail_copy)
    elif failure == 'manifest':
        def fail_manifest(*args, **kwargs):
            raise OSError('ошибка манифеста')

        monkeypatch.setattr(release, 'write_manifest', fail_manifest)
    elif failure == 'missing':
        monkeypatch.setattr(build_all, 'ASSETS', (*build_all.ASSETS, 'missing.js'))
    else:
        missing = {'wiki-manifest': 'wiki/.nst-wiki-manifest.json', 'chunk': 'site-data/new.json',
                   'search-page': 'search.html', 'timeline-page': 'timeline.html',
                   'search-asset': 'search.js', 'player-asset': 'player-pages.css',
                   'timeline-asset': 'timeline.css', 'player-directory': 'player/fixture.html'}
        with (root / 'generate.py').open('a', encoding='utf-8') as stream:
            if failure == 'search-index':
                stream.write("\nPath(index_name).unlink()\n")
            else:
                stream.write(f"\nPath({missing[failure]!r}).unlink()\n")
            if failure == 'player-directory':
                stream.write("Path('player').rmdir()\n")
    before = tree_bytes(root)

    with pytest.raises((subprocess.CalledProcessError, OSError, ValueError)):
        build_all.build_release(from_store=True, offline=True, allow_legacy=True)

    assert tree_bytes(root) == before
    assert not list(root.glob('.deploy-*'))
    assert not list((root / 'scratch').glob('nst-release-*'))


def test_promotion_and_rollback_keep_both_complete_releases(sandbox):
    root = sandbox
    old = tree_bytes(root / 'deploy')
    prepared = build_all.build_release(from_store=True, offline=True, prepare_only=True)
    new = tree_bytes(prepared.directory)

    switched = release.promote_release(prepared.directory, root / 'deploy', allow_legacy=True)
    assert tree_bytes(switched.directory) == new
    assert tree_bytes(switched.previous) == old
    assert not prepared.directory.exists()

    restored = release.rollback_release(switched.previous, root / 'deploy')
    assert tree_bytes(restored.directory) == old
    assert tree_bytes(restored.previous) == new
    release.verify_bundle(restored.previous)
    forward = release.rollback_release(restored.previous, root / 'deploy')
    assert tree_bytes(forward.directory) == new
    assert tree_bytes(forward.previous) == old


def make_release(directory, content):
    directory.mkdir()
    (directory / 'index.html').write_text(content, encoding='utf-8')
    (directory / 'app.js').write_text(content, encoding='utf-8')
    release.write_manifest(directory, {'code': {'commit': 'fixture'}, 'data': {'sha256': 'fixture'}})
    return directory


@pytest.mark.parametrize('locked', ['old', 'candidate'])
def test_windows_directory_rename_failure_rolls_back_without_file_mixing(tmp_path, monkeypatch, locked):
    target = make_release(tmp_path / 'deploy', 'старый')
    staged = make_release(tmp_path / 'candidate', 'новый')
    before, candidate = tree_bytes(target), tree_bytes(staged)
    original = Path.rename

    def windows_rename(path, destination):
        if Path(destination).exists():
            raise PermissionError('Windows не заменяет непустой каталог')
        if (locked == 'old' and path == target) or (locked == 'candidate' and path == staged):
            raise PermissionError('постоянный отказ rename')
        return original(path, destination)

    monkeypatch.setattr(Path, 'rename', windows_rename)
    with pytest.raises(PermissionError, match='постоянный'):
        release.publish_bundle(staged, target)

    assert tree_bytes(target) == before
    assert tree_bytes(staged) == candidate
    assert not list(tmp_path.glob('.deploy-previous-*'))
    assert not (tmp_path / '.deploy.publish-lock').exists()


def test_failed_automatic_rollback_retains_previous_release_for_manual_recovery(tmp_path, monkeypatch):
    target = make_release(tmp_path / 'deploy', 'старый')
    staged = make_release(tmp_path / 'candidate', 'новый')
    before = tree_bytes(target)
    original = Path.rename

    def fail(path, destination):
        if path == staged or path.name.startswith('.deploy-previous-'):
            raise PermissionError('отказ ОС')
        return original(path, destination)

    monkeypatch.setattr(Path, 'rename', fail)
    with pytest.raises(RuntimeError, match='прежний релиз сохранён.*автооткат не удался'):
        release.publish_bundle(staged, target)

    saved, = (path for path in tmp_path.glob('.deploy-previous-*') if path.is_dir())
    assert tree_bytes(saved) == before
    assert not target.exists()
    assert staged.exists()
    assert (tmp_path / '.deploy.publish-lock').is_file()
    assert saved.with_name(saved.name + '.receipt.json').is_file()
    journal = json.loads((tmp_path / '.deploy.publish-lock').read_text(encoding='utf-8'))
    assert journal['previous'] == saved.name
    assert journal['prepared'] == staged.name


@pytest.mark.parametrize('change', ['content', 'missing', 'extra'])
def test_corrupt_candidate_is_rejected_before_touching_active_release(tmp_path, change):
    target = make_release(tmp_path / 'deploy', 'старый')
    staged = make_release(tmp_path / 'candidate', 'новый')
    before = tree_bytes(target)
    if change == 'content':
        (staged / 'app.js').write_text('испорченный', encoding='utf-8')
    elif change == 'missing':
        (staged / 'app.js').unlink()
    else:
        (staged / 'extra.js').write_text('неучтённый', encoding='utf-8')

    with pytest.raises(ValueError, match='SHA-256'):
        release.publish_bundle(staged, target)
    assert tree_bytes(target) == before
    assert not list(tmp_path.glob('.deploy-previous-*'))


def test_concurrent_switch_does_not_remove_another_build_lock(tmp_path):
    target = make_release(tmp_path / 'deploy', 'старый')
    staged = make_release(tmp_path / 'candidate', 'новый')
    before = tree_bytes(target)
    lock = tmp_path / '.deploy.publish-lock'
    lock.write_text('чужой lock', encoding='utf-8')

    with pytest.raises(RuntimeError, match='переключается'):
        release.publish_bundle(staged, target)
    assert tree_bytes(target) == before
    assert lock.read_text(encoding='utf-8') == 'чужой lock'


@pytest.mark.parametrize('kind', ['source', 'target-parent'])
def test_mock_junction_is_rejected_without_windows_symlink_privileges(tmp_path, monkeypatch, kind):
    target = tmp_path / 'deploy'
    staged = make_release(tmp_path / 'candidate', 'новый')
    blocked = staged / 'app.js' if kind == 'source' else tmp_path
    original = getattr(Path, 'is_junction', lambda self: False)
    monkeypatch.setattr(Path, 'is_junction', lambda self: self == blocked or original(self), raising=False)

    with pytest.raises(ValueError, match='ссылк'):
        release.publish_bundle(staged, target)
    assert not target.exists()


def test_sqlite_snapshot_includes_committed_wal_and_does_not_change_source(tmp_path):
    source = tmp_path / 'source.db'
    connection = sqlite3.connect(source)
    try:
        connection.execute('pragma journal_mode=wal')
        connection.execute('create table sample(id integer primary key, value text)')
        connection.execute("insert into sample values (1, 'committed WAL')")
        connection.commit()
        before = {path.name: path.read_bytes() for path in tmp_path.iterdir() if path.is_file()}
        target = tmp_path / 'snapshot.db'

        release.snapshot_database(source, target)

        with sqlite3.connect(target) as snapshot:
            assert snapshot.execute('select value from sample').fetchone()[0] == 'committed WAL'
        assert source.read_bytes() == before[source.name]
        assert (tmp_path / 'source.db-wal').read_bytes() == before['source.db-wal']
    finally:
        connection.close()


def test_shared_sqlite_reader_cannot_create_or_modify_a_database(tmp_path):
    path = tmp_path / 'source.db'
    with pytest.raises(FileNotFoundError):
        build_all.store.connect_sqlite_readonly(path)
    assert not path.exists()
    database(path)
    before = path.read_bytes()
    reader = build_all.store.connect_sqlite_readonly(path)
    try:
        assert reader.execute('select count(*) from incoming').fetchone()[0] == 1
        with pytest.raises(sqlite3.OperationalError):
            reader.execute('delete from incoming')
    finally:
        reader.close()
    assert path.read_bytes() == before
    with pytest.raises(ValueError, match='локальный файл'):
        build_all.store.connect_sqlite_readonly('postgresql://not-used')


@pytest.mark.parametrize('output', ['.', '..', 'data', 'DATA/output', 'data/output', 'portal', 'wiki', 'scratch',
                                  'player', 'PLAYER/output'])
def test_output_cannot_replace_source_inputs(sandbox, output):
    with pytest.raises(ValueError, match='каталог релиза'):
        build_all.build_release(from_store=True, offline=True, target=sandbox / output)


def test_plain_bundle_replaces_stale_top_level_files_and_retains_old_tree(tmp_path, monkeypatch):
    root = tmp_path / 'source'
    root.mkdir()
    (root / 'index.html').write_text('новая', encoding='utf-8')
    target = root / 'deploy'
    target.mkdir()
    (target / 'index.html').write_text('старая', encoding='utf-8')
    (target / 'stale.js').write_text('старый ассет', encoding='utf-8')
    before = tree_bytes(target)
    monkeypatch.setattr(build_all, 'PAGES', ('index.html',))
    monkeypatch.setattr(build_all, 'ASSETS', ())

    result = build_all.copy_to_deploy(root=root, target=target)

    assert not (target / 'stale.js').exists()
    assert tree_bytes(result.previous) == before
    release.verify_bundle(target)


def test_legacy_switch_requires_explicit_permission_and_receipt_detects_tampering(sandbox):
    root = sandbox
    before = tree_bytes(root / 'deploy')
    prepared = build_all.build_release(from_store=True, offline=True, prepare_only=True)
    with pytest.raises(ValueError, match='allow-legacy-deploy'):
        release.promote_release(prepared.directory, root / 'deploy')
    assert tree_bytes(root / 'deploy') == before
    assert prepared.directory.exists()

    result = release.promote_release(prepared.directory, root / 'deploy', allow_legacy=True)
    (result.previous / 'index.html').write_text('изменённый backup', encoding='utf-8')
    current = tree_bytes(root / 'deploy')
    with pytest.raises(ValueError, match='SHA-256 предыдущего'):
        release.rollback_release(result.previous, root / 'deploy')
    assert tree_bytes(root / 'deploy') == current


@pytest.mark.parametrize('component', ['audio', 'site-data', 'player', 'search-index', 'wiki-public', 'wiki-admin'])
def test_copy_failure_in_every_public_tree_preserves_old_release(sandbox, monkeypatch, component):
    root = sandbox
    before = tree_bytes(root)
    original = build_all.shutil.copy2
    names = {'audio': 'audio/playlist.json', 'site-data': 'site-data/new.json',
             'player': 'player/fixture.html',
             'search-index': 'site-data/search-' + hashlib.sha256(b'{"version":1,"items":[]}').hexdigest() + '.json',
             'wiki-public': 'index.html', 'wiki-admin': 'assets/admin.js'}

    def fail_copy(source, target, *args, **kwargs):
        destination = Path(target).as_posix()
        if (Path(source).as_posix().endswith(names[component])
                and ('.deploy-stage-' in destination or '/.wiki-' in destination)
                and (component != 'wiki-public' or '/wiki/' in Path(source).as_posix())):
            raise OSError('постоянный отказ копирования дерева')
        return original(source, target, *args, **kwargs)

    monkeypatch.setattr(build_all.shutil, 'copy2', fail_copy)
    with pytest.raises(OSError, match='постоянный отказ'):
        build_all.build_release(from_store=True, offline=True, allow_legacy=True)
    assert tree_bytes(root) == before


def test_file_publish_does_not_destroy_backup_when_one_restore_fails(tmp_path, monkeypatch):
    staged = tmp_path / 'staged'
    target = tmp_path / 'wiki'
    staged.mkdir()
    target.mkdir()
    for name in ('a.html', 'b.html', 'c.html'):
        (staged / name).write_text(f'новый {name}', encoding='utf-8')
        (target / name).write_text(f'старый {name}', encoding='utf-8')
    before = tree_bytes(target)
    replace = Path.replace
    copy = file_publish.shutil.copy2
    restoring = False

    def fail_publish(path, destination):
        nonlocal restoring
        if Path(destination) == target / 'c.html':
            restoring = True
            raise OSError('отказ публикации')
        return replace(path, destination)

    def fail_restore(source, destination, *args, **kwargs):
        if restoring and Path(destination) == target / 'b.html':
            raise OSError('отказ восстановления')
        return copy(source, destination, *args, **kwargs)

    monkeypatch.setattr(Path, 'replace', fail_publish)
    monkeypatch.setattr(file_publish.shutil, 'copy2', fail_restore)
    with pytest.raises(RuntimeError, match='резервная копия сохранена:') as failed:
        file_publish.replace_files(staged, target, {'a.html', 'b.html', 'c.html'}, set(), '.manifest.json')

    saved, = tmp_path.glob('.wiki-backup-*')
    assert str(saved) in str(failed.value)
    assert tree_bytes(saved) == before
    assert (target / 'a.html').read_text(encoding='utf-8') == 'старый a.html'
    assert (target / 'b.html').read_text(encoding='utf-8') == 'новый b.html'


def test_post_promotion_lock_cleanup_failure_is_warning_not_failed_publication(tmp_path, monkeypatch):
    target = make_release(tmp_path / 'deploy', 'старый')
    staged = make_release(tmp_path / 'candidate', 'новый')
    before, new = tree_bytes(target), tree_bytes(staged)
    original = Path.unlink

    def fail_lock(path, *args, **kwargs):
        if path.name == '.deploy.publish-lock':
            raise PermissionError('lock удерживается антивирусом')
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, 'unlink', fail_lock)
    result = release.publish_bundle(staged, target)
    assert result.warnings and 'релиз переключён' in result.warnings[0]
    assert tree_bytes(target) == new
    assert tree_bytes(result.previous) == before


@pytest.mark.parametrize('name', [
    '../escape', '..\\escape', '/absolute', '//server/share', 'C:/absolute', 'C:relative',
    'file:stream', 'name.', 'name ', 'nested//file', 'nested/../file', 'NUL.txt', 'COM1',
])
def test_unsafe_windows_names_are_rejected(name):
    with pytest.raises(ValueError, match='небезопасное имя'):
        release.safe_name(name)


@pytest.mark.parametrize('content', ['{"version":1,"version":1,"files":{}}',
                                    '{"version":true,"files":{}}', '[]', '{broken'])
def test_invalid_manifest_is_rejected_before_switch(tmp_path, content):
    target = make_release(tmp_path / 'deploy', 'старый')
    staged = make_release(tmp_path / 'candidate', 'новый')
    before = tree_bytes(target)
    (staged / release.MANIFEST_NAME).write_text(content, encoding='utf-8')
    with pytest.raises(ValueError):
        release.publish_bundle(staged, target)
    assert tree_bytes(target) == before


@pytest.mark.skipif(os.name != 'nt', reason='настоящий Windows junction')
@pytest.mark.parametrize('location', [
    'source-audio', 'source-nested', 'source-site-data', 'target-root', 'target-audio',
    'target-parent', 'stage-root', 'backup',
])
def test_real_windows_junction_never_reads_or_changes_outside_tree(tmp_path, monkeypatch, location):
    root = tmp_path / 'source'
    root.mkdir()
    (root / 'index.html').write_text('новая', encoding='utf-8')
    outside = tmp_path / 'outside'
    outside.mkdir()
    (outside / 'private.txt').write_text('синтетический private sentinel', encoding='utf-8')
    target = root / 'deploy'
    if location != 'target-root':
        make_release(target, 'старый')
    before_outside = tree_bytes(outside)
    before_target = tree_bytes(target) if target.exists() else None
    if location in {'source-audio', 'source-site-data'}:
        link = root / ('audio' if location == 'source-audio' else 'site-data')
    elif location == 'source-nested':
        (root / 'audio').mkdir()
        link = root / 'audio/nested'
    elif location == 'target-root':
        link = target
    elif location == 'target-audio':
        link = target / 'audio'
    elif location == 'target-parent':
        link = tmp_path / 'linked-parent'
    elif location == 'stage-root':
        link = root / 'candidate'
    else:
        link = root / '.deploy-previous-junction'
    subprocess.run(['cmd', '/c', 'mklink', '/J', str(link), str(outside)],
                   check=True, capture_output=True)
    try:
        with pytest.raises(ValueError, match='ссылк'):
            if location == 'stage-root':
                release.publish_bundle(link, target)
            elif location == 'backup':
                release.rollback_release(link, target)
            elif location == 'target-parent':
                build_all.copy_to_deploy(root=root, target=link / 'deploy')
            else:
                build_all.copy_to_deploy(root=root, target=target)
        assert tree_bytes(outside) == before_outside
        monkeypatch.setattr(Path, 'is_junction', lambda self: False, raising=False)
        with pytest.raises(ValueError, match='ссылк'):
            release.checked_path(link)  # Проверяется также lstat-fallback без is_junction().
    finally:
        link.rmdir()  # Удаляется только собственный junction, не его содержимое.
    if before_target is not None:
        assert tree_bytes(target) == before_target


@pytest.mark.skipif(os.name != 'nt', reason='настоящий Windows share lock')
def test_real_windows_share_lock_never_leaves_mixed_release(tmp_path):
    import ctypes
    from ctypes import wintypes

    target = make_release(tmp_path / 'deploy', 'старый')
    staged = make_release(tmp_path / 'candidate', 'новый')
    before, new = tree_bytes(target), tree_bytes(staged)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                  wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    handle = kernel.CreateFileW(str(target / 'app.js'), 0x80000000, 1, None, 3, 0, None)
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        try:
            result = release.publish_bundle(staged, target)
        except PermissionError:
            assert tree_bytes(target) == before
            assert tree_bytes(staged) == new
        else:
            # Некоторые версии Windows позволяют rename родителя при открытом дочернем файле.
            assert tree_bytes(target) == new
            assert tree_bytes(result.previous) == before
    finally:
        kernel.CloseHandle(handle)


def test_child_guard_blocks_original_database_root_writes_and_udp(sandbox):
    root = sandbox
    probe = f'''
outside = Path({str(root / 'index.html')!r})
for attempt in (
    lambda: outside.write_text('нельзя', encoding='utf-8'),
    lambda: sqlite3.connect({str(root / 'data/nst.db')!r}),
    lambda: socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(b'x', ('203.0.113.1', 9)),
):
    try:
        attempt()
    except (PermissionError, OSError):
        pass
    else:
        raise AssertionError('защита дочернего процесса пропустила запрещённый доступ')
'''
    with (root / 'generate.py').open('a', encoding='utf-8') as stream:
        stream.write(probe)
    before = tree_bytes(root)
    build_all.build_release(from_store=True, offline=True, prepare_only=True)
    assert all((root / name).read_bytes() == value for name, value in before.items())


def test_manifest_tracks_code_carrier_and_same_count_data_changes(sandbox):
    root = sandbox
    with sqlite3.connect(root / 'data/nst.db') as connection:
        connection.execute('create table provenance(id integer primary key, score integer)')
        connection.execute('insert into provenance values (1, 5)')
    first = build_all.build_release(from_store=True, offline=True, prepare_only=True)
    before = release.verify_bundle(first.directory)
    with sqlite3.connect(root / 'data/nst.db') as connection:
        connection.execute('update provenance set score = 6')
    with (root / 'generate.py').open('a', encoding='utf-8') as stream:
        stream.write('\n# Изменилась незакоммиченная версия генератора.\n')
    (root / 'data/carrier.json').write_text('{"новый":true}', encoding='utf-8')
    second = build_all.build_release(from_store=True, offline=True, prepare_only=True)
    after = release.verify_bundle(second.directory)

    assert before['data']['sha256'] != after['data']['sha256']
    assert before['code']['sha256'] != after['code']['sha256']
    assert before['code']['inputs_sha256'] != after['code']['inputs_sha256']
    assert str(root) not in (second.directory / release.MANIFEST_NAME).read_text(encoding='utf-8')


def test_emergency_stage_and_backup_are_not_temporary_cleanup_targets(sandbox, monkeypatch):
    root = sandbox
    before = tree_bytes(root / 'deploy')
    original = Path.rename

    def fail(path, destination):
        if path.name.startswith(('.deploy-stage-', '.deploy-previous-')):
            raise PermissionError('ошибка promote и restore')
        return original(path, destination)

    monkeypatch.setattr(Path, 'rename', fail)
    with pytest.raises(RuntimeError, match='прежний релиз сохранён'):
        build_all.build_release(from_store=True, offline=True, allow_legacy=True)
    previous, = (path for path in root.glob('.deploy-previous-*') if path.is_dir())
    staged, = (path for path in root.glob('.deploy-stage-*') if path.is_dir())
    assert tree_bytes(previous) == before
    release.verify_bundle(staged)
    assert (root / '.deploy.publish-lock').is_file()


class LocalAssets(HTMLParser):
    """Только загружаемые локальные ресурсы, без внешних шрифтов и ссылок перехода."""

    def __init__(self):
        super().__init__()
        self.urls = []

    def handle_starttag(self, tag, attributes):
        attributes = dict(attributes)
        url = attributes.get('src') if tag == 'script' else None
        if tag == 'link' and set(attributes.get('rel', '').split()) & {'stylesheet', 'icon'}:
            url = attributes.get('href')
        if url and not urlsplit(url).scheme and not url.startswith('//'):
            self.urls.append(unquote(urlsplit(url).path))


def test_real_pipeline_runs_only_in_scratch_on_fixture_snapshot(source_db, monkeypatch, tmp_path):
    from db import wiki

    project = Path(build_all.__file__).resolve().parent
    before = release.database_fingerprint(source_db)
    generated = {*build_all.PAGES, *build_all.GENERATED_FILES}
    # Даже source root этой проверки — отдельная копия, а не рабочее дерево/готовый deploy.
    with release.build_workspace(project, source_db, generated=generated,
                                 assets=build_all.ASSETS, from_store=True) as root:
        # Все Python/шаблоны/носители и production-ассеты берутся из одной копии.
        for name in ('build_all.py', 'build_archive_pages.py', 'build_search_page.py', 'build_player_pages.py',
                     'build_timeline_page.py', 'portal/site_search.py', 'portal/player_pages.py', 'portal/timeline.py',
                     'templates/search_page.html', 'templates/player_page.html', 'templates/timeline_page.html',
                     'nst_quotes.json', 'avatars.js', 'search.js', 'search.css', 'player-pages.css', 'timeline.css',
                     'wiki/assets/wiki.js', 'wiki/assets/wiki.css', 'wiki/admin/index.html'):
            assert (root / name).read_bytes() == (project / name).read_bytes(), name
        assert any((root / 'wiki/admin/assets').iterdir())
        assert not (root / 'player').exists()
        assert not (root / 'search-index.json').exists()
        # Опубликованный снимок должен пережить сборку, более новый черновик — нет.
        article = wiki.create({'slug': 'release-fixture', 'title': 'Релизная статья',
                               'body_html': '<p>Опубликованный текст релиза</p>'},
                              'Проверка релиза', db_path=root / 'data/nst.db')['article']
        wiki.publish(article['id'], 'Проверка релиза', expect=1, db_path=root / 'data/nst.db')
        wiki.save(article['id'], {'title': 'РЕЛИЗНЫЙ ЧЕРНОВИК', 'body_html': '<p>Не публиковать</p>'},
                  'Проверка релиза', expect=1, db_path=root / 'data/nst.db')
        expected_source = release.database_fingerprint(root / 'data/nst.db')
        (tmp_path / 'staged-inputs.json').write_text(
            json.dumps(release.file_inventory(root), ensure_ascii=False, sort_keys=True, indent=2) + '\n',
            encoding='utf-8')
        monkeypatch.setattr(build_all, 'ROOT', root)
        monkeypatch.setattr(build_all, 'DEPLOY_DIR', root / 'deploy')
        monkeypatch.setattr(build_all.store, 'DB_PATH', root / 'data/nst.db')
        monkeypatch.setattr(build_all, 'secret', lambda *args: pytest.fail('offline не читает секреты'))
        run_builders = build_all.build_pages

        def builders_and_verify(*args, **kwargs):
            run_builders(*args, **kwargs)
            subprocess.run([build_all.sys.executable, str(kwargs['root'] / 'db/verify_db.py')],
                           cwd=kwargs['root'], env=kwargs['environment'], check=True)

        monkeypatch.setattr(build_all, 'build_pages', builders_and_verify)
        source_hash = release.sha256_file(root / 'data/nst.db')

        result = build_all.build_release(from_store=True, offline=True, prepare_only=True)

        manifest = release.verify_bundle(result.directory)
        (tmp_path / 'release-manifest.json').write_bytes((result.directory / release.MANIFEST_NAME).read_bytes())
        assert set(build_all.PAGES) <= set(manifest['files'])
        assert {'wiki/catalog-index.json', 'wiki/search-index.json', 'wiki/admin/index.html'} <= set(manifest['files'])
        assert set(build_all.ASSETS) <= set(manifest['files'])
        search_html = (result.directory / 'search.html').read_text(encoding='utf-8')
        index_name, = re.findall(r'data-index-url="(site-data/search-[0-9a-f]{64}\.json)"', search_html)
        assert index_name in manifest['files']
        index_path = result.directory / index_name
        assert index_path.stem == 'search-' + release.sha256_file(index_path)
        search = json.loads(index_path.read_text(encoding='utf-8'))
        assert search['counts']['player'] > 0
        assert any(item['kind'] == 'article' and item['title'] == 'Релизная статья' for item in search['items'])
        public_article = (result.directory / 'wiki/release-fixture.html').read_text(encoding='utf-8')
        assert 'Опубликованный текст релиза' in public_article
        assert 'РЕЛИЗНЫЙ ЧЕРНОВИК' not in public_article + search_html + json.dumps(search, ensure_ascii=False)
        player_names = sorted(name for name in manifest['files'] if name.startswith('player/') and name.endswith('.html'))
        assert player_names
        assert 'search-index.json' not in manifest['files']
        for name in ('search.html', 'timeline.html', *player_names):
            parser = LocalAssets()
            page = result.directory / name
            parser.feed(page.read_text(encoding='utf-8'))
            assert parser.urls, name
            for url in parser.urls:
                asset = (page.parent / url).resolve()
                assert asset.is_relative_to(result.directory)
                assert asset.is_file(), (name, url)
        assert release.sha256_file(root / 'data/nst.db') == source_hash
        assert manifest['source_data'] == expected_source
        assert not any((root / page).exists() for page in build_all.PAGES)
        assert not (root / 'player').exists()
        assert not (root / 'search-index.json').exists()
    assert release.database_fingerprint(source_db) == before

"""Публикация использует сохранённые решения редактора; локальный from-store не заменяется."""
import subprocess
from pathlib import Path

import pytest

import build_all


def calls(monkeypatch):
    result=[]
    monkeypatch.setenv('VERCEL','1')
    monkeypatch.setattr(build_all,'secret',lambda name:'configured')
    monkeypatch.setattr(build_all.subprocess,'run',lambda cmd,**kwargs:result.append((Path(cmd[1]).name,cmd[2:])))
    return result

def test_hosted_build_pulls_after_schema_and_before_page_generation(monkeypatch):
    seen=calls(monkeypatch);build_all.build_pages()
    names=[name for name,args in seen]
    assert names.index('import_live.py')<names.index('sync.py')<names.index('elo_review_queue.py')<names.index('build_master_table.py')
    assert next(args for name,args in seen if name=='sync.py')==['pull']

def test_from_store_and_local_build_do_not_replace_local_edits(monkeypatch):
    seen=calls(monkeypatch);build_all.build_pages(from_store=True)
    assert 'sync.py' not in [name for name,args in seen]
    seen.clear();monkeypatch.delenv('VERCEL');build_all.build_pages()
    assert 'sync.py' not in [name for name,args in seen]

def test_failed_server_snapshot_stops_before_publishing_stale_pages(monkeypatch):
    seen=calls(monkeypatch)
    def fail(cmd,**kwargs):
        name=Path(cmd[1]).name;seen.append((name,cmd[2:]))
        if name=='sync.py':raise subprocess.CalledProcessError(1,cmd)
    monkeypatch.setattr(build_all.subprocess,'run',fail)
    with pytest.raises(subprocess.CalledProcessError):build_all.build_pages()
    assert 'build_master_table.py' not in [name for name,args in seen]


def test_hosted_pull_and_all_builders_use_only_explicit_workspace(monkeypatch, tmp_path):
    seen = []
    workspace = tmp_path / 'workspace'
    environment = {'VERCEL': '1', 'NST_EDITOR_API': '.'}

    def record(command, **kwargs):
        seen.append((command, kwargs))

    monkeypatch.setattr(build_all.subprocess, 'run', record)
    monkeypatch.setattr(build_all, 'secret', lambda *args: pytest.fail('используется переданная конфигурация'))
    build_all.build_pages(root=workspace, environment=environment, postgres_url='тестовый_маркер')

    for command, options in seen:
        assert Path(command[1]).is_relative_to(workspace)
        assert options['cwd'] == workspace
        assert options['check'] is True
        if Path(command[1]).name == 'sync.py':
            assert options['env']['NST_POSTGRES_URL'] == 'тестовый_маркер'
        else:
            assert 'NST_POSTGRES_URL' not in options['env']
    assert 'NST_POSTGRES_URL' not in environment


def test_offline_hosted_build_never_reads_secret_or_pulls(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(build_all, 'secret', lambda *args: pytest.fail('offline не читает секреты'))
    monkeypatch.setattr(build_all.subprocess, 'run', lambda command, **kwargs: seen.append(command))
    build_all.build_pages(root=tmp_path, environment={'VERCEL': '1'}, offline=True)
    assert all(Path(command[1]).name != 'sync.py' for command in seen)

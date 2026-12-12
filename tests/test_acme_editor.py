import json
import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.server import ThreadingHTTPServer
from threading import Thread
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen

import pytest
from db import store
from db.import_acme_basketball import import_carrier
from test_acme_basketball_import import carrier, game, seed


@pytest.fixture(params=['sqlite', 'postgres'])
def archive(tmp_path, request):
    from db import acme_editor, pg
    data = carrier([game(), game('g2', [['Other'], ['Third']], phase='overtime')])
    if request.param == 'sqlite':
        path = tmp_path / 'acme.db'
        with closing(store.connect(path)) as con:
            con.executescript(store.ROOT.joinpath('db/schema.sql').read_text(encoding='utf-8'))
    else:
        url = os.environ.get('NST_PG_TEST_URL')
        if not url:
            pytest.skip('NST_PG_TEST_URL not set')
        assert urlsplit(url).hostname in ('127.0.0.1', 'localhost', '::1')
        import psycopg
        from psycopg import sql
        namespace = 'acme_test_' + uuid.uuid4().hex
        identifier = sql.Identifier(namespace)

        def cleanup():
            with psycopg.connect(url) as raw:
                raw.execute(sql.SQL('drop schema {} cascade').format(identifier))

        with psycopg.connect(url) as raw:
            raw.execute(sql.SQL('create schema {}').format(identifier))
        request.addfinalizer(cleanup)
        path = url + ('&' if '?' in url else '?') + 'options=' + quote('-csearch_path=' + namespace + ',pg_catalog')
        with psycopg.connect(path) as raw:
            raw.execute(pg.schema())
    with closing(store.connect(path)) as con:
        seed(con)
        import_carrier(con, carrier([game()]))
        con.commit()
    acme_editor.migrate(path)
    acme_editor.migrate(path)
    return acme_editor.Editor(path, data)


def change(editor, kind, key, value, *, save=False, version=None, preview=None):
    item = editor.detail(kind, key)
    return editor.change({'kind': kind, 'key': key, 'value': value, 'persist': save,
                          'version': item['version'] if version is None else version,
                          'source_version': item['source_version'], 'preview': preview,
                          'reason': 'Checked archive protocol'}, 'test editor')


def test_exact_link_preview_save_and_unlink(archive):
    value = {'player_id': 1, 'slug': 'known'}
    draft = change(archive, 'nickname', 'Third', value)
    assert archive.detail('nickname', 'Third')['current'] is None
    assert change(archive, 'nickname', 'Third', value, save=True, preview=draft['preview'])['version'] == 1
    assert archive.detail('nickname', 'Third')['current'] == value
    draft = change(archive, 'nickname', 'Third', None)
    change(archive, 'nickname', 'Third', None, save=True, preview=draft['preview'])
    detail = archive.detail('nickname', 'Third')
    assert detail['current'] is None
    assert [row['editor'] for row in detail['history']] == ['test editor'] * 2
    assert detail['history'][1]['value'] == value
    with closing(store.connect(archive.db_path)) as con:
        assert con.execute('select count(*) from player_aliases').fetchone()[0] == 1


def test_reimport_preserves_overlay_and_source_drift_quarantines_it(archive):
    value = {'scores': [75, 50], 'note': 'Verified'}
    draft = change(archive, 'match', 'g1', value)
    change(archive, 'match', 'g1', value, save=True, preview=draft['preview'])
    with closing(store.connect(archive.db_path)) as con:
        import_carrier(con, carrier([game()]))
        con.commit()
        assert con.execute('select score from match_sides where side_index=0').fetchone()[0] == 100
    assert archive.detail('match', 'g1')['current'] == value
    archive.data['matches'][0]['scores'] = [98, 30]
    detail = archive.detail('match', 'g1')
    assert detail['stale'] and detail['current'] is None and detail['version'] == 1
    assert archive.publication()['match'] == {}


def test_validation_rejects_wrong_target_unknown_nickname_and_complex_score(archive):
    from db.acme_editor import Invalid, Missing
    for kind, key, value, error in [
        ('nickname', 'Third', {'player_id': 1, 'slug': 'other'}, Invalid),
        ('nickname', 'third', {'player_id': 1, 'slug': 'known'}, Missing),
        ('match', 'g2', {'scores': [100, 99]}, Invalid),
        ('match', 'g1', {'scores': [True, 99]}, Invalid),
        ('match', 'g1', {'stage': 'Final'}, Invalid),
    ]:
        with pytest.raises(error):
            change(archive, kind, key, value)


def test_concurrent_saves_require_current_preview(archive):
    from db.acme_editor import Conflict
    value = {'note': 'Checked'}
    draft = change(archive, 'match', 'g1', value)

    def save():
        try:
            change(archive, 'match', 'g1', value, save=True, version=0, preview=draft['preview'])
            return 'saved'
        except Conflict:
            return 'conflict'

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(lambda _: save(), range(2))) == ['conflict', 'saved']


def test_link_cannot_collapse_two_nicknames_in_the_same_match(archive):
    from db.acme_editor import Invalid
    value = {'player_id': 1, 'slug': 'known'}
    draft = change(archive, 'nickname', 'Third', value)
    change(archive, 'nickname', 'Third', value, save=True, preview=draft['preview'])
    with pytest.raises(Invalid, match='того же матча'):
        change(archive, 'nickname', 'Other', value)


def test_catalog_id_slug_change_keeps_history_but_invalidates_link(archive):
    value = {'player_id': 1, 'slug': 'known'}
    assert archive.catalog('ALIAS')[0]['player_id'] == 1
    draft = change(archive, 'nickname', 'Third', value)
    change(archive, 'nickname', 'Third', value, save=True, preview=draft['preview'])
    with closing(store.connect(archive.db_path)) as con:
        con.execute("update players set slug='replacement' where id=1")
        con.commit()
    detail = archive.detail('nickname', 'Third')
    assert detail['stale'] and detail['current'] is None
    assert detail['history'][0]['value'] == value
    assert archive.publication()['nickname'] == {}


def test_preview_does_not_authorize_a_different_proposal(archive):
    from db.acme_editor import Conflict
    draft = change(archive, 'match', 'g1', {'note': 'Checked'})
    with pytest.raises(Conflict):
        change(archive, 'match', 'g1', {'note': 'Different'}, save=True, preview=draft['preview'])
    assert archive.detail('match', 'g1')['history'] == []


def test_tournament_display_fields_are_versioned(archive):
    key = archive.list_items('tournament')[0]['key']
    value = {'title': 'Corrected display title', 'note': 'Unconfirmed final'}
    draft = change(archive, 'tournament', key, value)
    change(archive, 'tournament', key, value, save=True, preview=draft['preview'])
    detail = archive.detail('tournament', key)
    assert detail['source']['title'] == 'ACME Test Cup'
    assert detail['current'] == value


def test_http_has_dedicated_auth_and_keeps_general_routes_separate(archive, monkeypatch):
    from db import serve
    monkeypatch.setenv('NST_EDITOR_TOKEN', 'general-test')
    monkeypatch.setenv('NST_ACME_EDITOR_TOKEN', 'acme-test')
    monkeypatch.setenv('NST_ACME_EDITOR_NAME', 'test editor')
    monkeypatch.setattr(serve, 'acme_backend', lambda: archive, raising=False)
    with ThreadingHTTPServer(('127.0.0.1', 0), serve.Handler) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        def request(path, token='', origin=None, body=None):
            headers = {'Authorization': f'Bearer {token}'}
            if origin:
                headers['Origin'] = origin
            if body is not None:
                headers['Content-Type'] = 'application/json'
            req = Request(f'http://127.0.0.1:{server.server_port}{path}', headers=headers,
                          data=json.dumps(body).encode() if body is not None else None)
            try:
                res = urlopen(req, timeout=5)
            except HTTPError as error:
                res = error
            with res:
                return res.code, json.load(res)
        try:
            assert request('/api/acme/items?kind=match')[0] == 401
            assert request('/api/acme/items?kind=match', 'general-test')[0] == 401
            assert request('/api/acme/items?kind=match', 'acme-test', 'https://other.invalid')[0] == 403
            status, response = request('/api/acme/items?kind=match', 'acme-test')
            assert status == 200 and [row['key'] for row in response['items']] == ['g1', 'g2']
            assert request('/api/acme/change', 'acme-test', body={})[0] == 400
            assert request('/api/state', 'acme-test')[0] == 401
        finally:
            server.shutdown()
            worker.join()



def test_saved_edits_rebuild_public_payload_without_changing_evidence(archive):
    from build_acme_basketball_page import build_html

    def payload(**kwargs):
        return json.loads(build_html(archive.data, **kwargs).split('const ACME = ', 1)[1].split(';</script>', 1)[0])

    original = payload()
    tournament = archive.list_items('tournament')[0]['key']
    for kind, key, value in [
        ('nickname', 'Third', {'player_id': 1, 'slug': 'known'}),
        ('tournament', tournament, {'title': 'New title', 'note': 'Tournament note'}),
        ('match', 'g1', {'scores': [75, 50], 'note': 'Public note'}),
        ('match', 'g2', {'note': '999:0 OT'}),
    ]:
        draft = change(archive, kind, key, value)
        change(archive, kind, key, value, save=True, preview=draft['preview'])
    edited = payload(editor_db=archive.db_path)
    assert edited == payload(editor_db=archive.db_path)
    assert original == payload()
    baseline, row = original['archive']['tournaments'][0], edited['archive']['tournaments'][0]
    assert (row['name'], row['editor_note']) == ('New title', 'Tournament note')
    for field in ('id', 'brackets', 'series_refs', 'match_refs', 'standing_refs', 'stages'):
        assert row[field] == baseline[field]
    assert edited['archive']['series'] == original['archive']['series']
    first, second = edited['matches']
    assert first['scores'] == [75, 50] and first['editor_note'] == 'Public note'
    assert edited['summary']['total_points'] == original['summary']['total_points'] - 5
    assert second['note'] == original['matches'][1]['note']
    third = next(p for p in edited['archive']['players'] if p['player'] == 'Third')
    assert third['canonical_player'] == 'Known' and third['catalog_slug'] == 'known'
    assert 'Checked archive protocol' not in json.dumps(edited)
    draft = change(archive, 'match', 'g1', None)
    change(archive, 'match', 'g1', None, save=True, preview=draft['preview'])
    assert payload(editor_db=archive.db_path)['matches'][0]['scores'] == [100, 30]

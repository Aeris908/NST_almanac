"""ACME curation: source-bound, append-only overlays in the shared store."""

import argparse
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timezone
from functools import lru_cache
import hashlib
import json
import sqlite3
import sys
from pathlib import Path

from db import store
from portal.acme_archive import _is_playoff, effective_scores
from portal.env_file import secret

CARRIER = store.ROOT / 'data/acme_basketball.json'
KINDS = ('nickname', 'tournament', 'match')
DDL = """create table if not exists acme_editor_events (
    kind text not null check (kind in ('nickname', 'tournament', 'match')),
    item_key text not null,
    version integer not null check (version > 0),
    source_version text not null,
    value_json text not null,
    reason text not null,
    editor text not null,
    saved_at text not null,
    primary key (kind, item_key, version)
)"""


class Invalid(ValueError):
    pass


class Missing(ValueError):
    pass


class Conflict(ValueError):
    pass


def database():
    return secret('NST_DB_PATH') or secret('NST_POSTGRES_URL') or store.DB_PATH


def connect(path):
    if not store.is_pg(path) and not Path(path).is_file():
        raise FileNotFoundError('Shared SQLite database does not exist')
    return store.connect(path)


def migrate(path):
    with closing(connect(path)) as con:
        con.execute(DDL)
        con.commit()


def wire(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def digest(value):
    return hashlib.sha256(wire(value).encode()).hexdigest()


def text(value, limit, required=False):
    if (not isinstance(value, str) or len(value) > limit or
            any(ord(c) < 32 and c not in '\n\t' or 0xD800 <= ord(c) <= 0xDFFF for c in value) or
            (required and not value.strip())):
        raise Invalid(f'Ожидается текст до {limit} символов' + (' (обязательный)' if required else ''))
    return value.strip()


def editable_score(source):
    return bool(source and source.get('phase') == 'regular' and not (
        source.get('technical') or source.get('review') or source.get('overtime_score') or
        source.get('series_ref') or source.get('game_index') is not None or _is_playoff(source.get('stage'))))


class Editor:
    def __init__(self, db_path, data):
        self.db_path = db_path
        self.data = data

    def sources(self, kind):
        if kind not in KINDS:
            raise Invalid('Неизвестный раздел ACME')
        games = self.data['matches']
        if kind == 'match':
            indexed = defaultdict(list)
            for game in games:
                indexed[game['ref']].append(game)
            return {ref: group[0] for ref, group in indexed.items() if len(group) == 1}
        grouped = defaultdict(list)
        if kind == 'nickname':
            for game in games:
                for name in sorted({name for side in game['sides'] for name in side}):
                    grouped[name].append(game)
            for snapshot in self.data.get('standings', []):
                for row in snapshot.get('rows', []):
                    names = {p.strip() for p in (row.get('label') or row.get('participant_label') or '').split('&')}
                    for name in sorted(names - {''}):
                        grouped[name].append({'ref': snapshot['ref'], 'tournament': snapshot['tournament'],
                                              'source_locator': snapshot.get('source_locator'),
                                              'source_page': snapshot.get('source_page'), 'table_row': row})
            return {name: {'nickname': name, 'evidence': refs} for name, refs in grouped.items()}
        for entry in games + self.data.get('standings', []):
            grouped[(entry['tournament'], entry['season'], entry['kind'])].append(entry['ref'])
        return {digest([title, season, typ]): {'title': title, 'season': season, 'kind': typ,
                                               'refs': sorted(refs)}
                for (title, season, typ), refs in grouped.items()}

    def publication(self):
        """Validate the latest active events against one read-only store snapshot."""
        pg = store.is_pg(self.db_path)
        connection = (connect(self.db_path) if pg else
                      sqlite3.connect(Path(self.db_path).resolve().as_uri() + '?mode=ro', uri=True))
        with closing(connection) as con:
            con.execute('set transaction isolation level repeatable read read only' if pg else 'begin')
            sources = {kind: self.sources(kind) for kind in KINDS}
            active = {kind: {} for kind in KINDS}
            for kind, key, version, source_version, raw in con.execute('''select e.kind,e.item_key,e.version,e.source_version,e.value_json
                from acme_editor_events e join (
                    select kind,item_key,max(version) as version from acme_editor_events group by kind,item_key
                ) latest on e.kind=latest.kind and e.item_key=latest.item_key and e.version=latest.version
                order by e.kind,e.item_key'''):
                value = json.loads(raw)
                if value is None:
                    continue
                source = sources[kind].get(key)
                if source is None or digest(source) != source_version:
                    print(f'ACME: skipping stale {kind} {key!r} v{version} (source changed)', file=sys.stderr)
                    continue
                if kind == 'nickname' and isinstance(value, dict) and set(value) == {'player_id', 'slug'}:
                    ident = value['player_id']
                    if type(ident) is int and 0 < ident <= 2147483647 and isinstance(value['slug'], str):
                        nick = self.player(con, value)
                        if nick is None:
                            print(f'ACME: skipping stale {kind} {key!r} v{version} (catalog changed)', file=sys.stderr)
                            continue
                value = self.validate(con, kind, key, source, value)
                active[kind][key] = ({'nick': nick, 'slug': value['slug']} if kind == 'nickname' else value)
            return active

    def list_items(self, kind, query=''):
        needle = text(query, 200).casefold()
        sources = self.sources(kind)
        with closing(connect(self.db_path)) as con:
            latest = dict(tuple(row) for row in con.execute(
                'select item_key,max(version) from acme_editor_events where kind=? group by item_key', (kind,)))
        items = []
        for key, source in sources.items():
            if kind == 'match':
                label = ' · '.join([source['tournament'], ' — '.join(' + '.join(side) for side in source['sides']),
                                    ':'.join(map(str, effective_scores(source)))])
            else:
                label = key if kind == 'nickname' else f"{source['title']} · {source['season']}"
            if needle in f'{label} {key}'.casefold():
                items.append({'key': key, 'label': label, 'version': latest.get(key, 0), 'missing': False})
        for key in latest.keys() - sources.keys():
            if needle in key.casefold():
                items.append({'key': key, 'label': key, 'version': latest[key], 'missing': True})
        return items

    def catalog(self, query):
        needle = text(query, 200).casefold()
        if not needle:
            return []
        with closing(connect(self.db_path)) as con:
            # Search aliases for discovery only; a candidate is never selected automatically.
            rows = con.execute('''select p.id,p.slug,p.nick,a.alias from players p
                                  left join player_aliases a on a.player_id=p.id
                                  where p.kind='player' order by p.nick,p.id,a.alias''')
            hits = {}
            for ident, slug, nick, alias in rows:
                if any(needle in s.casefold() for s in (str(ident), slug, nick, alias or '')):
                    hits.setdefault(ident, {'player_id': ident, 'slug': slug, 'nick': nick, 'aliases': []})
                    if alias and needle in alias.casefold():
                        hits[ident]['aliases'].append(alias)
            return list(hits.values())[:40]

    @staticmethod
    def player(con, value):
        row = con.execute("select nick from players where id=? and slug=? and kind='player'",
                          (value['player_id'], value['slug'])).fetchone()
        return row[0] if row else None

    def detail(self, kind, key):
        text(key, 512, True)
        source = self.sources(kind).get(key)
        with closing(connect(self.db_path)) as con:
            return self._detail(con, kind, key, source)

    def _detail(self, con, kind, key, source):
        history = []
        for row in con.execute('''select version,source_version,value_json,reason,editor,saved_at
                                  from acme_editor_events where kind=? and item_key=?
                                  order by version desc limit 50''', (kind, key)):
            event = dict(zip(('version', 'source_version', 'value', 'reason', 'editor', 'saved_at'), row))
            event['value'] = json.loads(event['value'])
            history.append(event)
        if source is None and not history:
            raise Missing('Нет такой записи ACME')
        latest = history[0] if history else None
        value = latest['value'] if latest else None
        source_version = digest(source)
        player = self.player(con, value) if kind == 'nickname' and value else None
        stale = bool(value is not None and (latest['source_version'] != source_version or
                                            (kind == 'nickname' and player is None)))
        return {'source': source, 'source_version': source_version, 'version': latest['version'] if latest else 0,
                'current': None if stale else value, 'stale': stale, 'history': history,
                'player': player if not stale else None, 'score_editable': kind == 'match' and editable_score(source)}

    def validate(self, con, kind, key, source, value):
        if value is None:
            return None  # append a tombstone, including for orphaned records
        if source is None:
            raise Invalid('Источник удалён: доступно только снятие правки')
        if not isinstance(value, dict) or not value:
            raise Invalid('Ожидается непустая правка или null для снятия')
        if kind == 'nickname':
            ident = value.get('player_id')
            if set(value) != {'player_id', 'slug'} or type(ident) is not int or not 0 < ident <= 2147483647:
                raise Invalid('Выберите ID и slug карточки каталога')
            text(value['slug'], 512, True)
            if self.player(con, value) is None:
                raise Invalid('Карточка игрока не найдена или изменилась')
            # Do not let two explicit links collapse players who appeared in the same game.
            others = {name for game in source['evidence'] for side in game.get('sides', []) for name in side} - {key}
            nicknames = self.sources('nickname') if others else {}
            for name in sorted(others):
                linked = self._detail(con, 'nickname', name, nicknames[name])['current']
                if linked == value:
                    raise Invalid(f'Этот ID уже связан с участником того же матча: {name}')
            return value
        allowed = {'title', 'note'} if kind == 'tournament' else {'scores', 'note'}
        if set(value) - allowed:
            raise Invalid('Это поле нельзя редактировать в ACME')
        clean = {}
        if 'title' in value:
            clean['title'] = text(value['title'], 200, True)
        if 'note' in value:
            clean['note'] = text(value['note'], 2000)
        if 'scores' in value:
            scores = value['scores']
            if not editable_score(source):
                raise Invalid('Счёт сложного протокола не редактируется; добавьте примечание')
            if not isinstance(scores, list) or len(scores) != 2 or any(type(n) is not int or not 0 <= n <= 999 for n in scores):
                raise Invalid('Счёт: два целых числа от 0 до 999')
            clean['scores'] = scores
        return clean

    def change(self, body, editor):
        if set(body) != {'kind', 'key', 'value', 'persist', 'version', 'source_version', 'preview', 'reason'}:
            raise Invalid('Неполный запрос или неизвестные поля')
        kind, key = body['kind'], body['key']
        text(key, 512, True)
        persist, version = body['persist'], body['version']
        if type(persist) is not bool or type(version) is not int or version < 0:
            raise Invalid('Неверная версия или режим записи')
        reason = text(body['reason'], 1000, True)
        source = self.sources(kind).get(key)
        with closing(connect(self.db_path)) as con:
            if store.is_pg(self.db_path):
                if persist:
                    # Serialize ACME saves (including cross-nickname checks), without locking general tables.
                    con.execute('select pg_advisory_xact_lock(183641, 1)')
            else:
                con.execute('begin immediate' if persist else 'begin')
            item = self._detail(con, kind, key, source)
            if (version, body['source_version']) != (item['version'], item['source_version']):
                raise Conflict('Запись или источник изменились. Откройте запись заново.')
            value = self.validate(con, kind, key, source, body['value'])
            latest = item['history'][0]['value'] if item['history'] else None
            if value == latest and not (item['stale'] and value is not None):
                raise Invalid('Нет изменений')
            fingerprint = digest([kind, key, version, item['source_version'], reason, value, editor])
            result = {'before': item['current'], 'after': value, 'preview': fingerprint, 'version': version}
            if persist:
                if fingerprint != body['preview']:
                    raise Conflict('Повторите предпросмотр перед сохранением.')
                con.execute('''insert into acme_editor_events
                    (kind,item_key,version,source_version,value_json,reason,editor,saved_at)
                    values (?,?,?,?,?,?,?,?)''', (kind, key, version + 1, item['source_version'], wire(value),
                                                   reason, editor, datetime.now(timezone.utc).isoformat()))
                con.commit()
                result['version'] += 1
            return result


@lru_cache(maxsize=1)
def carrier_at(mtime_ns):
    return json.loads(CARRIER.read_text(encoding='utf-8'))


def backend():
    return Editor(database(), carrier_at(CARRIER.stat().st_mtime_ns))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Install the additive ACME editor migration explicitly.')
    parser.add_argument('--db', help='Override the configured shared database target')
    args = parser.parse_args()
    migrate(args.db or database())
    print('ACME editor schema ready')

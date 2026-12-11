"""Независимая приёмка nested-полей ACME: отказ до слияния и настоящий retry."""

import json
import subprocess

import pytest
import test_review_lazy_independent as baseline

reviewed = baseline.reviewed

# Меняется лишь автозапуск DOM-стенда в памяти. Продукт и исходные тесты неизменны.
CHECKS = r"""
const fs = require('node:fs');
const path = require('node:path');
const Module = require('node:module');
const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const [root, sandbox, selected] = process.argv.slice(1);
const filename = path.join(root, 'tests/review_frontend.cjs');
const marker = '(task10 ? task10Main() : main()).catch(error => { console.error(error); process.exitCode = 2; });';
const source = fs.readFileSync(filename, 'utf8');
assert.equal(source.split(marker).length, 2);
process.argv = [process.execPath, filename, sandbox, '--task10'];
const harness = new Module(filename, module);
harness.filename = filename;
harness.paths = Module._nodeModulePaths(path.dirname(filename));
harness._compile(source.replace(marker,
  'module.exports = { acmeApp, chunk, jsonResponse, drain, deferred, retryButton };'), filename);
const {acmeApp, chunk, jsonResponse, drain, deferred, retryButton} = harness.exports;
const full = JSON.parse(fs.readFileSync(path.join(sandbox, 'acme-full.json'), 'utf8'));
const html = fs.readFileSync(path.join(sandbox, 'acme-basketball.html'), 'utf8');
const bootstrap = JSON.parse(html.match(/const ACME\s*=\s*(\{[\s\S]*?\});\s*<\/script>/)[1]);
const digest = file => crypto.createHash('sha256').update(fs.readFileSync(file)).digest('hex');
const sourceSha = digest(path.join(root, 'acme-basketball.js'));
assert.equal(sourceSha, digest(path.join(sandbox, 'acme-basketball.js')),
  'DOM исполняет точные байты нынешнего продукта');
const plain = value => JSON.parse(JSON.stringify(value));
const live = app => app.window.eval('ACME');
const route = row => '#/tournament/' + encodeURIComponent(row.id);
const treeTournament = full.archive.tournaments.find(row =>
  row.brackets.some(bracket => bracket.mode === 'tree' && bracket.links.length));
assert.ok(treeTournament, 'Нужна настоящая связанная сетка из носителей');
const descriptor = bootstrap.archive.tournaments.find(row => row.id === treeTournament.id);
const original = chunk(descriptor.lazy_url);
const parts = row => {
  const bracket = row.brackets.find(item => item.mode === 'tree' && item.links.length);
  assert.ok(bracket);
  const link = bracket.links[0];
  return {bracket, link, series:row.series.find(item => item.ref === link.from)};
};
assert.ok(parts(original).series.winner.names.length);
let passed = 0, gaps = 0;

function checkRendered(app, row) {
  const document = app.document;
  assert.equal(document.getElementById('tournamentContent').hidden, false);
  assert.equal(document.getElementById('tournamentLoad').hidden, true);
  assert.equal(document.getElementById('tournamentTitle').textContent, row.name);
  assert.equal(app.window.location.hash, route(row), 'Восстановился тот же турнир');
  const groups = [...document.querySelectorAll('#tournamentBracketContent .bracket-group')];
  assert.equal(groups.length, row.brackets.length, 'Сетка не заменена пустым результатом');
  const byRef = new Map(row.series.map(series => [series.ref, series]));
  groups.forEach((group, bracketIndex) => {
    const expected = row.brackets[bracketIndex];
    assert.equal(group.querySelector('h4').textContent, expected.name);
    assert.equal(group.querySelector('.bracket-note').textContent, expected.note);
    const rounds = [...group.querySelectorAll(expected.mode === 'tree' ? '.bracket-round' : '.series-round')];
    assert.deepEqual(rounds.map(node => node.querySelector('h5').textContent), expected.rounds.map(round => round.name));
    rounds.forEach((round, index) => {
      const cards = [...round.querySelectorAll('.series-card')];
      assert.deepEqual(cards.map(card => card.dataset.seriesRef), expected.rounds[index].series);
      cards.forEach(card => {
        const series = byRef.get(card.dataset.seriesRef);
        assert.ok(series);
        const sides = [...card.querySelectorAll('.series-side')];
        assert.equal(sides.length, 2);
        sides.forEach((side, sideIndex) => {
          const links = [...side.querySelectorAll('a.inline-player')];
          assert.deepEqual(links.map(link => link.textContent), series.sides[sideIndex]);
          assert.deepEqual(links.map(link => link.getAttribute('href')),
            series.sides[sideIndex].map(name => '#/player/' + encodeURIComponent(name)));
          assert.equal(side.classList.contains('winner'), series.winner?.side === sideIndex);
        });
        assert.deepEqual([...card.querySelectorAll('.leg-chip')].map(node => node.textContent),
          series.legs.map(leg => `${leg.index}. ${leg.scores[0] ?? '—'}:${leg.scores[1] ?? '—'}`));
      });
    });
    const connections = group.querySelector('.bracket-connections');
    if (expected.mode === 'list') assert.equal(connections, null, 'Список не выдумывает связи');
    else {
      assert.ok(connections);
      const labels = expected.links.map(link => {
        const from = byRef.get(link.from), to = byRef.get(link.to);
        assert.ok(from && to);
        const winner = from.winner ? from.winner.names : from.sides[0];
        return winner.join(' + ') + ' → ' + to.sides[link.side].join(' + ');
      });
      assert.equal(connections.textContent, labels.join(' · '), 'Победитель и сторона назначения не перепутаны');
    }
  });
  assert.deepEqual(app.errors, []);
}

async function retryMalformed(label, mutate) {
  let broken = true;
  const invalid = structuredClone(original);
  mutate(invalid);
  const url = descriptor.lazy_url;
  const app = acmeApp({fetch:requested => jsonResponse(requested === url && broken ? invalid : chunk(requested))});
  try {
    const item = live(app).archive.tournaments.find(row => row.id === descriptor.id);
    const before = plain(item);
    app.route(route(item)); await drain();
    const host = app.document.getElementById('tournamentLoad');
    if (!retryButton(host)) {
      const state = {label,tournament:item.id,url,lazy_url:item.lazy_url ?? null,requests:app.requests.filter(value => value === url).length,
        hidden:app.document.getElementById('tournamentContent').hidden,errors:app.errors};
      if (label.startsWith('leg-ref-')) {
        const series = parts(invalid).series;
        const originalRef = parts(original).series.legs[0].ref;
        const originalMatch = original.matches.find(match => match.ref === originalRef);
        const protocol = chunk(originalMatch.lazy_url);
        state.seriesRef=series.ref;
        state.originalRef=originalRef;
        state.invalidRef=series.legs[0].ref;
        state.originalProtocolUrl=originalMatch.lazy_url;
        state.originalSourceLength=protocol.source_text.length;
        const card = [...app.document.querySelectorAll('#tournamentBracketContent .series-card')]
          .find(node => node.dataset.seriesRef === series.ref);
        card?.querySelector('.leg-chip')?.click(); await drain();
        state.protocol = app.document.querySelector('#protocolBody pre')?.textContent;
        state.protocolRequests = app.requests.filter(value => value !== url);
        broken=false;
        app.document.getElementById('protocolModal').close();
        app.route('#/tournaments'); app.route(route(item)); await drain();
        state.afterRestoration={lazy_url:item.lazy_url ?? null,requests:app.requests.filter(value => value === url).length,
          retry:!!retryButton(host),hidden:app.document.getElementById('tournamentContent').hidden,
          savedLegRef:parts(item).series.legs[0].ref,errors:app.errors};
      }
      console.log(JSON.stringify({unexpected_acceptance:state}));
    }
    assert.ok(retryButton(host), label + ': повреждение должно отклоняться, а не становиться успешным чанком');
    assert.deepEqual(plain(item), before, label + ': никаких Object.assign/delete до валидации');
    assert.equal(item.lazy_url, url);
    assert.equal(app.requests.filter(value => value === url).length, 1);
    assert.equal(app.document.getElementById('tournamentContent').hidden, true);
    assert.deepEqual(app.errors, []);
    broken = false;
    retryButton(host).click(); await drain();
    assert.equal(app.requests.filter(value => value === url).length, 2, label + ': retry делает новый fetch');
    assert.equal(retryButton(host), undefined);
    assert.equal(Object.hasOwn(item, 'lazy_url'), false);
    checkRendered(app, original);
    const count = app.requests.length;
    app.route('#/tournaments'); app.route(route(item)); await drain();
    checkRendered(app, original);
    assert.equal(app.requests.length, count, label + ': кэшируется только успешный результат');
  } finally { app.close(); }
}

const variants = {
  winner: [
    ...[null, 'строка', false, [null], [7], [{}], [['имя']]].map((value,index) =>
      ['names-' + index, row => {parts(row).series.winner.names=value;}]),
    ['names-missing', row => {delete parts(row).series.winner.names;}],
    ...['строка', [], 7, {}].map((value,index) =>
      ['winner-' + index, row => {parts(row).series.winner=value;}]),
    ...[null, '0', '1', -1, 2, 0.5, false, [], {}].map((value,index) =>
      ['winner-side-' + index, row => {parts(row).series.winner.side=value;}]),
    ['winner-side-missing', row => {delete parts(row).series.winner.side;}],
  ],
  series: [
    ['round-null', row => {parts(row).series.round=null;}],
    ['round-object', row => {parts(row).series.round={};}],
    ['complete-string', row => {parts(row).series.complete='да';}],
    ['complete-null', row => {parts(row).series.complete=null;}],
    ...[null, 'имя', [['имя']], [[null], ['имя']], [['имя'], [{}]]].map((value,index) =>
      ['sides-' + index, row => {parts(row).series.sides=value;}]),
    ...[null, '1:0', [1], [1,'0']].map((value,index) =>
      ['wins-' + index, row => {parts(row).series.wins=value;}]),
    ['stage-object', row => {parts(row).series.stage={};}],
    ['league-array', row => {parts(row).series.league=[];}],
    ['aggregate-object', row => {parts(row).series.aggregate={};}],
    ['legs-null', row => {parts(row).series.legs=null;}],
    ['leg-null', row => {parts(row).series.legs[0]=null;}],
    ['leg-ref-null', row => {parts(row).series.legs[0].ref=null;}],
    ['leg-ref-empty', row => {parts(row).series.legs[0].ref='';}],
    ...[null, '1', 0, -1, 1.5].map((value,index) =>
      ['leg-index-' + index, row => {parts(row).series.legs[0].index=value;}]),
    ...[null, '1:0', [1], [1,{}]].map((value,index) =>
      ['leg-scores-' + index, row => {parts(row).series.legs[0].scores=value;}]),
  ],
  rounds: [
    ['brackets-null', row => {row.brackets=null;}],
    ['bracket-array', row => {row.brackets[0]=[];}],
    ['bracket-name-null', row => {parts(row).bracket.name=null;}],
    ['bracket-mode-unknown', row => {parts(row).bracket.mode='иная';}],
    ['bracket-note-number', row => {parts(row).bracket.note=7;}],
    ['rounds-null', row => {parts(row).bracket.rounds=null;}],
    ['round-null', row => {parts(row).bracket.rounds[0]=null;}],
    ['round-name-null', row => {parts(row).bracket.rounds[0].name=null;}],
    ...[null, 'серия', [null], [{}], ['нет-такой-серии']].map((value,index) =>
      ['round-series-' + index, row => {parts(row).bracket.rounds[0].series=value;}]),
    ['series-row-removed', row => {row.series=row.series.filter(item => item.ref !== parts(row).link.from);} ],
    ['series-related-ref-removed', row => {
      const ref=parts(row).link.from;
      row.series=row.series.filter(item => item.ref !== ref);
      row.series_refs=row.series_refs.filter(item => item !== ref);
    }],
    ['series-ref-duplicate', row => {row.series_refs.push(row.series_refs[0]);}],
  ],
  links: [
    ...[null, 'связь', [null], [[]]].map((value,index) =>
      ['links-' + index, row => {parts(row).bracket.links=value;}]),
    ...['from','to'].flatMap(key => [null, [], {}, 'нет-такой-серии', ''].map((value,index) =>
      [key + '-' + index, row => {parts(row).link[key]=value;}])),
    ...[null, '0', '1', -1, 2, 0.5, false, [], {}].map((value,index) =>
      ['link-side-' + index, row => {parts(row).link.side=value;}]),
    ['link-side-missing', row => {delete parts(row).link.side;}],
  ],
  related_legs: [
    ['leg-ref-outside-history', row => {parts(row).series.legs[0].ref='нет-такого-протокола';}],
    ['leg-ref-removed-history', row => {
      const ref=parts(row).series.legs[0].ref;
      row.matches=row.matches.filter(match => match.ref !== ref);
      row.match_refs=row.match_refs.filter(item => item !== ref);
      row.stages.forEach(stage => {stage.match_refs=stage.match_refs.filter(item => item !== ref);});
    }],
  ],
};

async function positive(label, item, mutate = () => {}) {
  const url=item.lazy_url, expected=chunk(url);
  mutate(expected);
  const app=acmeApp({fetch:requested => jsonResponse(requested === url ? expected : chunk(requested))});
  try {
    app.route(route(item)); await drain();
    assert.equal(retryButton(app.document.getElementById('tournamentLoad')), undefined, label);
    assert.equal(app.requests.filter(value => value === url).length, 1);
    checkRendered(app, expected);
    const count=app.requests.length;
    app.route('#/tournaments'); app.route(route(item)); await drain();
    checkRendered(app, expected);
    assert.equal(app.requests.length, count);
  } finally {app.close();}
}

async function validTree() {
  let rightWinner = 0, rightTarget = 0;
  for (const row of full.archive.tournaments.filter(row => row.brackets.some(item => item.mode === 'tree'))) {
    const detail=chunk(bootstrap.archive.tournaments.find(item => item.id === row.id).lazy_url);
    for (const bracket of detail.brackets) for (const link of bracket.links) {
      rightWinner += Number(detail.series.find(series => series.ref === link.from).winner?.side === 1);
      rightTarget += Number(link.side === 1);
    }
    await positive(row.name, bootstrap.archive.tournaments.find(item => item.id === row.id));
  }
  assert.ok(rightWinner > 0 && rightTarget > 0, 'Проверены победители справа и обе стороны назначения');
}

async function validList() {
  const lists=full.archive.tournaments.filter(row => row.brackets.length
    && row.brackets.every(item => item.mode === 'list' && item.links.length === 0));
  assert.ok(lists.length);
  for (const row of lists) await positive(row.name, bootstrap.archive.tournaments.find(item => item.id === row.id));
}

async function optionalFields() {
  for (const absent of [true,false]) for (const mode of ['tree','list']) {
    await positive('optional-' + mode + '-' + absent, descriptor, row => {
      row.series.forEach(series => {
        for (const key of ['winner','aggregate','stage','league']) {
          if (absent) delete series[key]; else series[key]=null;
        }
      });
      if (mode === 'list') row.brackets.forEach(bracket => {bracket.mode='list';bracket.links=[];});
    });
  }
}

async function validLegProtocol() {
  const url=descriptor.lazy_url, series=parts(original).series;
  const match=original.matches.find(row => row.ref === series.legs[0].ref);
  const protocol=chunk(match.lazy_url);
  assert.ok(protocol.source_text.length, 'Исходный чанк действительно содержит сохранённый протокол');
  const app=acmeApp();
  try {
    app.route(route(descriptor)); await drain();
    const card=[...app.document.querySelectorAll('#tournamentBracketContent .series-card')]
      .find(node => node.dataset.seriesRef === series.ref);
    assert.ok(card);
    card.querySelector('.leg-chip').click(); await drain();
    assert.deepEqual(app.requests,[url,match.lazy_url]);
    assert.equal(app.document.querySelector('#protocolBody pre').textContent,protocol.source_text);
    assert.equal(app.document.querySelector('#protocolBody .protocol-score').textContent,
      protocol.scores.join(':'));
    assert.deepEqual(app.errors,[]);
    const count=app.requests.length;
    app.document.getElementById('protocolModal').close(); card.querySelector('.leg-chip').click(); await drain();
    assert.equal(app.requests.length,count,'Валидный протокол игры серии кэшируется');
  } finally {app.close();}
}

async function repeatedRetry() {
  const url=descriptor.lazy_url;
  let requests=0;
  const app=acmeApp({fetch:requested => {
    const row=chunk(requested);
    if (requested === url && ++requests < 3) {
      if (requests === 1) parts(row).series.winner.names=[null];
      else parts(row).link.side=2;
    }
    return jsonResponse(row);
  }});
  try {
    const item=live(app).archive.tournaments.find(row => row.id === descriptor.id), before=plain(item);
    app.route(route(item)); await drain();
    const host=app.document.getElementById('tournamentLoad');
    for (let count=1;count<=2;count++) {
      assert.equal(requests,count); assert.ok(retryButton(host));
      assert.deepEqual(plain(item),before);
      retryButton(host).click(); await drain();
    }
    assert.equal(requests,3); assert.equal(retryButton(host),undefined);
    checkRendered(app,original);
  } finally {app.close();}
}

async function record(label, action) {
  try {await action();passed++;console.log(JSON.stringify({result:'PASS',case:selected,label}));}
  catch(error) {gaps++;console.log(JSON.stringify({result:'GAP',case:selected,label,error:error.stack}));}
}
async function main() {
  if (variants[selected]) for (const [label,mutate] of variants[selected]) await record(label,() => retryMalformed(label,mutate));
  else await record(selected, {valid_tree:validTree,valid_list:validList,valid_leg_protocol:validLegProtocol,
    optional:optionalFields,repeated_retry:repeatedRetry}[selected]);
  console.log(JSON.stringify({summary:true,case:selected,passed,gaps,source_sha256:sourceSha}));
  if (gaps) process.exitCode=1;
}
main().catch(error => {console.error(error.stack);process.exitCode=2;});
"""


@pytest.mark.parametrize("case", [
    "winner", "series", "rounds", "links", "related_legs", "valid_tree", "valid_list",
    "optional", "repeated_retry", "valid_leg_protocol",
])
def test_nested_bracket_contract(reviewed, case):
    """Настоящий чанк турнира: каждая порча отдельно, затем восстановление того же UI."""
    run = subprocess.run(
        ["node", "-e", CHECKS, str(baseline.ROOT), str(reviewed["path"]), case],
        cwd=baseline.ROOT, capture_output=True, text=True, encoding="utf-8", timeout=240,
        check=False,
    )
    (reviewed["path"] / f"wave2-{case}.log").write_text(run.stdout + run.stderr, encoding="utf-8")
    assert run.returncode == 0, run.stdout + run.stderr
    records = [json.loads(line) for line in run.stdout.splitlines() if line.startswith("{")]
    summaries = [row for row in records if row.get("summary")]
    assert len(summaries) == 1 and summaries[0]["passed"] > 0 and summaries[0]["gaps"] == 0

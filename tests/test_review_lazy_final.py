"""Дополнительная независимая приёмка формы, ACME-кэша и поздних ответов."""

import json
import subprocess

import pytest
import test_review_lazy_independent as baseline

reviewed = baseline.reviewed

# Не правим R4-файл: его DOM-стенд загружается без финального автозапуска.
# Проверяемый продукт исполняется как есть; инъекции касаются только fetch JSON.
CHECKS = r"""
const fs = require('node:fs');
const path = require('node:path');
const Module = require('node:module');
const assert = require('node:assert/strict');
const [root, sandbox, selected] = process.argv.slice(1);
const filename = path.join(root, 'tests/review_frontend.cjs');
const marker = '(task10 ? task10Main() : main()).catch(error => { console.error(error); process.exitCode = 2; });';
const source = fs.readFileSync(filename, 'utf8');
assert.equal(source.split(marker).length, 2, 'Единственная точка автозапуска R4');
process.argv = [process.execPath, filename, sandbox, '--task10'];
const harness = new Module(filename, module);
harness.filename = filename;
harness.paths = Module._nodeModulePaths(path.dirname(filename));
harness._compile(source.replace(marker,
  'module.exports = { acmeApp, chunk, jsonResponse, drain, deferred, retryButton };'), filename);
const {acmeApp, chunk, jsonResponse, drain, deferred, retryButton} = harness.exports;
const full = JSON.parse(fs.readFileSync(path.join(sandbox, 'acme-full.json'), 'utf8'));
const live = app => app.window.eval('ACME');
let assertions = 0;
const done = () => { assertions++; };
const route = (kind, item) => '#/' + (kind === 'dossier' ? 'player/' + encodeURIComponent(item.player)
  : 'tournament/' + encodeURIComponent(item.id));
const hostFor = (app, kind) => app.document.getElementById({index:'matchFeed',tournament:'tournamentLoad',
  dossier:'playerDossier',protocol:'protocolBody',standing:'tournamentTablesContainer'}[kind]);

async function retryMalformed(kind, mutate) {
  let broken = true, affected;
  const app = acmeApp({fetch:url => {
    const value = chunk(url);
    if (url === affected && broken) return jsonResponse(mutate(structuredClone(value)));
    return jsonResponse(value);
  }});
  try {
    let descriptor;
    if (kind === 'index') { descriptor=live(app).match_index; affected=descriptor.lazy_url; app.route('#archive'); }
    if (kind === 'tournament' || kind === 'dossier') {
      descriptor=kind === 'tournament' ? live(app).archive.tournaments[0] : live(app).archive.players[0];
      affected=descriptor.lazy_url; app.route(route(kind,descriptor));
    }
    if (kind === 'protocol') {
      app.route('#archive'); await drain();
      affected=chunk(app.data.match_index.lazy_url).matches[0].lazy_url;
      descriptor=live(app).match_index.matches[0];
      app.document.querySelector('#matchFeed .protocol-button').click();
    }
    if (kind === 'standing') {
      descriptor=live(app).standings[0]; affected=descriptor.lazy_url;
      const node=app.document.querySelector('#standingsList details');
      node.open=true; node.dispatchEvent(new app.window.Event('toggle'));
    }
    await drain();
    const host=kind === 'standing' ? app.document.querySelector('#standingsList .standing-content') : hostFor(app,kind);
    if (!retryButton(host) && kind === 'tournament') {
      const initial={lazy_url:descriptor.lazy_url ?? null,loadKey:host.dataset.loadKey ?? null,
        count:app.requests.filter(url => url === affected).length,text:host.textContent};
      broken=false;app.route('#/tournaments');app.route(route(kind,descriptor));await drain();
      console.log(JSON.stringify({unexpected_acceptance:{initial,
        after_reenter:{lazy_url:descriptor.lazy_url ?? null,count:app.requests.filter(url => url === affected).length,
          content_hidden:app.document.getElementById('tournamentContent').hidden,errors:app.errors}}}));
    }
    assert.ok(retryButton(host), kind + ': malformed обязан дать retry; ' + JSON.stringify({
      lazy_url:descriptor?.lazy_url ?? null, requests:app.requests.filter(url => url === affected).length,
      text:host.textContent.slice(0,300), content_hidden:app.document.getElementById('tournamentContent').hidden,
      errors:app.errors}));
    if (descriptor) assert.equal(descriptor.lazy_url,affected,kind + ': указатель сохраняется до валидации');
    const before=app.requests.filter(url => url === affected).length;
    broken=false; retryButton(host).click(); await drain();
    assert.equal(app.requests.filter(url => url === affected).length,before+1,kind + ': retry обязан сделать НОВЫЙ fetch');
    assert.equal(retryButton(host),undefined,kind + ': валидный ответ убирает retry');
    if (kind === 'index') { assert.equal(host.querySelectorAll('.match-card').length,24); app.document.getElementById('showFullFeed').click(); assert.equal(host.querySelectorAll('.match-card').length,742); }
    if (kind === 'protocol') assert.ok(host.querySelector('pre').textContent.length);
    if (kind === 'tournament') assert.equal(app.document.getElementById('tournamentContent').hidden,false);
    if (kind === 'dossier') assert.ok(host.querySelector('.match-card'));
    if (kind === 'standing') assert.ok(host.querySelector('tbody'));
    assert.deepEqual(app.errors,[]);
    done();
  } finally { app.close(); }
}

async function strictShape() {
  for (const kind of ['index','tournament','dossier','protocol','standing']) {
    for (const value of [null,[],7,'повреждённый', {prototype:{}}, JSON.parse('{"__proto__":{}}')])
      await retryMalformed(kind,() => value);
  }
  await retryMalformed('index',row => ({...row,matches:[row.matches[0],...row.matches.slice(0,-1)]}));
  await retryMalformed('index',row => ({...row,matches:row.matches.map((game,i) => i ? game : {...game,scores_final:'true'})}));
  await retryMalformed('tournament',row => ({...row,id:'чужой'}));
  await retryMalformed('tournament',row => ({...row,stages:[{name:'неизвестная',match_refs:['нет-в-срезе']}]}));
  await retryMalformed('tournament',row => ({...row,brackets:[{links:[],rounds:[{series:null}]}]}));
  await retryMalformed('dossier',row => ({...row,player:'чужой'}));
  await retryMalformed('dossier',row => ({...row,stats:{...row.stats,matches:'много'}}));
  await retryMalformed('dossier',row => ({...row,rivals:[{player:'x',matches:1,wins:null,losses:0,draws:0}]}));
  await retryMalformed('protocol',row => ({...row,source_text:[]}));
  await retryMalformed('protocol',row => { delete row.source_text; return row; });
  await retryMalformed('protocol',row => ({...row,links:[['vk',{}]]}));
  await retryMalformed('protocol',row => ({...row,scores_final:null}));
  await retryMalformed('standing',row => ({...row,ref:'чужой'}));
  await retryMalformed('standing',row => ({...row,rows:[{constructor:{}}]}));
  await retryMalformed('standing',row => { delete row.source_text; return row; });
}

async function localCache() {
  // Успешный {} в общем NSTData не должен отравлять локальный ACME-кэш.
  const app=acmeApp({fetch:url => app.requests.length === 1 ? jsonResponse({}) : jsonResponse(chunk(url))});
  try {
    const person=app.data.archive.players[0], url=person.lazy_url;
    await app.window.NSTData.load({lazy_url:url});
    app.route(route('dossier',person)); await drain();
    assert.equal(app.requests.filter(value => value === url).length,2);
    assert.equal(app.document.getElementById('playerTitle').textContent,person.player);
    assert.ok(app.document.querySelector('#playerDossier .match-card'));
    const before=app.requests.length;
    app.route('#/players'); app.route(route('dossier',person)); await drain();
    assert.equal(app.requests.length,before,'Успех ACME не требует нового fetch');
    await app.window.NSTData.load({lazy_url:url});
    assert.equal(app.requests.length,before,'Кэш общего loader не переопределён ACME');
    assert.deepEqual(app.errors,[]); done();
  } finally { app.close(); }

  // Досье + модалка — два host и один URL; отказ не отравляет ни одного.
  for (const malformed of [false,true]) {
    const wait=deferred(); let url, first=true;
    const shared=acmeApp({fetch:requested => requested === url && first ? wait.promise : jsonResponse(chunk(requested))});
    try {
      const person=shared.data.archive.players[0]; url=person.lazy_url;
      shared.route(route('dossier',person));
      const card=[...shared.document.querySelectorAll('#playersGrid .player-card')]
        .find(node => node.querySelector('h3').textContent === person.player);
      card.querySelector('button').click();
      assert.equal(shared.requests.filter(value => value === url).length,1);
      first=false; wait.resolve(jsonResponse(malformed ? {} : chunk(url))); await drain();
      const routeHost=shared.document.getElementById('playerDossier'), modal=shared.document.getElementById('playerModalBody');
      if (malformed) {
        assert.ok(retryButton(routeHost)); assert.ok(retryButton(modal));
        retryButton(routeHost).click(); retryButton(modal).click(); await drain();
        assert.equal(shared.requests.filter(value => value === url).length,2,'Два retry тоже дедуплицируются');
      }
      assert.ok(routeHost.querySelector('.match-card')); assert.ok(modal.querySelector('.match-card'));
      assert.equal(retryButton(routeHost),undefined); assert.equal(retryButton(modal),undefined);
      assert.deepEqual(shared.errors,[]); done();
    } finally { shared.close(); }
  }
}

async function lateResponses() {
  for (const kind of ['tournament','dossier']) for (const fail of [false,true]) {
    const waiting=new Map();
    const app=acmeApp({fetch:url => { const wait=deferred(); waiting.set(url,wait); return wait.promise; }});
    try {
      const rows=kind === 'tournament' ? app.data.archive.tournaments : app.data.archive.players;
      const [a,b]=rows, aUrl=a.lazy_url,bUrl=b.lazy_url;
      app.route(route(kind,a)); app.route(route(kind,b));
      waiting.get(bUrl).resolve(jsonResponse(chunk(bUrl))); await drain();
      const host=hostFor(app,kind), previous=host.innerHTML;
      waiting.get(aUrl).resolve(fail ? {ok:true,json:async () => {throw new SyntaxError('обрыв JSON');}} : jsonResponse({}));
      await drain();
      assert.equal(host.innerHTML,previous,'Поздний отказ не заменяет текущий host');
      assert.equal(retryButton(host),undefined);
      app.route(route(kind,a));
      assert.equal(app.requests.filter(url => url === aUrl).length,2,'Поздний отказ не отравляет новый fetch');
      waiting.get(aUrl).resolve(jsonResponse(chunk(aUrl))); await drain();
      assert.equal(app.document.getElementById(kind === 'dossier' ? 'playerTitle' : 'tournamentTitle').textContent,
        kind === 'dossier' ? a.player : a.name);
      assert.deepEqual(app.errors,[]); done();
    } finally { app.close(); }
  }
  for (const kind of ['tournament','dossier']) {
    const waiting=new Map();
    const app=acmeApp({fetch:url => {const wait=deferred();waiting.set(url,wait);return wait.promise;}});
    try {
      const [a,b]=kind === 'tournament' ? app.data.archive.tournaments : app.data.archive.players;
      const aUrl=a.lazy_url,bUrl=b.lazy_url;
      app.route(route(kind,a)); app.route(route(kind,b)); app.route(route(kind,a));
      assert.equal(app.requests.filter(url => url === aUrl).length,1,'A→B→A разделяет pending A');
      waiting.get(aUrl).resolve(jsonResponse(chunk(aUrl))); await drain();
      const text=hostFor(app,kind).innerHTML;
      waiting.get(bUrl).resolve(jsonResponse(chunk(bUrl))); await drain();
      assert.equal(hostFor(app,kind).innerHTML,text,'Поздний B не меняет новое поколение A');
      assert.deepEqual(app.errors,[]); done();
    } finally { app.close(); }
  }
  for (const closed of [false,true]) {
    const pending=new Map();
    const app=acmeApp({hash:'#archive',fetch:url => {
      const value=chunk(url); if (value.matches) return jsonResponse(value);
      const wait=deferred();pending.set(url,wait);return wait.promise;
    }});
    try {
      await drain(); const buttons=app.document.querySelectorAll('#matchFeed .protocol-button');
      buttons[0].click(); const first=[...pending.keys()][0];
      app.document.getElementById('protocolModal').close();
      if (!closed) {
        buttons[1].click(); const second=[...pending.keys()][1];
        pending.get(second).resolve(jsonResponse(chunk(second))); await drain();
      }
      const host=hostFor(app,'protocol'), before=host.innerHTML;
      pending.get(first).resolve(jsonResponse({})); await drain();
      assert.equal(host.innerHTML,before,'Поздний malformed не меняет закрытый/другой протокол');
      assert.equal(retryButton(host),undefined);
      assert.equal(app.document.getElementById('protocolModal').open,!closed);
      buttons[0].click(); assert.equal(app.requests.filter(url => url === first).length,2);
      pending.get(first).resolve(jsonResponse(chunk(first))); await drain();
      assert.ok(host.querySelector('pre')); assert.deepEqual(app.errors,[]); done();
    } finally { app.close(); }
  }
}

async function canonical() {
  const canonical=full.matches.find(game => game.source_ref === 'a49cd26cc30d4695ad2d:5');
  assert.equal(canonical.scores_final,true); assert.deepEqual(canonical.scores,[78,78]);
  const mark = value => {
    if (value.ref === canonical.ref) Object.assign(value,{scores:[78,78],scores_final:true,
      display_scores:[90,102],overtime_score:[12,24],phase:'overtime',note:'78:78 (12:24 ОТ)'});
    (value.matches || []).forEach(mark); return value;
  };
  const app=acmeApp({hash:'#archive',fetch:url => jsonResponse(mark(chunk(url)))});
  try {
    await drain();
    const game=chunk(app.data.match_index.lazy_url).matches.find(row => row.ref === canonical.ref);
    app.document.getElementById('showFullFeed').click();
    const buttons=app.document.querySelectorAll('#matchFeed .protocol-button');
    const index=chunk(app.data.match_index.lazy_url).matches.findIndex(row => row.ref === canonical.ref);
    assert.equal(buttons[index].closest('.match-card').querySelector('.match-stage b').textContent,'78:78');
    buttons[index].click(); await drain();
    assert.equal(app.document.querySelector('#protocolBody .protocol-score').textContent,'78:78');
    const requests=app.requests.length;
    app.document.getElementById('protocolModal').close(); buttons[index].click(); await drain();
    assert.equal(app.requests.length,requests,'Canonical протокол кэшируется');
    app.route('#/player/' + encodeURIComponent(game.sides[0][0])); await drain();
    assert.ok([...app.document.querySelectorAll('#playerDossier .match-stage b')].some(node => node.textContent === '78:78'));
    assert.deepEqual(app.errors,[]); done();
  } finally { app.close(); }
}

async function nestedWinner() {
  // winner.names используется как массив в bracket.links; повреждение должно
  // отклоняться ДО удаления lazy_url, иначе retry остаётся декоративным.
  await retryMalformed('tournament',row => {
    const bracket=row.brackets.find(item => item.mode === 'tree' && item.links.length);
    assert.ok(bracket,'Настоящий fixture-турнир уже содержит связи сетки');
    const series=row.series.find(item => item.ref === bracket.links[0].from);
    assert.ok(Array.isArray(series.winner.names),'Валидный исходник содержит массив победителей');
    series.winner.names='не-массив'; // Единственное отличие от настоящего чанка.
    return row;
  });
}

const cases={strict_shape:strictShape,local_cache:localCache,late_responses:lateResponses,
  canonical_scores:canonical,nested_winner:nestedWinner};
cases[selected]().then(() => console.log(JSON.stringify({case:selected,passed:assertions,gaps:0})))
  .catch(error => {console.error(error.stack);process.exitCode=1;});
"""


@pytest.mark.parametrize("case", ["strict_shape", "local_cache", "late_responses", "canonical_scores", "nested_winner"])
def test_additional_independent_lazy_risks(reviewed, case):
    """Настоящий неизменённый JS: инъекция ответа не должна отравить кэш и retry."""
    run = subprocess.run(["node", "-e", CHECKS, str(baseline.ROOT), str(reviewed["path"]), case],
                         cwd=baseline.ROOT, capture_output=True, text=True, encoding="utf-8",
                         check=False, timeout=180)
    (reviewed["path"] / f"independent-{case}.log").write_text(run.stdout + run.stderr, encoding="utf-8")
    assert run.returncode == 0, run.stdout + run.stderr
    results = [json.loads(line) for line in run.stdout.splitlines() if line.startswith("{")]
    assert len(results) == 1 and results[0]["passed"] > 0 and results[0]["gaps"] == 0

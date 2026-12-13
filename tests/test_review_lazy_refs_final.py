"""Независимая регрессия current-chunk leg refs и восстановления настоящего протокола."""

import json
import subprocess

import pytest
import test_review_lazy_independent as baseline

reviewed = baseline.reviewed

# Меняется только автозапуск старого DOM-стенда в памяти, не проверяемый продукт.
CHECKS = r"""
const fs = require('node:fs');
const path = require('node:path');
const Module = require('node:module');
const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const [root, sandbox, selected] = process.argv.slice(1);
const filename = path.join(root, 'tests/review_frontend.cjs');
const source = fs.readFileSync(filename, 'utf8');
const marker = '(task10 ? task10Main() : main()).catch(error => { console.error(error); process.exitCode = 2; });';
assert.equal(source.split(marker).length, 2);
process.argv = [process.execPath, filename, sandbox, '--task10'];
const harness = new Module(filename, module);
harness.filename = filename;
harness.paths = Module._nodeModulePaths(path.dirname(filename));
harness._compile(source.replace(marker,
  'module.exports = { acmeApp, chunk, jsonResponse, drain, retryButton };'), filename);
const {acmeApp, chunk, jsonResponse, drain, retryButton} = harness.exports;
const hash = name => crypto.createHash('sha256').update(fs.readFileSync(name)).digest('hex');
const sourceSha = hash(path.join(root, 'acme-compact.js'));
assert.equal(sourceSha, hash(path.join(sandbox, 'acme-compact.js')),
  'Исполняются точные байты нынешнего продукта');
const plain = row => JSON.parse(JSON.stringify(row));
const live = app => app.window.eval('ACME');
const route = row => '#/tournament/' + encodeURIComponent(row.id);
const bootstrap = JSON.parse(fs.readFileSync(path.join(sandbox, 'acme-basketball.html'), 'utf8')
  .match(/const ACME\s*=\s*(\{[\s\S]*?\});\s*<\/script>/)[1]);
const descriptor = bootstrap.archive.tournaments.find(row =>
  chunk(row.lazy_url).brackets.some(bracket => bracket.mode === 'tree' && bracket.links.length));
assert.ok(descriptor);
const url = descriptor.lazy_url, original = chunk(url);
// Прежняя независимая проба портила первую связанную серию; здесь последняя игра последней серии.
const series = original.series.at(-1), leg = series.legs.at(-1);
assert.ok(original.series.length > 1 && leg);
const game = original.matches.find(row => row.ref === leg.ref), protocol = chunk(game.lazy_url);
assert.ok(protocol.source_text.length > 0, 'Положительный исходник существует и непуст');
const other = bootstrap.archive.tournaments.find(row => row.id !== descriptor.id
  && chunk(row.lazy_url).matches.some(match => !original.match_refs.includes(match.ref)));
assert.ok(other);
const foreign = chunk(other.lazy_url).matches.find(match => !original.match_refs.includes(match.ref));
const lastLeg = row => row.series.at(-1).legs.at(-1);
const removeGame = row => {
  row.matches = row.matches.filter(match => match.ref !== leg.ref);
  row.match_refs = row.match_refs.filter(ref => ref !== leg.ref);
  row.stages.forEach(stage => {stage.match_refs = stage.match_refs.filter(ref => ref !== leg.ref);});
};
const cards = app => [...app.document.querySelectorAll('#tournamentBracketContent .series-card')];
const selectedChip = app => cards(app).find(card => card.dataset.seriesRef === series.ref)
  .querySelectorAll('.leg-chip')[series.legs.length - 1];
let passed = 0;

async function membership() {
  const variants = [
    ['unknown-with-protocol-recovery', row => {lastLeg(row).ref = 'нет-протокола-независимый-ref';}],
    ['removed-with-protocol-recovery', removeGame],
    ['preloaded-other-tournament', row => {lastLeg(row).ref = foreign.ref;}, 'other'],
    ['preloaded-index-not-current-membership', removeGame, 'index'],
  ];
  for (const [label, mutate, preload] of variants) {
    const invalid = structuredClone(original);
    mutate(invalid);
    let broken = true;
    const app = acmeApp({fetch:requested => jsonResponse(requested === url && broken ? invalid : chunk(requested))});
    try {
      if (preload === 'other') {
        app.route(route(other)); await drain();
        const neighbor = live(app).archive.tournaments.find(row => row.id === other.id);
        assert.equal(Object.hasOwn(neighbor, 'lazy_url'), false);
        assert.ok(neighbor.matches.some(match => match.ref === foreign.ref));
        assert.equal(app.document.getElementById('tournamentTitle').textContent, other.name);
      }
      if (preload === 'index') {
        app.route('#archive'); await drain();
        assert.ok(live(app).matches.some(match => match.ref === leg.ref));
        assert.equal(app.document.querySelectorAll('#matchFeed .match-card').length, 24); app.document.getElementById('showFullFeed').click();
        assert.equal(app.document.querySelectorAll('#matchFeed .match-card').length, 742);
      }
      const beforeRequests = app.requests.length;
      const item = live(app).archive.tournaments.find(row => row.id === descriptor.id), before = plain(item);
      app.route(route(descriptor)); await drain();
      const host = app.document.getElementById('tournamentLoad');
      assert.deepEqual(plain(item), before, label + ': отказ до Object.assign/delete');
      assert.equal(item.lazy_url, url);
      assert.equal(app.document.getElementById('tournamentContent').hidden, true);
      assert.ok(retryButton(host), label + ': рабочий retry, не пустой протокол');
      assert.deepEqual(app.requests.slice(beforeRequests), [url]);
      assert.deepEqual(app.errors, []);
      broken = false;
      retryButton(host).click(); await drain();
      assert.deepEqual(app.requests.slice(beforeRequests), [url, url], label + ': тот же чанк refetch-ится');
      assert.equal(Object.hasOwn(item, 'lazy_url'), false);
      assert.equal(retryButton(host), undefined);
      assert.equal(app.document.getElementById('tournamentContent').hidden, false);
      assert.equal(app.window.location.hash, route(descriptor));
      assert.equal(app.document.getElementById('tournamentTitle').textContent, original.name);
      assert.deepEqual(plain(item.series), original.series);
      assert.deepEqual(plain(item.matches), original.matches);
      assert.deepEqual(cards(app).map(card => card.dataset.seriesRef),
        original.brackets.flatMap(bracket => bracket.rounds.flatMap(round => round.series)));
      const chip = selectedChip(app);
      assert.equal(chip.textContent, `${leg.index}. ${leg.scores[0] ?? '—'}:${leg.scores[1] ?? '—'}`);
      chip.click(); await drain();
      assert.deepEqual(app.requests.slice(beforeRequests), [url, url, game.lazy_url]);
      assert.equal(app.document.getElementById('protocolModal').open, true);
      assert.equal(app.document.querySelector('#protocolBody pre').textContent, protocol.source_text,
        label + ': восстановлен настоящий текст, не сообщение о якобы утраченном исходнике');
      assert.equal(app.document.querySelector('#protocolBody .protocol-score').textContent, protocol.scores.join(':'));
      const count = app.requests.length;
      app.document.getElementById('protocolModal').close();
      app.route('#/tournaments'); app.route(route(descriptor)); await drain();
      selectedChip(app).click(); await drain();
      assert.equal(app.requests.length, count, label + ': кэшируются только успешные чанк и протокол');
      assert.equal(app.document.querySelector('#protocolBody pre').textContent, protocol.source_text);
      assert.deepEqual(app.errors, []);
      console.log(JSON.stringify({result:'PASS', label, preload:preload || null,
        tournament:descriptor.id, series:series.ref, ref:leg.ref, source_length:protocol.source_text.length,
        tournament_requests:2, protocol_requests:1}));
      passed++;
    } finally {app.close();}
  }
}

async function incomplete() {
  // Допустимые пустые legs не требуют выдуманного протокола или победителя.
  for (const mode of ['tree', 'list', 'empty']) {
    const expected = structuredClone(original);
    expected.series.forEach(row => {
      row.complete = false; row.legs = []; row.wins = [null, null];
      delete row.match_refs;
      for (const key of ['winner', 'aggregate', 'stage', 'league']) {
        if (mode === 'tree') delete row[key]; else row[key] = null;
      }
    });
    expected.matches.forEach(row => {
      row.scores = [null, null]; row.display_scores = [null, null]; row.outcomes = ['none', 'none'];
    });
    expected.brackets.forEach(bracket => {bracket.mode = mode === 'tree' ? 'tree' : 'list'; bracket.links = [];});
    if (mode === 'empty') {expected.series = []; expected.series_refs = []; expected.brackets = [];}
    const app = acmeApp({fetch:requested => jsonResponse(requested === url ? expected : chunk(requested))});
    try {
      app.route(route(descriptor)); await drain();
      const item = live(app).archive.tournaments.find(row => row.id === descriptor.id);
      assert.deepEqual(app.requests, [url]);
      assert.equal(Object.hasOwn(item, 'lazy_url'), false);
      assert.equal(retryButton(app.document.getElementById('tournamentLoad')), undefined);
      assert.equal(app.document.getElementById('tournamentContent').hidden, false);
      assert.deepEqual(plain(item.series), expected.series);
      assert.deepEqual(plain(item.matches), expected.matches);
      assert.equal(app.document.querySelectorAll('#tournamentBracketContent .leg-chip').length, 0);
      assert.equal(cards(app).length, expected.brackets.flatMap(bracket => bracket.rounds.flatMap(round => round.series)).length);
      const scores = [...app.document.querySelectorAll('#tournamentStageGroups .match-stage b')];
      assert.equal(scores.length, expected.matches.length);
      assert.ok(scores.every(node => node.textContent === '—:—'), 'Неизвестный счёт не превращается в 0:0');
      const links = app.document.querySelectorAll('#tournamentBracketContent .bracket-connections');
      assert.equal(links.length, mode === 'tree' ? expected.brackets.length : 0);
      assert.ok([...links].every(node => node.textContent === ''));
      if (mode === 'empty') assert.match(app.document.getElementById('tournamentBracketContent').textContent, /нет плей-офф/);
      app.route('#/tournaments'); app.route(route(descriptor)); await drain();
      assert.deepEqual(app.requests, [url]);
      assert.deepEqual(app.errors, []);
      console.log(JSON.stringify({result:'PASS', label:'incomplete-' + mode, series:expected.series.length,
        matches:expected.matches.length, legs:0, requests:1}));
      passed++;
    } finally {app.close();}
  }
}

({membership, incomplete}[selected])().then(() =>
  console.log(JSON.stringify({summary:true, selected, passed, gaps:0, source_sha256:sourceSha})))
  .catch(error => {console.error(error.stack); process.exitCode = 1;});
"""


@pytest.mark.parametrize("case,expected", [("membership", 4), ("incomplete", 3)])
def test_current_chunk_membership_and_protocol_recovery(reviewed, case, expected):
    """Чужой кэш не заменяет текущую историю; retry восстанавливает реальный протокол."""
    run = subprocess.run(
        ["node", "-e", CHECKS, str(baseline.ROOT), str(reviewed["path"]), case],
        cwd=baseline.ROOT, capture_output=True, text=True, encoding="utf-8", timeout=180,
        check=False,
    )
    (reviewed["path"] / f"refs-final-{case}.log").write_text(run.stdout + run.stderr, encoding="utf-8")
    assert run.returncode == 0, run.stdout + run.stderr
    records = [json.loads(line) for line in run.stdout.splitlines() if line.startswith("{")]
    summaries = [row for row in records if row.get("summary")]
    assert len(summaries) == 1 and summaries[0]["passed"] == expected and summaries[0]["gaps"] == 0

// Проверяет реальный рендер истории игрока без браузера, базы и сети.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const ROOT = path.resolve(__dirname, '..');
const source = fs.readFileSync(path.join(ROOT, 'soccer.js'), 'utf8');

function element(id = '') {
  const classes = new Set();
  return {
    id, dataset: {}, style: {}, inert: false, isConnected: true, innerHTML: '', textContent: '',
    classList: {
      contains: name => classes.has(name),
      add: name => classes.add(name),
      remove: name => classes.delete(name),
    },
    focus() {},
    querySelector() { return element('modal-close'); },
  };
}

const overlay = element('playerModal');
const header = element('modalHeader');
const body = element('modalBody');
const elements = { playerModal: overlay, modalHeader: header, modalBody: body };
const window = {
  location: { hash: '#/leaderboard' },
  scrollY: 0,
  addEventListener() {},
  scrollTo() {},
};
const document = {
  readyState: 'loading',
  activeElement: element('opener'),
  body: { style: {}, children: [element('main'), overlay] },
  addEventListener() {},
  getElementById: id => elements[id] || null,
};

const matches = [
  { category: 'unknown', result: 'ПОБЕДА', opponent: 'Соперник', score_for: null, score_against: null, ot: true },
  { category: 'one-sided', result: 'ПОРАЖЕНИЕ', opponent: 'Соперник', score_for: 3, score_against: null },
  { category: 'known-zero', result: 'НИЧЬЯ', opponent: 'Соперник', score_for: 0, score_against: 0, score_kind: 'goals' },
  { category: 'text-outcome', result: 'ПОБЕДА', opponent: 'Соперник', score_for: 0, score_against: 0,
    score_kind: 'unknown', note: 'Победа Игрок' },
  { category: 'technical', result: 'ТП (ПОБЕДА)', opponent: 'Соперник', score_for: null, score_against: null,
    is_technical: true, pk: true },
  { category: 'series', result: 'ПОБЕДА', opponent: 'Соперник', score_for: 2, score_against: 1,
    score_kind: 'series', is_series: true, pk: true },
  { category: 'technical-known', result: 'ТП (ПОБЕДА)', opponent: 'Соперник', score_for: 5, score_against: 0,
    is_technical: true },
];
const player = {
  player: 'Игрок', avatar: 'player.svg', league: 'Высшая', is_active: true, status_badge: 'Активен',
  active_elo: null, peak_elo: null, rated_games: 0, matches: matches.length, wins: 4, losses: 1, draws: 1,
  win_rate: 66.7, goals_for: 0, goals_against: 0, clean_sheets: 0,
  reg_wins: 1, ot_wins: 1, pk_wins: 1, technical_wins: 1, technical_losses: 0,
  clutch_win_rate: 50, clutch_wins: 1, clutch_total: 2, match_history: matches,
};
const context = {
  DATA: {
    profiles: [player, { player: 'Соперник', avatar: 'opponent.svg' }],
    statistics_policy: { scopes: {} },
  },
  NSTAvatar: { of: () => 'fallback.svg' },
  document,
  window,
  history: { pushState(_state, _title, hash) { window.location.hash = hash; } },
  URLSearchParams,
  console,
};

overlay.querySelector = () => element('modal-close');
vm.createContext(context);
vm.runInContext(source, context, { filename: 'soccer.js' });
vm.runInContext('openPlayerModal("Игрок")', context);

function row(category) {
  const marker = `<div class="match-history-row" data-cat="${category}">`;
  const start = body.innerHTML.indexOf(marker);
  assert.notEqual(start, -1, `Строка истории ${category} должна отрендериться`);
  const next = body.innerHTML.indexOf('<div class="match-history-row"', start + marker.length);
  return body.innerHTML.slice(start, next === -1 ? undefined : next);
}

function scoreBox(category) {
  return row(category).match(/<div class="mhr-score-box">[\s\S]*?<\/div>/)?.[0] || '';
}

function visibleText(html) {
  return html.replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ').trim();
}

function assertUnknownScore(category) {
  const score = scoreBox(category);
  assert.match(score, /class="mhr-score-unknown"/);
  assert.match(score, /title="Счёт голов неизвестен"/);
  assert.match(score, /aria-label="Счёт голов неизвестен"/);
  assert.match(visibleText(score), /Счёт голов неизвестен/);
  assert.doesNotMatch(score, /null|undefined|mhr-score-num|:/);
}

assertUnknownScore('unknown');
assertUnknownScore('one-sided');
assertUnknownScore('text-outcome');
assertUnknownScore('technical');

const knownZero = scoreBox('known-zero');
assert.match(knownZero, /<span class="mhr-score-num[^\"]*">0<\/span>/);
assert.match(knownZero, /<span class="mhr-score-divider">:<\/span>/);
assert.equal((knownZero.match(/<span class="mhr-score-num[^\"]*">0<\/span>/g) || []).length, 2);

const textResult = row('text-outcome');
assert.match(textResult, />ПОБЕДА<\/span>/, 'Текстовый исход остаётся видимым без счёта голов');
const technicalResult = row('technical');
assert.match(technicalResult, />ТП \(ПОБЕДА\)<\/span>/, 'ТП остаётся видимым без счёта голов');
assert.match(technicalResult, /title="Пенальти">ПЕН<\/span>/, 'Метка пенальти сохраняется');
assert.match(row('unknown'), /title="Овертайм">ОТ<\/span>/, 'Метка овертайма сохраняется');

const series = row('series');
assert.match(scoreBox('series'), /<span class="mhr-score-num[^\"]*">2<\/span>/);
assert.match(series, /<small>счёт серии<\/small>/, 'Метка серии и её счёт сохраняются');
assert.match(series, /title="Пенальти">ПЕН<\/span>/);

const technicalKnown = row('technical-known');
assert.match(technicalKnown, />ТП \(ПОБЕДА\)<\/span>/);
assert.match(scoreBox('technical-known'), />5<\/span>[\s\S]*>0<\/span>/,
  'Известный формальный счёт ТП не меняется');

assert.equal(vm.runInContext('hasGoalScore(DATA.profiles[0].match_history[3])', context), false,
  'Счёт с score_kind=unknown остаётся исключён из голевой статистики соперников');
console.log('История игрока: неизвестный счёт, исходы и метки ОТ/ПЕН/серии: OK');

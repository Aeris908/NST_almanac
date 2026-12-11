// Независимо проверяет настоящий рендер истории игрока в памяти, без БД, сети и payload сайта.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const ROOT = path.resolve(__dirname, '..');
const source = fs.readFileSync(path.join(ROOT, 'soccer.js'), 'utf8');

function element(id = '', tagName = 'DIV') {
  const classes = new Set();
  return {
    id, tagName, dataset: {}, style: {}, inert: false, isConnected: true,
    innerHTML: '', textContent: '',
    classList: {
      contains: name => classes.has(name),
      add: name => classes.add(name),
      remove: name => classes.delete(name),
    },
    focus() {},
    querySelector() { return element('modal-close', 'BUTTON'); },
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
  {
    category: 'null-null', result: 'ПОБЕДА', opponent: 'Нулевой архив',
    score_for: null, score_against: null, score_kind: 'unknown',
    outcome: ['win', 'loss'], ot: true,
  },
  {
    category: 'one-sided-null', result: 'ПОРАЖЕНИЕ', opponent: 'Односторонняя запись',
    score_for: 4, score_against: null, outcome: ['loss', 'win'],
  },
  {
    category: 'unknown-zero', result: 'ПОБЕДА', opponent: 'Нулевая заглушка',
    score_for: 0, score_against: 0, score_kind: 'unknown',
    outcome: ['win', 'loss'],
  },
  {
    category: 'known-zero', result: 'НИЧЬЯ', opponent: 'Известный ноль',
    score_for: 0, score_against: 0, score_kind: 'goals',
    outcome: ['none', 'none'],
  },
  {
    category: 'unknown-goals', result: 'ПОБЕДА', opponent: 'Неизвестные голы',
    score_for: 99, score_against: 88, score_kind: 'unknown',
    outcome: ['win', 'loss'],
  },
  {
    category: 'technical-numeric', result: 'ТП (ПОБЕДА)', opponent: 'Технический соперник',
    score_for: 5, score_against: 0, score_kind: 'goals',
    is_technical: true, outcome: ['win', 'loss'],
  },
  {
    category: 'technical-unknown', result: 'ТП (ПОБЕДА)', opponent: 'Техническая заглушка',
    score_for: null, score_against: null, score_kind: 'unknown',
    is_technical: true, outcome: ['win', 'loss'], pk: true,
  },
  {
    category: 'series', result: 'ПОБЕДА', opponent: 'Серийный соперник',
    score_for: 2, score_against: 1, score_kind: 'series',
    is_series: true, outcome: ['win', 'loss'], pk: true,
  },
];
const player = {
  player: 'Игрок', avatar: 'player.svg', league: 'Высшая', is_active: true,
  status_badge: 'Активен', active_elo: null, peak_elo: null, rated_games: 0,
  matches: matches.length, wins: 5, losses: 1, draws: 1, win_rate: 71.4,
  goals_for: 5, goals_against: 0, clean_sheets: 0, reg_wins: 1,
  ot_wins: 1, pk_wins: 1, technical_wins: 2, technical_losses: 0,
  clutch_win_rate: 50, clutch_wins: 1, clutch_total: 2, match_history: matches,
};
const context = {
  DATA: {
    profiles: [
      player,
      ...matches.map(match => ({player: match.opponent, avatar: 'opponent.svg'})),
    ],
    statistics_policy: {scopes: {}},
  },
  NSTAvatar: {of: () => 'fallback.svg'},
  document,
  window,
  history: {pushState(_state, _title, hash) { window.location.hash = hash;}},
  URLSearchParams,
  console,
};

overlay.querySelector = () => element('modal-close', 'BUTTON');
vm.createContext(context);
vm.runInContext(source, context, {filename: 'soccer.js'});
vm.runInContext('openPlayerModal("Игрок")', context);

const failures = [];
let passed = 0;
function check(name, assertion) {
  try {
    assertion();
    passed += 1;
  } catch (error) {
    failures.push(`${name}: ${error.message}`);
  }
}

function row(category) {
  const marker = `<div class="match-history-row" data-cat="${category}">`;
  const start = body.innerHTML.indexOf(marker);
  assert.notEqual(start, -1, `строка истории ${category} должна быть отрисована`);
  const next = body.innerHTML.indexOf('<div class="match-history-row"', start + marker.length);
  return body.innerHTML.slice(start, next === -1 ? undefined : next);
}

function scoreBox(category) {
  return row(category).match(/<div class="mhr-score-box">[\s\S]*?<\/div>/)?.[0] || '';
}

function visibleText(html) {
  return html.replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ').trim();
}

function assertUnknown(category, result) {
  const score = scoreBox(category);
  check(`${category}: явный класс неизвестного счёта`, () => assert.match(score, /class="mhr-score-unknown"/));
  check(`${category}: понятный видимый русский текст`, () =>
    assert.match(visibleText(score), /Счёт голов неизвестен/));
  check(`${category}: допустимая подсказка`, () => {
    assert.match(score, /title="Счёт голов неизвестен"/);
    assert.match(score, /aria-label="Счёт голов неизвестен"/);
  });
  check(`${category}: нет ложного счёта`, () => {
    assert.doesNotMatch(score, /null|undefined|mhr-score-num|0:0|99:88|:/);
  });
  check(`${category}: факт исхода не исчез`, () => assert(row(category).includes(`>${result}<`)));
}

assertUnknown('null-null', 'ПОБЕДА');
assertUnknown('one-sided-null', 'ПОРАЖЕНИЕ');
assertUnknown('unknown-zero', 'ПОБЕДА');
assertUnknown('unknown-goals', 'ПОБЕДА');
assertUnknown('technical-unknown', 'ТП (ПОБЕДА)');

check('известный нулевой счёт сохранён', () => {
  const score = scoreBox('known-zero');
  assert.equal((score.match(/<span class="mhr-score-num[^\"]*">0<\/span>/g) || []).length, 2);
  assert.match(score, /<span class="mhr-score-divider">:<\/span>/);
});
check('известный числовой счёт ТП сохранён', () => {
  const score = scoreBox('technical-numeric');
  assert.match(score, />5<\/span>[\s\S]*>0<\/span>/);
  assert.match(row('technical-numeric'), />ТП \(ПОБЕДА\)<\/span>/);
});
check('метки ОТ, ПЕН и серии сохранены', () => {
  assert.match(row('null-null'), /title="Овертайм">ОТ<\/span>/);
  assert.match(row('technical-unknown'), /title="Пенальти">ПЕН<\/span>/);
  assert.match(scoreBox('series'), />2<\/span>[\s\S]*>1<\/span>/);
  assert.match(row('series'), /<small>счёт серии<\/small>/);
  assert.match(row('series'), /title="Пенальти">ПЕН<\/span>/);
});

check('hasGoalScore не принимает неизвестные голы', () => {
  assert.equal(vm.runInContext('hasGoalScore(DATA.profiles[0].match_history[0])', context), false);
  assert.equal(vm.runInContext('hasGoalScore(DATA.profiles[0].match_history[2])', context), false);
  assert.equal(vm.runInContext('hasGoalScore(DATA.profiles[0].match_history[4])', context), false);
  assert.equal(vm.runInContext('hasGoalScore(DATA.profiles[0].match_history[3])', context), true);
  assert.equal(vm.runInContext('hasGoalScore(DATA.profiles[0].match_history[5])', context), false);
  assert.equal(vm.runInContext('hasGoalScore(DATA.profiles[0].match_history[7])', context), false);
});

check('карточка главного соперника не суммирует неизвестные голы', () => {
  const opponents = body.innerHTML.split('Официальные протоколы матчей игрока')[0];
  assert.match(opponents, /Неизвестные голы/);
  assert.doesNotMatch(opponents, /99|88|99:88|null:null/);
});

check('неизвестные значения не читаются повторно для суммы голов соперника', () => {
  let forReads = 0;
  let againstReads = 0;
  const unknownMatch = {
    category: 'getter-probe', result: 'ПОБЕДА', opponent: 'Проверка суммы',
    score_kind: 'unknown', outcome: ['win', 'loss'],
    get score_for() { forReads += 1; return 99; },
    get score_against() { againstReads += 1; return 88; },
  };
  context.DATA.profiles[0].match_history = [unknownMatch];
  context.DATA.profiles[0].matches = 1;
  context.DATA.profiles.push({player: 'Проверка суммы', avatar: 'opponent.svg'});
  vm.runInContext('openPlayerModal("Игрок")', context);
  assert.equal(forReads, 1, 'нет второго чтения значения для начисления голов');
  assert.equal(againstReads, 1, 'нет второго чтения пропущенных голов');
});

if (failures.length) {
  console.error(`Независимая UI-проверка: ${passed} прошло, ${failures.length} не прошло`);
  for (const failure of failures) console.error(`- ${failure}`);
  process.exitCode = 1;
} else {
  console.log(`Независимая UI-проверка неизвестного счёта: ${passed} проверок OK`);
}

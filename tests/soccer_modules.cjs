// Контракты роутера и настоящий bootstrap страницы на синтетических данных в памяти.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const ROOT = path.resolve(__dirname, '..');
const source = fs.readFileSync(path.join(ROOT, 'soccer-router.js'), 'utf8');
const {create} = require(path.join(ROOT, 'soccer-router.js'));
const tabs = ['leaderboard', 'players', 'seasons', 'teams', 'special', 'h2h', 'clutch'];
const globalNames = ['handleRouting', 'switchTab', 'viewAddress', 'clearMatchAddress', 'searchAddress'];

function element(id = '') {
  const classes = new Set();
  const attributes = {};
  return {
    id, tagName: 'DIV', dataset: {}, style: {}, value: '', textContent: '', inert: false,
    htmlWrites: 0,
    get innerHTML() { return this.html || ''; },
    set innerHTML(value) { this.html = value; this.htmlWrites++; },
    isConnected: true, focusCount: 0,
    classList: {
      contains: name => classes.has(name),
      add: name => classes.add(name),
      remove: name => classes.delete(name),
      toggle(name, on) {
        const selected = on === undefined ? !classes.has(name) : on;
        selected ? classes.add(name) : classes.delete(name);
        return selected;
      },
    },
    setAttribute(name, value) { attributes[name] = value; },
    getAttribute: name => attributes[name],
    focus() { this.focusCount++; },
    querySelector: () => null,
    querySelectorAll: () => [],
    addEventListener() {},
  };
}

function fixture(hash = '#/leaderboard', withRouter = true) {
  const elements = Object.fromEntries([
    ...tabs.map(tab => 'tab-' + tab), 'tableSearch', 'cardsSearch', 'routeNotice',
    'currentViewLink', 'playerModal', 'modalHeader', 'modalBody', 'mainContent',
    'tableBody', 'cardsGrid', 'seasonsBar', 'seasonDetails', 'teamTournamentsBar',
    'teamTournamentDetailContainer', 'specialTournamentsBar', 'specialTournamentDetailContainer',
  ].map(id => [id, element(id)]));
  elements['tab-leaderboard'].classList.add('active');
  const close = element();
  elements.playerModal.querySelector = () => close;
  const buttons = tabs.map(tab => {
    const button = element();
    button.setAttribute('onclick', "switchTab('" + tab + "')");
    return button;
  });
  const filters = Object.fromEntries(['leaderboard', 'players'].map(tab => [tab,
    ['all', 'active', 'Высшая'].map(filter => {
      const button = element();
      button.setAttribute('onclick', "filterDivision('" + filter + "', this)");
      return button;
    }),
  ]));
  const timers = new Map();
  const listeners = new Map();
  const calls = [];
  let nextTimer = 0;
  let entries = [{hash, state: null}];
  let index = 0;
  const location = {hash};
  Object.defineProperty(location, 'href', {get: () => 'https://example.test/soccer.html' + location.hash});
  const win = {
    location, URLSearchParams, console, scrollY: 140,
    setTimeout(callback, delay) { timers.set(++nextTimer, {callback, delay}); return nextTimer; },
    clearTimeout(id) { timers.delete(id); },
    addEventListener(name, handler) {
      if (!listeners.has(name)) listeners.set(name, new Set());
      listeners.get(name).add(handler);
    },
    removeEventListener(name, handler) { listeners.get(name)?.delete(handler); },
    scrollTo(...args) { calls.push(['scroll', ...args]); },
  };
  function dispatch(name) {
    for (const handler of [...(listeners.get(name) || [])]) handler({type: name});
  }
  function traverse(next) {
    if (next < 0 || next >= entries.length) return;
    const old = location.hash;
    index = next;
    location.hash = entries[index].hash;
    dispatch('popstate');
    if (old !== location.hash) dispatch('hashchange');
  }
  win.history = {
    pushState(state, __, value) {
      calls.push(['push', value]);
      entries = entries.slice(0, index + 1);
      entries.push({hash: value, state});
      index++;
      location.hash = value;
    },
    replaceState(state, __, value) {
      calls.push(['replace', value]);
      entries[index] = {hash: value, state};
      location.hash = value;
    },
    back() { traverse(index - 1); },
    forward() { traverse(index + 1); },
    get length() { return entries.length; },
    get state() { return entries[index].state; },
  };
  const document = {
    readyState: 'loading', activeElement: element('opener'),
    body: {style: {}, children: [elements.mainContent, elements.playerModal]},
    addEventListener() {},
    getElementById: id => elements[id] || null,
    querySelector: query => query === 'main' ? elements.mainContent : null,
    querySelectorAll(query) {
      if (query === '.view-content') return tabs.map(tab => elements['tab-' + tab]);
      if (query === '.nav-btn') return buttons;
      for (const tab of ['leaderboard', 'players']) {
        if (query === '#tab-' + tab + ' .filter-tabs .filter-btn') return filters[tab];
      }
      return [];
    },
  };
  const data = {
    profiles: [{player: 'Kunio', lazy_url: 'unused.json'}, {player: 'A & Б/#'}].map(profile => ({
      is_active: true, league: 'Высшая', active_elo: null, peak_elo: null,
      matches: 0, wins: 0, losses: 0, win_rate: 0, goal_diff: 0, ...profile,
    })),
    seasons: [{id: '4'}, {id: 6}].map(season => ({
      name: 'Тестовый сезон', year: '2026', matches: [], ...season,
    })),
    team_tournaments: [{id: 'team_1'}, {id: 'Кубок / &'}].map(tournament => ({
      title: 'Тестовый командный турнир', matches: [], ...tournament,
    })),
    special_tournaments: [{id: 'cup_1', title: 'Тестовый спецтурнир', category: 'Соло', matches: []}],
  };
  const state = {
    currentDivisionFilter: 'active', playerCardFilter: 'all',
    selectedSeasonId: '6', seasonPlayerFilter: 'all', seasonLeagueFilter: 'all', seasonSubTab: 'matches',
    selectedTeamTournId: 'team_1', teamSubTab: 'matches', teamPairFilter: 'all',
    selectedSpecialTournId: 'cup_1', specialSubTab: 'matches', specialPlayerFilter: 'all',
  };
  const ui = {
    hidePlayerModal() { elements.playerModal.classList.remove('active'); },
    openPlayerModal(name) { calls.push(['profile', name]); elements.playerModal.classList.add('active'); },
    routeNotice(text) { elements.routeNotice.textContent = text; },
  };
  for (const name of ['renderTable', 'renderCards', 'renderClutch', 'renderSeasonsBar', 'renderSeasonDetails',
    'renderTeamTournaments', 'renderSpecialTournaments', 'renderH2H', 'drawBracketConnectors']) {
    ui[name] = (...args) => calls.push([name, ...args]);
  }
  win.document = document;
  win.window = win;
  const router = withRouter ? create({window: win, document, data, state, ui}) : null;
  return {
    win, document, data, state, ui, router, elements, buttons, filters, calls, listeners,
    dispatch,
    active: () => tabs.filter(tab => elements['tab-' + tab].classList.contains('active')),
    flush(delay = 0) {
      for (const [id, timer] of [...timers]) {
        if (timer.delay > delay || !timers.has(id)) continue;
        timers.delete(id);
        timer.callback();
      }
    },
  };
}

function exportsTest() {
  const f = fixture();
  assert.deepEqual(Object.keys(require(path.join(ROOT, 'soccer-router.js'))), ['create']);
  assert.equal(globalThis.NSTSoccerRouter, undefined);
  vm.runInNewContext(source, {window: f.win, URLSearchParams});
  assert.equal(typeof f.win.NSTSoccerRouter.create, 'function');
  assert.equal(f.listeners.size, 0);
  for (const name of globalNames) assert.equal(f.win[name], undefined);
  f.router.installGlobals();
  for (const name of globalNames) assert.equal(f.win[name], f.router[name]);
  assert.equal(f.win.start, undefined);
  assert.equal(f.win.stop, undefined);
  const other = {};
  f.router.installGlobals(other);
  assert.deepEqual(Object.keys(other).sort(), [...globalNames].sort());
  other.switchTab('h2h');
  assert.deepEqual(f.active(), ['h2h']);
  assert.equal(f.win.location.hash, '#/h2h');
}

function routesTest() {
  for (const hash of ['', '#/bad', '#/season/404', '#/team/%', '#/special/404', '#/player/%', '#/player/missing']) {
    const f = fixture(hash);
    assert.doesNotThrow(() => f.router.handleRouting(), hash);
    assert.deepEqual(f.active(), ['leaderboard'], hash);
    if (hash) assert.equal(f.win.location.hash, '#/leaderboard', hash);
    assert.equal(f.calls.filter(call => call[0] === 'push').length, 0, hash);
  }
  for (const tab of tabs) {
    const f = fixture('#/' + tab);
    f.router.handleRouting();
    assert.deepEqual(f.active(), [tab]);
    assert.equal(f.buttons[tabs.indexOf(tab)].getAttribute('aria-pressed'), 'true');
    assert.equal(f.buttons.filter(button => button.classList.contains('active')).length, 1);
  }
  const player = fixture('#/player/' + encodeURIComponent('A & Б/#'));
  player.router.handleRouting();
  assert.deepEqual(player.calls, [['profile', 'A & Б/#']]);
  const lower = fixture('#/player/kunio');
  lower.router.handleRouting();
  assert.deepEqual(lower.calls, [['profile', 'kunio']]);
  const season = fixture('#/season/4?view=playoff&player=A+%26+%D0%91&league=' + encodeURIComponent('Высшая') + '&match=game-1');
  season.router.handleRouting();
  assert.deepEqual(season.active(), ['seasons']);
  assert.equal(season.state.selectedSeasonId, '4');
  assert.equal(season.state.seasonPlayerFilter, 'A & Б');
  assert.equal(season.state.seasonLeagueFilter, 'Высшая');
  assert.equal(season.state.seasonSubTab, 'playoff');
  season.router.handleRouting();
  assert.equal(season.state.seasonPlayerFilter, 'A & Б');
  assert.equal(season.win.history.length, 1);
  season.flush(60);
  assert(season.calls.some(call => call[0] === 'drawBracketConnectors'));
  for (const [kind, tab, id, filter] of [
    ['team', 'teams', 'Кубок / &', 'pair'], ['special', 'special', 'cup_1', 'player'],
  ]) {
    const f = fixture('#/' + kind + '/' + encodeURIComponent(id) + '?view=tables&' + filter + '=A%20%26%20B');
    f.router.handleRouting();
    assert.deepEqual(f.active(), [tab]);
    assert.equal(kind === 'team' ? f.state.teamSubTab : f.state.specialSubTab, 'tables');
    assert.equal(kind === 'team' ? f.state.teamPairFilter : f.state.specialPlayerFilter, 'A & B');
  }
  for (const tab of ['leaderboard', 'players']) {
    const f = fixture('#/' + tab + '?q=A+%26+%D0%91&filter=' + encodeURIComponent('Высшая'));
    f.router.handleRouting();
    assert.equal(f.elements[tab === 'leaderboard' ? 'tableSearch' : 'cardsSearch'].value, 'A & Б');
    assert.equal(tab === 'leaderboard' ? f.state.currentDivisionFilter : f.state.playerCardFilter, 'Высшая');
  }
  const invalid = fixture('#/season/6?view=invalid');
  invalid.router.handleRouting();
  assert.equal(invalid.state.seasonSubTab, 'matches');
  invalid.win.location.hash = '#/players?filter=invalid';
  invalid.router.handleRouting();
  assert.equal(invalid.state.playerCardFilter, 'all');
  invalid.win.location.hash = '#/leaderboard?filter=invalid';
  invalid.router.handleRouting();
  assert.equal(invalid.state.currentDivisionFilter, 'active');
}

function addressesTest() {
  const f = fixture('#/season/4?view=matches&match=game-1');
  f.router.handleRouting();
  f.state.seasonSubTab = 'tables';
  f.state.seasonPlayerFilter = 'A & Б';
  f.state.seasonLeagueFilter = 'Высшая';
  f.router.viewAddress('season', '4');
  let params = new URLSearchParams(f.win.location.hash.split('?')[1]);
  assert.equal(params.get('view'), 'tables');
  assert.equal(params.get('player'), 'A & Б');
  assert.equal(params.get('league'), 'Высшая');
  assert.equal(params.get('match'), 'game-1');
  assert.equal(f.elements.currentViewLink.href, f.win.location.href);
  assert.equal(f.win.history.length, 1);
  f.router.clearMatchAddress();
  params = new URLSearchParams(f.win.location.hash.split('?')[1]);
  assert.equal(params.has('match'), false);
  assert.equal(params.get('player'), 'A & Б');
  f.router.viewAddress('season', '6');
  assert.equal(new URLSearchParams(f.win.location.hash.split('?')[1]).has('match'), false);
  const before = f.win.location.hash;
  f.router.viewAddress('team', 'team_1');
  f.router.searchAddress('players', 'cardsSearch', 'all');
  assert.equal(f.win.location.hash, before);
  f.win.location.hash = '#/season/4?match=game-2';
  f.router.clearMatchAddress();
  assert.equal(f.win.location.hash, '#/season/4');
  for (const [kind, tab, id] of [['team', 'teams', 'Кубок / &'], ['special', 'special', 'cup_1']]) {
    const t = fixture('#/' + kind + '/' + encodeURIComponent(id) + '?match=one');
    t.router.handleRouting();
    t.router.viewAddress(kind, id);
    assert.equal(t.win.location.hash.split('?')[0], '#/' + kind + '/' + encodeURIComponent(id));
    assert.equal(new URLSearchParams(t.win.location.hash.split('?')[1]).get('match'), 'one');
    assert.deepEqual(t.active(), [tab]);
  }
  const search = fixture('#/players');
  search.router.handleRouting();
  search.elements.cardsSearch.value = 'A & Б';
  search.router.searchAddress('players', 'cardsSearch', 'Высшая');
  params = new URLSearchParams(search.win.location.hash.split('?')[1]);
  assert.equal(params.get('q'), 'A & Б');
  assert.equal(params.get('filter'), 'Высшая');
  assert.equal(search.filters.players[2].classList.contains('active'), true);
  assert.equal(search.win.history.length, 1);
  search.state.selectedSeasonId = '4';
  search.router.switchTab('seasons');
  assert.equal(search.win.location.hash, '#/season/4');
  const length = search.win.history.length;
  search.router.switchTab('seasons');
  assert.equal(search.win.history.length, length);
}

function historyTest() {
  const f = fixture('#/players?q=Kunio&filter=all');
  f.router.handleRouting();
  f.router.start();
  f.router.start();
  assert.equal(f.listeners.get('popstate').size, 1);
  assert.equal(f.listeners.get('hashchange').size, 1);
  f.router.switchTab('h2h');
  f.calls.length = 0;
  f.win.history.back();
  f.flush();
  assert.deepEqual(f.active(), ['players']);
  assert.equal(f.calls.filter(call => call[0] === 'renderCards').length, 1);
  assert.equal(f.elements.cardsSearch.value, 'Kunio');
  f.win.history.forward();
  f.flush();
  assert.deepEqual(f.active(), ['h2h']);
  assert.equal(f.calls.filter(call => call[0] === 'renderH2H').length, 1);
  assert.equal(f.win.history.length, 2);
  // Событие popstate без hashchange тоже обязано восстановить экран.
  f.win.location.hash = '#/team/team_1?view=playoff&pair=A%20%26%20B&match=m1';
  f.dispatch('popstate');
  f.flush();
  assert.deepEqual(f.active(), ['teams']);
  assert.equal(f.state.teamPairFilter, 'A & B');
  assert.equal(f.state.teamSubTab, 'playoff');
  f.flush(60);
  assert(f.calls.some(call => call.join('|') === 'drawBracketConnectors|teamBracketWrapper|teamBracketContainer|teamBracketSvg'));
  f.win.location.hash = '#/special/cup_1?view=tables&player=Kunio';
  f.dispatch('hashchange');
  f.flush();
  assert.deepEqual(f.active(), ['special']);
  assert.equal(f.state.specialPlayerFilter, 'Kunio');
  f.win.location.hash = '#/players';
  f.dispatch('hashchange');
  f.router.stop();
  f.flush();
  assert.deepEqual(f.active(), ['special']);
  assert.equal(f.listeners.get('popstate').size, 0);
  assert.equal(f.listeners.get('hashchange').size, 0);
  f.router.stop();
  f.router.start();
  f.dispatch('hashchange');
  f.router.switchTab('h2h');
  f.flush();
  assert.deepEqual(f.active(), ['h2h']);
  // Не кешируем последний hash: профиль пока сам вызывает pushState.
  f.win.history.pushState(null, '', '#/player/Kunio');
  f.elements.playerModal.classList.add('active');
  f.win.history.back();
  f.flush();
  assert.equal(f.elements.playerModal.classList.contains('active'), false);
  assert.deepEqual(f.active(), ['h2h']);
}

function pageFixture(hash, readyState = 'loading') {
  const f = fixture(hash, false);
  const context = vm.createContext(f.win);
  context.DATA = f.data;
  context.NSTData = {ready(item) { return !item.lazy_url; }};
  context.NSTAvatar = {of: () => 'fixture.svg'};
  context.MutationObserver = class { observe() {} };
  const storage = new Map();
  context.sessionStorage = {getItem: key => storage.get(key), setItem: (key, value) => storage.set(key, value)};
  const errors = [];
  context.console = {...console, error: (...args) => errors.push(args.map(String).join(' '))};
  f.document.readyState = readyState;
  // Порядок задаёт настоящий шаблон. Роутер и слушатели устанавливает только soccer.js.
  const template = fs.readFileSync(path.join(ROOT, 'templates/soccer_page.html'), 'utf8');
  const scripts = [...template.matchAll(/<script\s+src="([^"]+)"[^>]*>/g)].map(match => match[1]);
  assert(scripts.includes('soccer-router.js'), 'Страница должна загружать модуль роутера');
  assert(scripts.indexOf('soccer-router.js') < scripts.indexOf('soccer.js'));
  for (const filename of scripts.filter(name => ['soccer-router.js', 'soccer.js'].includes(name))) {
    vm.runInContext(fs.readFileSync(path.join(ROOT, filename), 'utf8'), context, {filename});
  }
  if (readyState === 'loading') {
    assert.equal(f.listeners.get('hashchange')?.size || 0, 0);
    f.dispatch('DOMContentLoaded');
  }
  assert.deepEqual(errors, [], 'Штатный initPortal должен завершаться без перехваченных ошибок');
  assert.equal(f.listeners.get('hashchange')?.size, 1);
  assert.equal(f.listeners.get('popstate')?.size, 1);
  assert.equal(f.win.handleRouting, vm.runInContext('soccerRouter.handleRouting', context));
  for (const name of globalNames) {
    assert.equal(f.win[name], vm.runInContext('soccerRouter.' + name, context));
  }
  return {...f, context, errors};
}

function integrationTest() {
  const f = pageFixture('#/season/4?view=tables&player=Kunio&league=' + encodeURIComponent('Высшая'));
  const {context} = f;
  assert.deepEqual(f.active(), ['seasons']);
  assert.equal(vm.runInContext('selectedSeasonId', context), '4');
  assert.equal(vm.runInContext('seasonSubTab', context), 'tables');
  assert.equal(vm.runInContext('seasonPlayerFilter', context), 'Kunio');
  assert.equal(vm.runInContext('seasonLeagueFilter', context), 'Высшая');
  const returnHash = f.win.location.hash;
  // Настоящие inline-обработчики профиля должны вызывать уже новый глобальный роутер.
  vm.runInContext("openPlayerModal('Kunio')", context);
  assert.equal(f.win.location.hash, '#/player/Kunio');
  assert.equal(f.elements.playerModal.classList.contains('active'), true);
  assert.equal(f.elements.mainContent.inert, true);
  f.win.history.back();
  f.flush();
  assert.equal(f.elements.playerModal.classList.contains('active'), false);
  assert.equal(f.elements.mainContent.inert, false);
  assert.equal(f.document.activeElement.focusCount, 1);
  assert.deepEqual(f.active(), ['seasons']);
  f.win.history.forward();
  f.flush();
  assert.equal(f.elements.playerModal.classList.contains('active'), true);
  // Закрытие после обычного открытия сохраняет фильтры исходного сезона.
  f.win.history.back();
  f.flush();
  vm.runInContext("openPlayerModal('Kunio'); closePlayerModal()", context);
  assert.equal(f.win.location.hash, returnHash);
  assert.equal(vm.runInContext('seasonSubTab', context), 'tables');
  assert.equal(vm.runInContext('seasonPlayerFilter', context), 'Kunio');
  // Внешний обработчик меняет живой let, а не устаревшую копию state.
  vm.runInContext("selectedSeasonId = '6'; switchTab('seasons')", context);
  assert.equal(f.win.location.hash, '#/season/6?' + new URLSearchParams({
    view: 'tables', player: 'Kunio', league: 'Высшая',
  }));
  vm.runInContext("seasonSubTab='playoff'; viewAddress('season', selectedSeasonId)", context);
  assert.equal(new URLSearchParams(f.win.location.hash.split('?')[1]).get('view'), 'playoff');
  assert.equal(f.calls.filter(call => call[0] === 'push').length, 3);
  assert.match(f.elements.seasonDetails.innerHTML, /Тестовый сезон/);
  assert.deepEqual(f.errors, []);
}

function pageHistoryTest() {
  const returnHash = '#/players?' + new URLSearchParams({q: 'Kunio', filter: 'Высшая'});
  const f = pageFixture(returnHash, 'complete');
  const {context} = f;
  assert.equal(f.elements.cardsSearch.value, 'Kunio');
  assert.equal(vm.runInContext('playerCardFilter', context), 'Высшая');
  f.win.switchTab('leaderboard');
  const cardsBefore = f.elements.cardsGrid.htmlWrites;
  f.win.history.back();
  f.flush();
  assert.deepEqual(f.active(), ['players']);
  assert.equal(f.elements.cardsGrid.htmlWrites, cardsBefore + 1, 'popstate + hashchange: один рендер карточек');
  assert.equal(f.win.location.hash, returnHash);
  const tableBefore = f.elements.tableBody.htmlWrites;
  f.win.history.forward();
  f.flush();
  assert.deepEqual(f.active(), ['leaderboard']);
  assert.equal(f.elements.tableBody.htmlWrites, tableBefore + 1, 'forward: один рендер таблицы');
  assert.equal(f.win.history.length, 2);

  f.win.location.hash = '#/season/4?view=tables&player=Kunio&league=' + encodeURIComponent('Высшая');
  const seasonBefore = f.elements.seasonDetails.htmlWrites;
  f.dispatch('popstate');
  f.flush();
  assert.deepEqual(f.active(), ['seasons']);
  assert.equal(f.elements.seasonDetails.htmlWrites, seasonBefore + 1, 'popstate без hashchange');
  assert.equal(vm.runInContext('seasonPlayerFilter', context), 'Kunio');
  f.win.location.hash = '#/special/cup_1?view=about&player=Kunio';
  const specialBefore = f.elements.specialTournamentDetailContainer.htmlWrites;
  f.dispatch('hashchange');
  f.flush();
  assert.deepEqual(f.active(), ['special']);
  assert.equal(f.elements.specialTournamentDetailContainer.htmlWrites, specialBefore + 1, 'hashchange без popstate');
  assert.equal(vm.runInContext('specialPlayerFilter', context), 'Kunio');

  const profileReturn = f.win.location.hash;
  f.win.openPlayerModal('Kunio');
  assert.equal(f.win.history.state.nstSoccerProfileReturn, profileReturn);
  f.win.history.back();
  f.flush();
  assert.equal(f.elements.playerModal.classList.contains('active'), false);
  f.win.history.forward();
  f.flush();
  assert.equal(f.elements.playerModal.classList.contains('active'), true);
  f.win.closePlayerModal();
  assert.equal(f.win.location.hash, profileReturn, 'Закрытие после forward возвращает контекст спецтурнира');
  assert.deepEqual(f.active(), ['special']);
  assert.equal(f.elements.mainContent.inert, false);
  assert.equal(f.document.body.style.overflow, '');
  assert(f.calls.some(call => call[0] === 'scroll' && call[2] === 140));
  assert.deepEqual(f.errors, []);
}

function pageRoutesTest() {
  for (const [kind, id, tab, output, stateField, filter, updateFilter, updateView] of [
    ['season', '4', 'seasons', 'seasonDetails', 'seasonPlayerFilter', 'player', 'filterSeasonPlayer', 'switchSeasonSubTab'],
    ['team', 'Кубок / &', 'teams', 'teamTournamentDetailContainer', 'teamPairFilter', 'pair', 'filterTeamPair', 'switchTeamSubTab'],
    ['special', 'cup_1', 'special', 'specialTournamentDetailContainer', 'specialPlayerFilter', 'player', 'filterSpecialPlayer', 'switchSpecialSubTab'],
  ]) {
    const query = new URLSearchParams({view: 'playoff', [filter]: 'A & Б/#', match: 'game-1'});
    if (kind === 'season') query.set('league', 'Высшая');
    const f = pageFixture('#/' + kind + '/' + encodeURIComponent(id) + '?' + query);
    assert.deepEqual(f.active(), [tab]);
    assert(f.elements[output].htmlWrites > 0, kind + ': штатный рендер содержимого');
    assert.equal(vm.runInContext(stateField, f.context), 'A & Б/#');
    let params = new URLSearchParams(f.win.location.hash.split('?')[1]);
    assert.equal(params.get('match'), 'game-1');
    assert.equal(params.get('view'), 'playoff');
    const length = f.win.history.length;
    f.win[updateFilter]('Kunio');
    params = new URLSearchParams(f.win.location.hash.split('?')[1]);
    assert.equal(params.get(filter), 'Kunio');
    assert.equal(params.has('match'), false);
    assert.equal(vm.runInContext(stateField, f.context), 'Kunio');
    f.win[updateView]('about');
    params = new URLSearchParams(f.win.location.hash.split('?')[1]);
    assert.equal(params.get('view'), 'about');
    assert.equal(params.get(filter), 'Kunio');
    assert.equal(f.win.history.length, length, 'Фильтры заменяют текущий адрес');
    assert.deepEqual(f.errors, []);
  }
  for (const [tab, input, field, filterCallback] of [
    ['leaderboard', 'tableSearch', 'currentDivisionFilter', 'filterDivision'],
    ['players', 'cardsSearch', 'playerCardFilter', 'filterPlayerCards'],
  ]) {
    const f = pageFixture('#/' + tab + '?' + new URLSearchParams({q: 'A & Б/#', filter: 'all'}));
    assert.equal(f.elements[input].value, 'A & Б/#');
    assert.equal(vm.runInContext(field, f.context), 'all');
    f.elements[input].value = 'Kunio';
    f.win[filterCallback]('Высшая', f.filters[tab][2]);
    const params = new URLSearchParams(f.win.location.hash.split('?')[1]);
    assert.equal(params.get('q'), 'Kunio');
    assert.equal(params.get('filter'), 'Высшая');
    assert.equal(vm.runInContext(field, f.context), 'Высшая');
    assert.equal(f.win.history.length, 1);
    assert.deepEqual(f.errors, []);
  }
  for (const hash of ['#/bad', '#/season/404', '#/team/%', '#/special/404', '#/player/%']) {
    const f = pageFixture(hash);
    assert.deepEqual(f.active(), ['leaderboard']);
    assert.equal(f.win.location.hash, '#/leaderboard');
    assert(f.elements.routeNotice.textContent);
  }
}

const groups = {
  exports: exportsTest, routes: routesTest, addresses: addressesTest, history: historyTest,
  integration: integrationTest, page_history: pageHistoryTest, page_routes: pageRoutesTest,
};
const selected = process.argv[2];
assert(!selected || Object.hasOwn(groups, selected), 'Неизвестная группа проверок: ' + selected);
for (const [name, run] of Object.entries(groups)) {
  if (selected && selected !== name) continue;
  run();
  console.log('soccer-router / ' + name + ': OK');
}

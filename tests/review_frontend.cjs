// Независимые приёмочные пробы R4. Это DOM/Node, НЕ браузерный E2E.
// Запуск: node tests/review_frontend.cjs [каталог-среза] [--strict] [--task10]
// Без --strict обнаруженные пробелы выводятся как GAP, чтобы не подменять аудит CI.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const zlib = require('node:zlib');

const ROOT = path.resolve(__dirname, '..');
const task10 = process.argv.includes('--task10');
const target = process.argv.slice(2).find(value => !value.startsWith('--'));
const sourceRoot = target ? path.resolve(target) : ROOT;
const { JSDOM, VirtualConsole } = require(require.resolve('jsdom', {
  paths: [path.join(ROOT, 'wiki', 'admin')],
}));
const read = name => fs.readFileSync(path.join(sourceRoot, name), 'utf8');
const soccerSource = task10 ? '' : read('soccer.js');
const dataSource = read('site-data.js');
const soccerHtml = task10 ? '' : read('soccer.html');
const payload = task10 ? {} : JSON.parse(soccerHtml.match(/const DATA\s*=\s*(\{[\s\S]*?\});\s*<\/script>/)[1]);
const findings = [];
const turn = () => new Promise(resolve => setImmediate(resolve));

function traverse(window, direction) {
  return new Promise((resolve, reject) => {
    const deadline = setTimeout(() => reject(new Error('Не получен hashchange при обходе history')), 3000);
    window.addEventListener('hashchange', () => { clearTimeout(deadline); resolve(); }, { once: true });
    window.history[direction]();
  });
}

function chunk(url) {
  assert.match(url, /^site-data\/[a-f0-9]+\.json$/, 'Проба не обращается к внешним URL');
  return JSON.parse(read(url));
}

async function probe(name, action) {
  try {
    const evidence = await action();
    findings.push({ result: 'PASS', name, evidence });
  } catch (error) {
    findings.push({ result: 'GAP', name, evidence: error.message });
  }
}

function soccer(options = {}) {
  const data = structuredClone(payload);
  if (options.hydrate) {
    if (data.comparison?.lazy_url) data.comparison = chunk(data.comparison.lazy_url);
    for (const key of ['seasons', 'team_tournaments', 'special_tournaments', 'profiles']) {
      for (const item of data[key] || []) {
        if (!item.lazy_url) continue;
        Object.assign(item, chunk(item.lazy_url));
        delete item.lazy_url;
      }
    }
  }
  options.modify?.(data);
  const errors = [];
  const dom = new JSDOM(soccerHtml, {
    url: 'http://127.0.0.1/soccer.html' + (options.hash || '#/leaderboard'),
    runScripts: 'outside-only',
    virtualConsole: new VirtualConsole().on('jsdomError', error => errors.push(error.message)),
  });
  const window = dom.window;
  Object.defineProperty(window.document, 'readyState', { value: 'complete', configurable: true });
  window.HTMLElement.prototype.scrollIntoView = function () {};
  window.scrollTo = () => {};
  window.console.error = (...args) => errors.push(args.map(String).join(' '));
  window.NSTAvatar = { of: () => 'favicon.svg' };
  window.fetch = options.fetch || (async url => ({ ok: true, json: async () => chunk(url) }));
  const context = dom.getInternalVMContext();
  const evaluate = code => vm.runInContext(code, context);
  evaluate('const DATA = ' + JSON.stringify(data) + ';');
  evaluate(dataSource);
  evaluate(soccerSource);
  return {
    window, document: window.document, evaluate, errors,
    route(hash) { window.history.replaceState(null, '', hash); evaluate('handleRouting()'); },
    close() { dom.window.close(); },
  };
}

function loader(fetcher) {
  const dom = new JSDOM('<main><div id="host"></div></main>', {
    url: 'http://127.0.0.1/', runScripts: 'outside-only',
  });
  dom.window.fetch = fetcher;
  vm.runInContext(dataSource, dom.getInternalVMContext());
  return { dom, api: dom.window.NSTData, host: dom.window.document.getElementById('host') };
}

async function main() {
  console.log('R4: ' + sourceRoot + ' (только локальный DOM/Node; сеть/БД/сборка не используются)');

  await probe('Маршрут: повреждённый ник и неизвестный раздел дают рейтинг без исключения', () => {
    const app = soccer();
    try {
      for (const route of ['#/player/%', '#/no-such-page', '#/season/999']) {
        app.route(route);
        assert.equal(app.window.location.hash, '#/leaderboard');
        assert.ok(app.document.getElementById('tab-leaderboard').classList.contains('active'));
      }
      assert.deepEqual(app.errors, []);
    } finally { app.close(); }
  });

  await probe('Query-ссылки: &, +, ?, #, %, кавычки и разметка проходят URLSearchParams без DOM-инъекции', () => {
    const value = `Кунио & + ? # % ' " <img data-r4-injected src=x>\u2028`;
    const app = soccer();
    try {
      app.route('#/leaderboard?' + new URLSearchParams({ q: value, filter: 'all' }));
      assert.equal(app.document.getElementById('tableSearch').value, value);
      assert.equal(new URLSearchParams(app.window.location.hash.split('?')[1]).get('q'), value);
      assert.equal(app.document.querySelector('[data-r4-injected]'), null);
      assert.deepEqual(app.errors, []);
    } finally { app.close(); }
  });

  await probe('Профиль: закрытие возвращает исходный сезон, view и фильтр', () => {
    const initial = '#/season/9?view=matches&player=Kunio';
    const app = soccer({ hydrate: true, hash: initial });
    try {
      app.evaluate('openPlayerModal("Kunio")');
      assert.equal(app.window.location.hash, '#/player/Kunio');
      app.evaluate('closePlayerModal()');
      assert.equal(app.window.location.hash, initial);
      assert.equal(app.evaluate('seasonPlayerFilter'), 'Kunio');
      assert.deepEqual(app.errors, []);
    } finally { app.close(); }
  });

  await probe('History: Back/Forward между разными hash восстанавливает экран', async () => {
    const app = soccer({ hydrate: true });
    try {
      app.evaluate('switchTab("seasons")');
      await traverse(app.window, 'back');
      assert.ok(app.document.getElementById('tab-leaderboard').classList.contains('active'));
      await traverse(app.window, 'forward');
      assert.ok(app.document.getElementById('tab-seasons').classList.contains('active'));
      assert.deepEqual(app.errors, []);
    } finally { app.close(); }
  });

  await probe('History: закрытие профиля после Back/Forward сохраняет исходный сезон', async () => {
    const initial = '#/season/9?view=matches&player=Kunio';
    const app = soccer({ hydrate: true, hash: initial });
    try {
      app.evaluate('openPlayerModal("Kunio")');
      await traverse(app.window, 'back');
      assert.equal(app.window.location.hash, initial);
      assert.equal(app.document.getElementById('playerModal').classList.contains('active'), false);
      await traverse(app.window, 'forward');
      assert.equal(app.window.location.hash, '#/player/Kunio');
      app.evaluate('closePlayerModal()');
      assert.equal(app.window.location.hash, initial);
    } finally { app.close(); }
  });

  await probe('H2H: выбранная пара сохраняется после просмотра профиля', () => {
    const app = soccer({ hydrate: true, hash: '#/h2h' });
    try {
      app.evaluate('selectH2HPair("ectoPower", "PacnyTHuK")');
      app.evaluate('openPlayerModal("ectoPower"); closePlayerModal()');
      const actual = ['h2hSelectP1', 'h2hSelectP2'].map(id => app.document.getElementById(id).value);
      assert.deepEqual(actual, ['ectoPower', 'PacnyTHuK']);
    } finally { app.close(); }
  });

  await probe('Глубокая ссылка: about спецтурнира рендерится без ReferenceError', () => {
    const app = soccer({ hydrate: true });
    try {
      app.route('#/special/youth_championship_2?view=about');
      assert.deepEqual(app.errors, []);
      assert.match(app.document.getElementById('specialTournamentDetailContainer').textContent, /ХРОНИКА/);
    } finally { app.close(); }
  });

  await probe('H2H: имя из данных не превращается в HTML', () => {
    const app = soccer({ hydrate: true });
    try {
      app.evaluate('DATA.rivalries[0].p1 = "<img data-r4-injected src=x>"; renderH2H()');
      assert.equal(app.document.querySelector('[data-r4-injected]'), null);
    } finally { app.close(); }
  });

  await probe('Чанк: HTTP-ошибка допускает повторную загрузку и показывает role=status', async () => {
    let requests = 0;
    const app = loader(async () => ++requests === 1
      ? { ok: false, status: 503 }
      : { ok: true, json: async () => ({ matches: [1] }) });
    const item = { lazy_url: 'site-data/retry.json' };
    let renders = 0;
    const render = () => { if (app.api.ready(item, app.host, render)) renders++; };
    try {
      render();
      await turn();
      assert.equal(app.host.querySelector('[role="status"]').textContent.includes('не загрузились'), true);
      assert.equal(requests, 1);
      app.host.querySelector('button').click();
      await turn();
      assert.equal(requests, 2);
      assert.equal(renders, 1);
      assert.equal(item.lazy_url, undefined);
    } finally { app.dom.window.close(); }
  });

  await probe('Чанк: параллельные подписчики используют один fetch', async () => {
    let requests = 0;
    let finish;
    const app = loader(() => { requests++; return new Promise(resolve => { finish = resolve; }); });
    try {
      const first = { lazy_url: 'site-data/shared.json' }, second = { lazy_url: first.lazy_url };
      const pending = [app.api.load(first), app.api.load(second)];
      assert.equal(requests, 1);
      finish({ ok: true, json: async () => ({ matches: [1, 2] }) });
      await Promise.all(pending);
      assert.equal(first.matches.length, 2);
      assert.equal(second.matches.length, 2);
    } finally { app.dom.window.close(); }
  });

  await probe('Чанк: поздний ответ не перерисовывает новый экран того же host', async () => {
    let finish;
    const app = loader(() => new Promise(resolve => { finish = resolve; }));
    let staleRenders = 0;
    try {
      app.api.ready({ lazy_url: 'site-data/stale.json' }, app.host, () => staleRenders++);
      assert.equal(app.api.ready({ matches: [] }, app.host, () => {}), true);
      finish({ ok: true, json: async () => ({ matches: [1] }) });
      await turn();
      assert.equal(staleRenders, 0);
    } finally { app.dom.window.close(); }
  });

  await probe('Чанк: неверный тип успешного JSON не маскируется под загруженный объект', async () => {
    const app = loader(async () => ({ ok: true, json: async () => null }));
    const item = { lazy_url: 'site-data/invalid.json' };
    try {
      await assert.rejects(() => app.api.load(item));
      assert.equal(item.lazy_url, 'site-data/invalid.json');
    } finally { app.dom.window.close(); }
  });

  await probe('Вики: первоначальное открытие без q не запрашивает полнотекстовый индекс', async () => {
    const dom = new JSDOM(read('wiki/index.html'), {
      url: 'http://127.0.0.1/wiki/index.html', runScripts: 'outside-only',
    });
    try {
      let fulltextRequests = 0;
      vm.runInContext(read('wiki/assets/wiki.js').replace(/^export /gm, ''), dom.getInternalVMContext());
      await dom.window.mountWikiSearch({
        root: dom.window.document.getElementById('wiki-search'),
        fetch: async url => {
          if (String(url).includes('search-index')) fulltextRequests++;
          return { ok: true, json: async () => [] };
        },
      });
      assert.equal(fulltextRequests, 0, 'Полнотекстовый индекс загружается при пустом запросе');
    } finally { dom.window.close(); }
  });

  await probe('Вики: после HTTP-ошибки можно повторить загрузку без перезагрузки страницы', async () => {
    const dom = new JSDOM(read('wiki/index.html'), {
      url: 'http://127.0.0.1/wiki/index.html', runScripts: 'outside-only',
    });
    try {
      vm.runInContext(read('wiki/assets/wiki.js').replace(/^export /gm, ''), dom.getInternalVMContext());
      await dom.window.mountWikiSearch({
        root: dom.window.document.getElementById('wiki-search'),
        fetch: async () => ({ ok: false, status: 503 }),
      });
      const retry = [...dom.window.document.querySelectorAll('button')]
        .find(node => /повторить|загрузить снова/i.test(node.textContent));
      assert.ok(retry && !retry.disabled,
        'Кнопка повторной загрузки отсутствует; поиск disabled=' + dom.window.document.getElementById('wiki-query').disabled);
    } finally { dom.window.close(); }
  });

  await probe('ACME: ссылки допускают только http(s), а строки источника остаются текстом', () => {
    const html = read('acme-basketball.html');
    const data = JSON.parse(html.match(/const ACME\s*=\s*(\{[\s\S]*?\});\s*<\/script>/)[1]);
    const injected = '<img data-r4-injected src=x>';
    const game = { ...data.matches[0], source_text: injected,
      links: [['bad', 'javascript:alert(1)'], ['data', 'data:text/html,x'], ['file', 'file:///C:/x']] };
    data.matches = [game];
    data.featured = game;
    const dom = new JSDOM(html, {
      url: 'http://127.0.0.1/acme-basketball.html#/tournaments', runScripts: 'outside-only',
    });
    try {
      dom.window.HTMLElement.prototype.scrollIntoView = function () {};
      dom.window.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
      const context = dom.getInternalVMContext();
      vm.runInContext('const ACME = ' + JSON.stringify(data) + ';', context);
      vm.runInContext(read('acme-compact.js'), context);
      dom.window.document.querySelector('#matchFeed .protocol-button').click();
      assert.equal(dom.window.document.querySelector('[data-r4-injected]'), null);
      assert.equal(dom.window.document.querySelector('#protocolBody pre').textContent, injected);
      const unsafe = [...dom.window.document.querySelectorAll('a[href]')]
        .filter(node => /^(javascript|data|file):/i.test(node.getAttribute('href')));
      assert.equal(unsafe.length, 0);
    } finally { dom.window.close(); }
  });

  await probe('ACME: уникальные id сохраняют связи aria-controls и panel/container', () => {
    const dom = new JSDOM(read('acme-basketball.html'));
    try {
      const counts = new Map();
      for (const node of dom.window.document.querySelectorAll('[id]')) counts.set(node.id, (counts.get(node.id) || 0) + 1);
      const duplicates = [...counts].filter(([, count]) => count > 1).map(([id]) => id);
      assert.deepEqual(duplicates, []);
    } finally { dom.window.close(); }
  });

  for (const finding of findings) console.log(JSON.stringify(finding));
  const sizes = {};
  for (const name of ['soccer.html', 'soccer.js', 'acme-basketball.html', 'acme-compact.js', 'wiki/index.html', 'wiki/search-index.json']) {
    const bytes = fs.readFileSync(path.join(sourceRoot, name));
    sizes[name] = { bytes: bytes.length, gzip9: zlib.gzipSync(bytes, { level: 9 }).length };
  }
  console.log(JSON.stringify({ sizes, compression: 'Node zlib gzip level=9; не измерение HTTP-передачи',
    passed: findings.filter(row => row.result === 'PASS').length,
    gaps: findings.filter(row => row.result === 'GAP').length }));
  if (process.argv.includes('--strict') && findings.some(row => row.result === 'GAP')) process.exitCode = 1;
}

// Финальный task10 проверяется на отдельно сгенерированном sandbox, не ROOT/deploy.
function deferred() {
  let resolve;
  const promise = new Promise(done => { resolve = done; });
  return { promise, resolve };
}

const jsonResponse = value => ({ ok: true, json: async () => structuredClone(value) });
const drain = async () => { await turn(); await turn(); };

function acmeApp(options = {}) {
  const html = read('acme-basketball.html');
  const data = JSON.parse(html.match(/const ACME\s*=\s*(\{[\s\S]*?\});\s*<\/script>/)[1]);
  options.modify?.(data);
  const errors = [], requests = [], timers = [], observers = [];
  const dom = new JSDOM(html, {
    url: 'http://127.0.0.1/acme-basketball.html' + (options.hash || ''),
    runScripts: 'outside-only',
    virtualConsole: new VirtualConsole().on('jsdomError', error => errors.push(error.message)),
  });
  const window = dom.window, document = window.document;
  window.HTMLElement.prototype.scrollIntoView = function () {};
  window.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  window.HTMLDialogElement.prototype.close = function () { this.open = false; };
  window.setTimeout = callback => { timers.push(callback); return timers.length; };
  window.clearTimeout = id => { timers[id - 1] = null; };
  window.IntersectionObserver = class {
    constructor(callback) { this.callback = callback; observers.push(this); }
    observe(node) { this.node = node; }
    disconnect() { this.disconnected = true; }
  };
  window.fetch = async url => {
    assert.match(String(url), /^site-data\/[0-9a-f]{20}\.json$/);
    requests.push(String(url));
    return options.fetch ? options.fetch(String(url), requests.length) : jsonResponse(chunk(String(url)));
  };
  const context = dom.getInternalVMContext();
  vm.runInContext('const ACME = ' + JSON.stringify(data) + ';', context);
  vm.runInContext(dataSource, context);
  vm.runInContext(read('acme-compact.js'), context);
  return {
    data, window, document, requests, errors,
    route(hash) {
      window.history.replaceState(null, '', hash);
      window.dispatchEvent(new window.HashChangeEvent('hashchange'));
    },
    input(id, value) {
      const node = document.getElementById(id); node.value = value;
      node.dispatchEvent(new window.Event(node.tagName === 'SELECT' ? 'change' : 'input'));
      while (timers.length) timers.shift()?.();
    },
    intersect() { observers.forEach(observer => { if (!observer.disconnected) observer.callback([{ isIntersecting: true }]); }); },
    close() { window.close(); },
  };
}

async function wikiApp(options = {}) {
  const requests = [], errors = [];
  const dom = new JSDOM(read('wiki/index.html'), {
    url: 'http://127.0.0.1/wiki/index.html' + (options.query || ''), runScripts: 'outside-only',
    virtualConsole: new VirtualConsole().on('jsdomError', error => errors.push(error.message)),
  });
  const window = dom.window, document = window.document;
  vm.runInContext(read('wiki/assets/wiki.js').replace(/^export /gm, ''), dom.getInternalVMContext());
  const root = document.getElementById('wiki-search');
  const mounted = window.mountWikiSearch({ root, fetch: async url => {
    assert.ok(['catalog-index.json', 'search-index.json'].includes(url));
    requests.push(url);
    return options.fetch ? options.fetch(url, requests.length)
      : jsonResponse(JSON.parse(read('wiki/' + url)));
  } });
  const app = {
    window, document, root, requests, errors, mounted,
    input(value) { const input = document.getElementById('wiki-query'); input.value = value; input.dispatchEvent(new window.Event('input')); },
    close() { mounted.then(instance => instance.destroy()); window.close(); },
  };
  if (!options.pending) await mounted;
  return app;
}

function retryButton(host) {
  return [...host.querySelectorAll('button')].find(node => /Повторить загрузку/.test(node.textContent));
}

async function task10Main() {
  console.log('R4 task10: DOM/Node, только sandbox; fetch полностью подменён локальными JSON');
  const full = JSON.parse(read('acme-full.json'));
  const tournaments = full.archive.tournaments;
  const people = full.archive.players;

  await probe('ACME старт: 0 fetch, 14 турниров и первые 12 игроков без протоколов', async () => {
    const app = acmeApp();
    try {
      await drain();
      assert.equal(app.requests.length, 0);
      assert.equal(app.document.querySelectorAll('#tournamentGrid .tournament-card').length, tournaments.length);
      assert.equal(app.document.querySelectorAll('#playersGrid .player-card').length, Math.min(12, people.length));
      assert.match(app.document.getElementById('playerCount').textContent, new RegExp('всего ников: '+people.length+'$'));
      assert.equal(app.document.querySelectorAll('#matchFeed .match-card').length, 0);
      assert.deepEqual(app.errors, []);
      return { tournaments: tournaments.length, players: people.length, requests: 0 };
    } finally { app.close(); }
  });

  await probe('ACME каталоги: поиск/фильтры не загружают подробности', async () => {
    const app = acmeApp();
    try {
      app.input('hubSearch', tournaments[0].name);
      assert.ok(app.document.querySelectorAll('#tournamentGrid .tournament-card').length > 0);
      app.input('playerSearch', people[0].player);
      assert.ok(app.document.querySelectorAll('#playersGrid .player-card').length > 0);
      app.input('playerIdentity', 'unknown');
      await drain();
      assert.equal(app.requests.length, 0);
    } finally { app.close(); }
  });

  for (const hash of ['#archive', '#/archive']) {
    await probe('ACME глубокая ссылка ' + hash + ': только индекс, все 742 результата', async () => {
      const app = acmeApp({ hash });
      try {
        await drain();
        assert.deepEqual(app.requests, [app.data.match_index.lazy_url]);
        assert.equal(app.document.querySelectorAll('#matchFeed .match-card').length, 24);
        app.document.getElementById('loadMore').click();
        assert.equal(app.document.querySelectorAll('#matchFeed .match-card').length, 48);
        app.document.getElementById('showFullFeed').click();
        assert.equal(app.document.querySelectorAll('#matchFeed .match-card').length, full.matches.length);
        assert.deepEqual(app.errors, []);
      } finally { app.close(); }
    });
  }

  await probe('ACME IntersectionObserver: один индекс без единичных протоколов', async () => {
    const app = acmeApp();
    try {
      app.intersect(); app.intersect(); await drain();
      assert.equal(app.requests.length, 1);
      assert.equal(app.document.querySelectorAll('#matchFeed .match-card').length,24);
      app.document.getElementById("showFullFeed").click();
      assert.equal(app.document.querySelectorAll('#matchFeed .match-card').length, full.matches.length);
    } finally { app.close(); }
  });

  await probe('ACME все 14 глубоких ссылок турниров, вкладки и keyboard tablist', async () => {
    const app = acmeApp();
    try {
      for (const tournament of tournaments) {
        app.route('#/tournament/' + encodeURIComponent(tournament.id)); await drain();
        assert.equal(app.document.getElementById('tournamentTitle').textContent, tournament.name);
        assert.equal(app.document.querySelectorAll('#tournamentStageGroups .match-card').length, tournament.match_refs.length);
      }
      const first = app.document.getElementById('tab-overview'); first.focus();
      first.dispatchEvent(new app.window.KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
      assert.equal(app.document.getElementById('tab-matches').getAttribute('aria-selected'), 'true');
      assert.equal(app.document.activeElement.id, 'tab-matches');
      assert.equal(app.requests.length, tournaments.length);
      assert.deepEqual(app.errors, []);
      return { tournaments: tournaments.length, requests: app.requests.length };
    } finally { app.close(); }
  });

  await probe('ACME все 108 глубоких досье: история, алиасы, ссылки на турниры', async () => {
    const app = acmeApp();
    try {
      for (const person of people) {
        app.route('#/player/' + encodeURIComponent(person.player)); await drain();
        assert.equal(app.document.getElementById('playerTitle').textContent, person.player);
        assert.equal(app.document.querySelectorAll('#playerDossier .match-card').length, person.match_refs.length);
        assert.equal(app.document.querySelectorAll('#playerDossier .dossier-chip').length, person.tournament_ids.length);
      }
      assert.equal(app.requests.length, people.length);
      assert.deepEqual(app.errors, []);
      return { dossiers: people.length, requests: app.requests.length };
    } finally { app.close(); }
  });

  await probe('ACME поиск по note/составу и фильтр турнира: без протоколов', async () => {
    const app = acmeApp({ hash: '#archive' });
    try {
      await drain();
      const index = chunk(app.data.match_index.lazy_url).matches;
      const needle = index.find(row => row.search_note)?.search_note;
      assert.ok(needle);
      app.input('acmeSearch', needle); await drain();
      app.document.getElementById('showFullFeed').click();
      assert.equal(app.document.querySelectorAll('#matchFeed .match-card').length,
        index.filter(game => [game.tournament, game.season, game.stage, game.league,
          game.search_note, ...(game.sides || []).flat()].join(' ').toLocaleLowerCase('ru').includes(needle.toLocaleLowerCase('ru'))).length);
      app.input('acmeSearch', ''); app.input('tournamentFilter', tournaments[0].name); await drain();
      app.document.getElementById("showFullFeed").click();
      assert.equal(app.document.querySelectorAll('#matchFeed .match-card').length, tournaments[0].match_refs.length);
      assert.equal(app.requests.length, 1);
    } finally { app.close(); }
  });

  for (const kind of ['index', 'tournament', 'dossier', 'protocol']) {
    await probe('ACME HTTP503 + retry: ' + kind, async () => {
      let failed = false;
      const app = acmeApp({ fetch: url => {
        if (!failed) { failed = true; return { ok: false, status: 503 }; }
        return jsonResponse(chunk(url));
      } });
      try {
        let host;
        if (kind === 'index') { app.route('#archive'); host = app.document.getElementById('matchFeed'); }
        if (kind === 'tournament') { app.route('#/tournament/' + encodeURIComponent(tournaments[0].id)); host = app.document.getElementById('tournamentLoad'); }
        if (kind === 'dossier') { app.route('#/player/' + encodeURIComponent(people[0].player)); host = app.document.getElementById('playerDossier'); }
        if (kind === 'protocol') {
          // Сначала успешный индекс, затем ошибка одного протокола.
          failed = true; app.route('#archive'); await drain(); failed = false;
          app.document.querySelector('#matchFeed .protocol-button').click(); host = app.document.getElementById('protocolBody');
        }
        await drain();
        const retry = retryButton(host); assert.ok(retry);
        const before = app.requests.length; retry.click(); await drain();
        assert.equal(app.requests.length, before + 1);
        assert.equal(retryButton(host), undefined);
        assert.deepEqual(app.errors, []);
      } finally { app.close(); }
    });
  }

  await probe('ACME malformed {} index: ошибка с повторным fetch, не пустой архив', async () => {
    let malformed = true;
    const app = acmeApp({ fetch: url => malformed ? jsonResponse({}) : jsonResponse(chunk(url)) });
    try {
      app.route('#archive'); await drain();
      const host = app.document.getElementById('matchFeed');
      assert.ok(retryButton(host), 'HTTP200 {} принят как пустой архив; кнопки retry нет');
      malformed = false; retryButton(host).click(); await drain();
      assert.equal(app.requests.length, 2);
      assert.equal(host.querySelectorAll('.match-card').length,24);
      app.document.getElementById('showFullFeed').click();
      assert.equal(host.querySelectorAll('.match-card').length, full.matches.length);
    } finally { app.close(); }
  });

  await probe('ACME malformed {} tournament: retry действительно повторяет fetch', async () => {
    let malformed = true;
    const app = acmeApp({ fetch: url => malformed ? jsonResponse({}) : jsonResponse(chunk(url)) });
    try {
      app.route('#/tournament/' + encodeURIComponent(tournaments[0].id)); await drain();
      const host = app.document.getElementById('tournamentLoad');
      assert.ok(retryButton(host), 'Повреждённый турнир не предлагает retry');
      malformed = false; const before = app.requests.length;
      retryButton(host).click(); await drain();
      assert.equal(app.requests.length, before + 1, 'lazy_url удалён раньше проверки схемы; повтор не делает fetch');
      assert.equal(app.document.getElementById('tournamentContent').hidden, false);
      assert.deepEqual(app.errors, []);
    } finally { app.close(); }
  });

  await probe('ACME malformed {} dossier: ошибка не лишает досье рабочего retry', async () => {
    let malformed = true;
    const app = acmeApp({ fetch: url => malformed ? jsonResponse({}) : jsonResponse(chunk(url)) });
    try {
      app.route('#/player/' + encodeURIComponent(people[0].player)); await drain();
      const host = app.document.getElementById('playerDossier');
      assert.ok(retryButton(host), 'Неполный объект принят; досье осталось без retry');
      malformed = false; const before = app.requests.length;
      retryButton(host).click(); await drain();
      assert.equal(app.requests.length, before + 1);
      assert.equal(host.querySelectorAll('.match-card').length, people[0].match_refs.length);
    } finally { app.close(); }
  });

  await probe('ACME malformed {} protocol: не выдаётся за отсутствующий исходник', async () => {
    let malformed = true;
    const app = acmeApp({ hash: '#archive', fetch: url => {
      const value = chunk(url);
      return jsonResponse(value.matches || !malformed ? value : {});
    } });
    try {
      await drain(); app.document.querySelector('#matchFeed .protocol-button').click(); await drain();
      const host = app.document.getElementById('protocolBody');
      assert.ok(retryButton(host), 'HTTP200 {} замаскирован как «Исходный текст ... не сохранён»');
      malformed = false; const before = app.requests.length;
      retryButton(host).click(); await drain();
      assert.equal(app.requests.length, before + 1);
      assert.ok(host.querySelector('pre').textContent.length);
    } finally { app.close(); }
  });

  await probe('ACME stale tournament A→B и dossier A→B: поздний ответ не меняет текущий экран', async () => {
    const waiting = new Map();
    const app = acmeApp({ fetch: url => { const pending = deferred(); waiting.set(url, pending); return pending.promise; } });
    try {
      const a = app.data.archive.tournaments[0], b = app.data.archive.tournaments[1];
      app.route('#/tournament/' + encodeURIComponent(a.id));
      app.route('#/tournament/' + encodeURIComponent(b.id));
      waiting.get(b.lazy_url).resolve(jsonResponse(chunk(b.lazy_url))); await drain();
      waiting.get(a.lazy_url).resolve(jsonResponse(chunk(a.lazy_url))); await drain();
      assert.equal(app.document.getElementById('tournamentTitle').textContent, b.name);
      const x = app.data.archive.players[0], y = app.data.archive.players[1];
      app.route('#/player/' + encodeURIComponent(x.player));
      app.route('#/player/' + encodeURIComponent(y.player));
      waiting.get(y.lazy_url).resolve(jsonResponse(chunk(y.lazy_url))); await drain();
      waiting.get(x.lazy_url).resolve(jsonResponse(chunk(x.lazy_url))); await drain();
      assert.equal(app.document.getElementById('playerTitle').textContent, y.player);
      assert.deepEqual(app.errors, []);
    } finally { app.close(); }
  });

  await probe('ACME stale protocol после закрытия/открытия другого: текст не подменяется', async () => {
    const pending = new Map();
    const app = acmeApp({ hash: '#archive', fetch: url => {
      const value = chunk(url);
      if (value.matches) return jsonResponse(value);
      const wait = deferred(); pending.set(url, wait); return wait.promise;
    } });
    try {
      await drain(); const buttons = app.document.querySelectorAll('#matchFeed .protocol-button');
      buttons[0].click(); app.document.getElementById('protocolModal').close(); buttons[1].click();
      const entries = [...pending.entries()]; assert.equal(entries.length, 2);
      entries[1][1].resolve(jsonResponse(chunk(entries[1][0]))); await drain();
      const expected = app.document.getElementById('protocolBody').textContent;
      entries[0][1].resolve(jsonResponse(chunk(entries[0][0]))); await drain();
      assert.equal(app.document.getElementById('protocolBody').textContent, expected);
    } finally { app.close(); }
  });

  await probe('ACME canonical 78:78 в поиске, досье и протоколе без повторного ОТ', async () => {
    const game = full.matches.find(row => row.scores_final && row.scores[0] === 78 && row.scores[1] === 78 && row.phase === 'overtime');
    assert.ok(game, 'В readonly baseline есть canonical 78:78');
    const app = acmeApp({ hash: '#archive' });
    try {
      await drain(); app.input('acmeSearch', game.sides[0][0]); await drain();
      app.document.getElementById("showFullFeed").click();
      const card = [...app.document.querySelectorAll('#matchFeed .match-card')]
        .find(row => row.textContent.includes(game.sides[1][0]) && row.querySelector('.match-stage b').textContent === '78:78');
      assert.ok(card); card.querySelector('.protocol-button').click(); await drain();
      assert.equal(app.document.querySelector('#protocolBody .protocol-score').textContent, '78:78');
      app.route('#/player/' + encodeURIComponent(game.sides[0][0])); await drain();
      assert.ok([...app.document.querySelectorAll('#playerDossier .match-stage b')].some(node => node.textContent === '78:78'));
    } finally { app.close(); }
  });

  await probe('ACME text/source URLs безопасны даже из ленивого протокола', async () => {
    const app = acmeApp({ hash: '#archive', fetch: url => {
      const value = chunk(url);
      if (!value.matches) { value.source_text = '<img data-r4-injected src=x onerror="alert(1)">'; value.links = [['x', 'javascript:alert(1)'], ['x', 'data:text/html,x']]; }
      return jsonResponse(value);
    } });
    try {
      await drain(); app.document.querySelector('#matchFeed .protocol-button').click(); await drain();
      assert.equal(app.document.querySelector('[data-r4-injected]'), null);
      assert.match(app.document.querySelector('#protocolBody pre').textContent, /<img/);
      assert.equal(app.document.querySelectorAll('#protocolBody a').length, 0);
    } finally { app.close(); }
  });

  await probe('ACME уникальные ID и корректные aria-controls', () => {
    const app = acmeApp();
    try {
      const ids = [...app.document.querySelectorAll('[id]')].map(node => node.id);
      assert.equal(new Set(ids).size, ids.length);
      for (const tab of app.document.querySelectorAll('[role="tab"]')) assert.equal(app.document.querySelectorAll('#' + tab.getAttribute('aria-controls')).length, 1);
    } finally { app.close(); }
  });

  for (const [label, value] of [['null', null], ['array', []], ['string', 'x'], ['number', 7], ['constructor', { constructor: {} }], ['proto', JSON.parse('{"__proto__":{"polluted":true}}')]]) {
    await probe('NSTData malformed ' + label + ': lazy_url и retry сохранены', async () => {
      let count = 0;
      const app = loader(async () => ++count === 1 ? jsonResponse(value) : jsonResponse({ matches: [1] }));
      const item = { lazy_url: 'site-data/a.json' };
      try {
        await assert.rejects(() => app.api.load(item));
        assert.equal(item.lazy_url, 'site-data/a.json');
        await app.api.load(item); assert.equal(count, 2); assert.equal(item.matches[0], 1);
        assert.equal({}.polluted, undefined);
      } finally { app.dom.window.close(); }
    });
  }

  await probe('NSTData dedup и stale ответа на повторно использованный host', async () => {
    const wait = deferred(); let count = 0, renders = 0;
    const app = loader(() => { count++; return wait.promise; });
    const one = { lazy_url: 'site-data/a.json' }, two = { lazy_url: 'site-data/a.json' };
    try {
      app.api.ready(one, app.host, () => renders++);
      const request = app.api.load(two);
      app.api.ready({}, app.host, () => {});
      wait.resolve(jsonResponse({ matches: [] })); await request; await drain();
      assert.equal(count, 1); assert.equal(renders, 0);
    } finally { app.dom.window.close(); }
  });

  await probe('Вики blank/whitespace/sort/more: только каталог без fulltext', async () => {
    const app = await wikiApp();
    try {
      assert.deepEqual(app.requests, ['catalog-index.json']);
      assert.equal(app.document.querySelectorAll('#wiki-results a').length, 50);
      app.document.getElementById('wiki-more').click(); await drain();
      assert.equal(app.document.querySelectorAll('#wiki-results a').length, 100);
      app.input('  \n\t '); await drain();
      const sort = app.document.getElementById('wiki-sort'); sort.value = 'updated'; sort.dispatchEvent(new app.window.Event('change')); await drain();
      assert.deepEqual(app.requests, ['catalog-index.json']); assert.deepEqual(app.errors, []);
    } finally { app.close(); }
  });

  await probe('Вики deep body-only query/URL escaping/cache/reset/popstate', async () => {
    const articles = JSON.parse(read('wiki/search-index.json'));
    const article = articles.find(row => row.text.length > 1000);
    const word = article.text.slice(-140).trim();
    const app = await wikiApp({ query: '?' + new URLSearchParams({ q: word, keep: '1' }) + '#catalog-title' });
    try {
      assert.deepEqual(app.requests, ['search-index.json']);
      assert.ok([...app.document.querySelectorAll('#wiki-results a')].some(node => node.getAttribute('href') === article.url));
      const hostile = `& + ? # % ' " <img data-r4-injected src=x>`;
      app.input(hostile); await drain();
      assert.equal(new URL(app.window.location.href).searchParams.get('q'), hostile);
      assert.equal(app.document.querySelector('[data-r4-injected]'), null);
      app.document.getElementById('wiki-reset').click(); await drain();
      assert.deepEqual(app.requests, ['search-index.json', 'catalog-index.json']);
      assert.equal(new URL(app.window.location.href).searchParams.get('keep'), '1');
      assert.equal(app.window.location.hash, '#catalog-title');
      app.window.history.replaceState(null, '', '?' + new URLSearchParams({ q: word }));
      app.window.dispatchEvent(new app.window.PopStateEvent('popstate')); await drain();
      assert.equal(app.document.getElementById('wiki-query').value, word);
      assert.equal(app.requests.length, 2);
    } finally { app.close(); }
  });

  for (const kind of ['catalog-index.json', 'search-index.json']) {
    for (const bad of ['503', 'null', 'object', 'json-error']) {
      await probe('Вики malformed/ошибка ' + kind + ' ' + bad + ': retry восстанавливает поиск', async () => {
        let failed = false;
        const app = await wikiApp({ query: kind.startsWith('search') ? '?q=%D1%82%D0%B5%D0%BA%D1%81%D1%82' : '', fetch: url => {
          if (url === kind && !failed) {
            failed = true;
            if (bad === '503') return { ok: false, status: 503 };
            if (bad === 'json-error') return { ok: true, json: async () => { throw new SyntaxError('broken'); } };
            return jsonResponse(bad === 'null' ? null : {});
          }
          return jsonResponse(JSON.parse(read('wiki/' + url)));
        } });
        try {
          assert.equal(app.document.getElementById('wiki-retry').hidden, false);
          assert.equal(app.document.getElementById('wiki-query').disabled, false);
          app.document.getElementById('wiki-retry').click(); await drain();
          assert.deepEqual(app.requests, [kind, kind]);
          assert.equal(app.document.getElementById('wiki-retry').hidden, true);
          assert.equal(app.root.getAttribute('aria-busy'), 'false');
          assert.deepEqual(app.errors, []);
        } finally { app.close(); }
      });
    }
  }

  await probe('Вики stale fulltext success/failure после reset не заменяет каталог', async () => {
    for (const failure of [false, true]) {
      const wait = deferred();
      const app = await wikiApp({ fetch: url => url.startsWith('search') ? wait.promise
        : jsonResponse(JSON.parse(read('wiki/' + url))) });
      try {
        app.input('text'); app.document.getElementById('wiki-reset').click(); await drain();
        const previous = app.document.getElementById('wiki-results').innerHTML;
        wait.resolve(failure ? { ok: false, status: 503 } : jsonResponse(JSON.parse(read('wiki/search-index.json')))); await drain();
        assert.equal(app.document.getElementById('wiki-results').innerHTML, previous);
        assert.equal(app.document.getElementById('wiki-retry').hidden, true);
        assert.equal(app.root.getAttribute('aria-busy'), 'false');
      } finally { app.close(); }
    }
  });

  await probe('Вики unsafe links/HTML и пагинация с невалидными элементами', async () => {
    const safe = JSON.parse(read('wiki/catalog-index.json')).slice(0, 60);
    safe[0].title = '<img data-r4-injected src=x>';
    const app = await wikiApp({ fetch: () => jsonResponse([null, {}, { title: 'bad', url: 'javascript:alert(1)' }, { title: 'bad', url: '//evil.test/wiki/a.html' }, ...safe]) });
    try {
      assert.equal(app.document.querySelectorAll('#wiki-results a').length, 50);
      assert.equal(app.document.querySelector('[data-r4-injected]'), null);
      assert.match(app.document.getElementById('wiki-count').textContent, /60/);
      assert.ok([...app.document.querySelectorAll('#wiki-results a')].every(node => /^\/wiki\/[a-z0-9-]+\.html$/.test(node.getAttribute('href'))));
    } finally { app.close(); }
  });

  for (const finding of findings) console.log(JSON.stringify(finding));
  const summary = { passed: findings.filter(row => row.result === 'PASS').length,
    gaps: findings.filter(row => row.result === 'GAP').length, kind: 'independent task10 DOM/Node, not browser E2E' };
  console.log(JSON.stringify(summary));
  if (process.argv.includes('--strict') && summary.gaps) process.exitCode = 1;
}

(task10 ? task10Main() : main()).catch(error => { console.error(error); process.exitCode = 2; });

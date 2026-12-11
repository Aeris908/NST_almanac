// Настоящий каталог в DOM: dataset подтверждает страницы, старые hash-маршруты сохраняются.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const ROOT = path.resolve(__dirname, '..');
const {JSDOM} = require(require.resolve('jsdom', {paths: [path.join(ROOT, 'wiki', 'admin')]}));
const source = fs.readFileSync(path.join(ROOT, 'players.js'), 'utf8');
const payload = JSON.parse(fs.readFileSync(0, 'utf8'));
const group = process.argv[2];

function catalog(data) {
  const dom = new JSDOM(`<!doctype html><html><body>
    <main class="catalog-wrap"><div id="catalogStats"></div><div id="disciplineFilters"></div>
      <input id="playerSearch"><select id="playerSort"><option value="matches">Матчи</option></select>
      <button id="playerSearchReset">Сбросить</button><div id="catalogCount"></div><div id="playersGrid"></div>
    </main><div id="dossierScrim"><div id="dossierModal"></div></div>
  </body></html>`, {url: 'https://example.test/almanac/players.html', runScripts: 'outside-only'});
  const context = dom.getInternalVMContext();
  vm.runInContext('const PLAYERS = ' + JSON.stringify(data) + ';', context);
  vm.runInContext(source, context, {filename: 'players.js'});
  const document = dom.window.document;
  return {
    document,
    open(nick) {
      const card = Array.from(document.querySelectorAll('.pcard')).find(el => el.dataset.nick === nick);
      assert.ok(card, 'Карточка должна существовать: ' + nick);
      card.click();
      assert.ok(document.getElementById('dossierScrim').classList.contains('open'));
      return Array.from(document.querySelectorAll('.dossier-actions a'));
    },
    close() { dom.window.close(); },
  };
}

function permanent(links) {
  return links.filter(link => link.textContent.includes('Постоянная страница игрока'));
}

function player(fields = {}) {
  return {
    nick: 'Ник & "игрок" / #?', slug: 'safe', avatar: 'favicon.svg',
    career: {matches: 1, wins: 1, draws: 0, losses: 0, win_rate: 100, goals_for: 2,
      goals_against: 1, goal_diff: 1},
    disciplines: [
      {slug: 'soccer', name: 'Футбол', matches: 1, win_rate: 100},
      {slug: 'basketball', name: 'Баскетбол', matches: 1, win_rate: 100},
    ],
    ...fields,
  };
}

function onePlayer(card, action) {
  const app = catalog({players: [card], disciplines: [], stats: {}});
  try { action(app, app.open(card.nick)); } finally { app.close(); }
}

if (group === 'dataset') {
  const app = catalog(payload.data);
  try {
    for (const card of payload.data.players) {
      const links = permanent(app.open(card.nick));
      const expected = payload.expected[card.slug];
      assert.equal(links.length, expected ? 1 : 0, 'Доступность страницы: ' + card.slug);
      if (expected) {
        assert.equal(links[0].getAttribute('href'), expected);
        assert.equal(links[0].origin, 'https://example.test');
        assert.equal(links[0].pathname, '/almanac/' + expected);
      }
      app.document.getElementById('dossierClose').click();
    }
  } finally { app.close(); }
} else if (group === 'legacy') {
  for (const fields of [{}, {page_url: null}, {page_url: ''}, {page_url: 'player/confirmed.html', slug: 'другой'}]) {
    const card = player(fields);
    onePlayer(card, (_, links) => {
      const hrefs = links.map(link => link.getAttribute('href'));
      assert.ok(hrefs.includes('soccer.html#/player/' + encodeURIComponent(card.nick)));
      assert.ok(hrefs.includes('acme-basketball.html#/player/' + encodeURIComponent(card.nick)));
      assert.equal(permanent(links).length, fields.page_url ? 1 : 0);
      if (fields.page_url) assert.equal(permanent(links)[0].getAttribute('href'), fields.page_url);
    });
  }
} else if (group === 'untrusted') {
  for (const page_url of [
    42, {}, [], 'https://outside.test/player/a.html', '//outside.test/player/a.html',
    'javascript:alert(1)', 'data:text/html,x', '/player/a.html',
    'player/../../escape.html', 'player/%2e%2e/escape.html', 'player/..\\escape.html',
    'player/a.html?external=1', 'player/a.html#fragment',
  ]) {
    onePlayer(player({page_url}), (_, links) => {
      assert.equal(permanent(links).length, 0, 'Не принимаем адрес: ' + String(page_url));
      assert.equal(links.length, 2, 'Старые переходы остаются доступны');
    });
  }
  const page_url = 'player/a&b" data-injected="yes.html';
  onePlayer(player({page_url}), (app, links) => {
    const link = permanent(links)[0];
    assert.ok(link, 'Безопасный локальный адрес экранируется как один атрибут');
    assert.equal(link.getAttribute('href'), page_url);
    assert.equal(link.origin, 'https://example.test');
    assert.equal(app.document.querySelector('[data-injected]'), null);
    assert.deepEqual(link.getAttributeNames().sort(), ['class', 'href']);
  });
} else {
  throw new Error('Неизвестная группа: ' + group);
}
console.log('PASS player_profile_links: ' + group);

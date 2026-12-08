// Без сети, DOM-библиотек и настоящих токенов: проверяем исходный editor.js.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {test} = require('node:test');
const vm = require('node:vm');
const {editorEnabled, resolveEditorApi, editorRequest} = require('../editor.js');

const source = fs.readFileSync(path.join(__dirname, '..', 'editor.js'), 'utf8');
const PUBLIC = 'https://almanac.example.test';
const LOCAL = 'http://127.0.0.1:8000';
const TRUSTED = 'https://editor.example.test/nst';
const TOKEN = 'test-editor-token';
const denied = /Недоверенный адрес API редактора/;

function page(origin = PUBLIC, api) {
  const url = new URL(origin + '/archive/soccer.html?edit=1#/player/test');
  if (api !== undefined) url.searchParams.set('api', api);
  return url.href;
}

// Достаточно методов, которые использует сама панель; разметку и CSS не подменяем библиотекой.
function node(tagName) {
  const classes = new Set();
  const result = {
    tagName, children: [], attributes: {}, dataset: {}, hidden: false, className: '', textContent: '',
    classList: {
      add(value) { classes.add(value); },
      remove(value) { classes.delete(value); },
      contains(value) { return classes.has(value); },
      toggle(value, on) { on ? classes.add(value) : classes.delete(value); },
    },
    setAttribute(name, value) { this.attributes[name] = value; },
    appendChild(child) { this.children.push(child); return child; },
    append(...children) { this.children.push(...children); },
    addEventListener() {},
    getBoundingClientRect() { return {height: 80}; },
    querySelectorAll(selector) {
      const descendants = this.children.flatMap(child => [child, ...child.querySelectorAll('*')]);
      const matches = (child, part) => part === '*' || (part.startsWith('.')
        ? child.className.split(/\s+/).includes(part.slice(1)) : child.tagName === part);
      const [parent, child] = selector.split(' ');
      return child ? descendants.filter(item => matches(item, parent)).flatMap(item => item.querySelectorAll(child))
        : descendants.filter(item => matches(item, selector));
    },
    querySelector(selector) { return this.querySelectorAll(selector)[0] || null; },
  };
  Object.defineProperty(result, 'innerHTML', {
    set(value) { this.textContent = String(value).replace(/<[^>]*>/g, ''); this.children = []; },
  });
  return result;
}

function browser(pageHref, {meta = '', sessionToken = TOKEN, localToken = '', forbidStorage = false, redirect = false} = {}) {
  const body = node('body');
  const entry = node('a');
  const events = [];
  const requests = [];
  const location = new URL(pageHref);
  const metaNode = {content: meta};
  const sandbox = {
    URL, URLSearchParams, location,
    window: {addEventListener() {}},
    document: {
      body, documentElement: {style: {setProperty() {}}},
      getElementById: id => id === 'editorEntry' ? entry : null,
      querySelector(selector) {
        assert.equal(selector, 'meta[name="nst-editor-api"]');
        events.push('meta');
        return metaNode;
      },
      createElement: node,
      addEventListener() {},
    },
    Option: function (text, value) { return Object.assign(node('option'), {textContent: text, value}); },
    ResizeObserver: function () { this.observe = () => {}; },
    setInterval() { return 1; }, clearInterval() {},
    async fetch(url, options) {
      events.push('fetch');
      requests.push({url, options});
      if (redirect) {
        assert.equal(options.redirect, 'error');
        throw new TypeError('Перенаправление запрещено');
      }
      return {ok: true, status: 200, json: async () => ({
        ok: true, revision: 'test-revision', queue: 0, matches: 0, manual: 0, corrections_live: 0, requests: [],
      })};
    },
  };
  for (const [name, held] of [['sessionStorage', sessionToken], ['localStorage', localToken]]) {
    Object.defineProperty(sandbox, name, {get() {
      events.push(name);
      assert.equal(forbidStorage, false, 'Хранилище токена нельзя читать до проверки API');
      return {
        getItem(key) { assert.equal(key, 'nstEditorToken'); return held; },
        setItem(key) { assert.equal(key, 'nstEditorToken'); },
      };
    }});
  }
  vm.runInNewContext(source, sandbox, {filename: 'editor.js', timeout: 1000});
  return {body, entry, events, requests, location, metaNode};
}

const settle = () => new Promise(resolve => setImmediate(resolve));

test('Активация: только единственный edit=1', () => {
  for (const search of ['', '?edit', '?edit=', '?edit=0', '?edit=false', '?edit=true', '?edit=01', '?edit=+1',
    '?edit=1&edit=0', '?edit=0&edit=1', '?edit=1&edit=1', '?EDIT=1']) {
    assert.equal(editorEnabled(search), false, search);
  }
  for (const search of ['?edit=1', '?x=1&edit=1', '?edit=%31']) assert.equal(editorEnabled(search), true, search);
});

test('Адрес API: свой origin, VPS-meta и локальный сервер по умолчанию', () => {
  const cases = [
    [page(), '', PUBLIC],
    [page(), '.', PUBLIC],
    [page(), 'http://127.0.0.1:8090', PUBLIC],
    [page(), 'http://localhost:8090/', PUBLIC],
    [page('http://archive.example.test'), '', 'http://archive.example.test'],
    [page(LOCAL), '', 'http://127.0.0.1:8090'],
    [page('http://localhost:8000'), '', 'http://127.0.0.1:8090'],
    [page('http://[::1]:8000'), '', 'http://127.0.0.1:8090'],
    [page(LOCAL), '.', LOCAL],
    [page(PUBLIC, '.'), '', PUBLIC],
    [page(PUBLIC, '/'), '', PUBLIC],
    [page(PUBLIC, 'https://ALMANAC.example.test:443/'), '', PUBLIC],
    [page(LOCAL, 'http://localhost:8090/'), '', 'http://localhost:8090'],
    [page(LOCAL, 'http://[::1]:8090'), '', 'http://[::1]:8090'],
    [page(LOCAL, LOCAL), '', LOCAL],
  ];
  for (const [url, meta, expected] of cases) assert.equal(resolveEditorApi(url, meta), expected, url);
});

test('Адрес API: явная meta доверяет точному корню, сохраняя prefix path', () => {
  const cases = [
    [page(), '/nst/', PUBLIC + '/nst'],
    [page(), TRUSTED + '/', TRUSTED],
    [page(PUBLIC, TRUSTED + '/'), TRUSTED, TRUSTED],
    [page(PUBLIC, '/nst/'), '/nst', PUBLIC + '/nst'],
    [page(PUBLIC, PUBLIC), TRUSTED, PUBLIC],
    [page(LOCAL, 'http://localhost:8091/prefix'), 'http://localhost:8091/prefix/', 'http://localhost:8091/prefix'],
    [page(), 'https://editor.example.test/летопись', 'https://editor.example.test/%D0%BB%D0%B5%D1%82%D0%BE%D0%BF%D0%B8%D1%81%D1%8C'],
    [page(), 'https://service.example.test/proxy/127.0.0.1', 'https://service.example.test/proxy/127.0.0.1'],
  ];
  for (const [url, meta, expected] of cases) assert.equal(resolveEditorApi(url, meta), expected, meta);
});

const arbitraryApis = [
  'https://attacker.example.test',
  PUBLIC + '.attacker.example.test',
  PUBLIC + ':444',
  PUBLIC + '.',
  'http://almanac.example.test',
  'http://localhost.attacker.example.test:8090',
  'http://127.0.0.1.attacker.example.test:8090',
  'http://localhost:8091',
  'http://192.168.0.1:8090',
  'https://editor.example.test',
  PUBLIC + '/unconfigured-prefix',
];

test('Адрес API: query не расширяет доверие даже на локальной странице', () => {
  for (const origin of [PUBLIC, LOCAL]) {
    for (const api of arbitraryApis) assert.throws(() => resolveEditorApi(page(origin, api)), denied, api);
  }
});

const malformedApis = [
  '', '//attacker.example.test', '//almanac.example.test',
  'https:attacker.example.test', 'https:///almanac.example.test',
  'javascript:alert(1)', 'data:text/html,test', 'file:///editor', 'ftp://almanac.example.test',
  'blob:' + PUBLIC + '/test', 'about:blank', './prefix', 'prefix',
  'https://user@almanac.example.test', 'https://user:pass@almanac.example.test',
  'https://@almanac.example.test', 'https://almanac.example.test@attacker.example.test',
  'https://attacker.example.test@almanac.example.test',
  PUBLIC + '/?target=test', PUBLIC + '/?', PUBLIC + '/#fragment', PUBLIC + '/#',
  ' ' + PUBLIC, PUBLIC + '\n', PUBLIC + '\t', PUBLIC + '\\@attacker.example.test',
  '/prefix/../', '/prefix/%2e%2e', '/prefix/.', '/prefix/%2e',
  '/prefix//child', '/prefix/%2fchild', '/prefix/%5cchild', '/prefix/%252fchild',
  '/prefix/%00', '/prefix/%0a', '/prefix/%20', '/prefix/%zz',
  'https://almanac.example.test:bad', 'https://[::1',
];

test('Адрес API: userinfo, //, протоколы и неоднозначные пути отклоняются', () => {
  for (const api of malformedApis) {
    assert.throws(() => resolveEditorApi(page(PUBLIC, api)), denied, api);
    if (api) assert.throws(() => resolveEditorApi(page(), api), denied, 'meta: ' + api);
  }
});

test('Адрес API: доверенная meta не разрешает соседний, дочерний или обходной prefix', () => {
  for (const api of [
    TRUSTED + '-evil', TRUSTED + '/child', 'https://editor.example.test',
    TRUSTED + '/../elsewhere', TRUSTED + '/%2e%2e/elsewhere', TRUSTED + '/%252e%252e/elsewhere',
    'https://editor.example.test.evil/nst', 'https://editor.example.test:8443/nst',
  ]) assert.throws(() => resolveEditorApi(page(PUBLIC, api), TRUSTED), denied, api);
});

test('Адрес API: небезопасная meta и неподдерживаемая страница закрывают редактор', () => {
  for (const meta of ['http://editor.example.test/nst', 'http://localhost:8091', 'https://127.0.0.1:8090',
    'http://127.0.0.1:8090/prefix']) assert.throws(() => resolveEditorApi(page(), meta), denied, meta);
  assert.throws(() => resolveEditorApi('file:///soccer.html?edit=1'), denied);
  assert.throws(() => resolveEditorApi('https://user@almanac.example.test/soccer.html?edit=1'), denied);
});

test('Адрес API: публичная страница не выбирает loopback через query', () => {
  for (const api of ['http://127.0.0.1:8090', 'http://localhost:8090', 'http://[::1]:8090']) {
    assert.throws(() => resolveEditorApi(page(PUBLIC, api)), denied, api);
    assert.throws(() => resolveEditorApi(page(PUBLIC, api), api), denied, api);
  }
  const duplicated = new URL(page(PUBLIC, PUBLIC));
  duplicated.searchParams.append('api', 'https://attacker.example.test');
  assert.throws(() => resolveEditorApi(duplicated.href), denied);
});

test('Запросы: GET/POST сохраняют prefix, не используют токен в URL и запрещают redirect', () => {
  const base = resolveEditorApi(page(), TRUSTED + '/');
  const read = editorRequest(base, '/api/search?q=%2F%2Fevil&limit=30', TOKEN);
  assert.equal(read.url, TRUSTED + '/api/search?q=%2F%2Fevil&limit=30');
  assert.equal(read.options.method, 'GET');
  assert.equal(read.options.body, undefined);
  const body = {operation: 'set-score', args: {match_id: 1, s1: 2, s2: 0}, persist: false};
  const write = editorRequest(base, '/api/edit', TOKEN, body);
  assert.equal(write.url, TRUSTED + '/api/edit');
  assert.equal(write.options.method, 'POST');
  assert.deepEqual(JSON.parse(write.options.body), body);
  for (const request of [read, write]) {
    assert.equal(request.options.redirect, 'error');
    assert.equal(request.options.headers.Authorization, 'Bearer ' + TOKEN);
    assert.equal(request.options.headers['Content-Type'], 'application/json');
    assert.equal(request.url.includes(TOKEN), false);
  }
});

test('Запросы: путь ручки не заменяет origin и не выходит из prefix', () => {
  for (const route of ['https://attacker.example.test', '//attacker.example.test/api/state',
    '/api/../state', '/api/%2fstate', '/api/state/../../elsewhere', '/api/state#fragment',
    '/api/state\\test', '/api/state\n', '/api/state?q=bad value', '/other', 'api/state']) {
    assert.throws(() => editorRequest(TRUSTED, route, TOKEN), denied, route);
  }
});

test('Инициализация: edit=0 и неоднозначный edit не читают даже meta и хранилище', () => {
  for (const search of ['', '?edit=0', '?edit=false', '?edit', '?edit=1&edit=0', '?edit=1&edit=1']) {
    const result = browser(PUBLIC + '/soccer.html' + search + '#/player/test', {forbidStorage: true});
    assert.equal(result.requests.length, 0, search);
    assert.deepEqual(result.events, [], search);
    assert.equal(result.body.children.length, 0, search);
    assert.equal(new URL(result.entry.href).searchParams.get('edit'), '1');
    assert.equal(new URL(result.entry.href).hash, '#/player/test');
  }
});

test('Инициализация: недоверенный api отвергается до любого доступа к токену', () => {
  for (const api of [...arbitraryApis, ...malformedApis, 'http://127.0.0.1:8090']) {
    const result = browser(page(PUBLIC, api), {forbidStorage: true});
    assert.equal(result.requests.length, 0, api);
    assert.deepEqual(result.events, ['meta'], api);
    const notice = result.body.children[0];
    assert.equal(result.body.children.length, 1, api);
    assert.equal(notice.attributes.role, 'alert');
    assert.match(notice.textContent, /Редактор отключён: Недоверенный адрес API/);
    assert.equal(result.body.classList.contains('nst-edit-on'), false);
  }
  browser(page(), {meta: 'https://user:pass@editor.example.test', forbidStorage: true});
});

test('Инициализация: VPS, loopback и доверенная meta работают с сохранённым токеном', async () => {
  for (const [url, meta, expected] of [
    [page(), '.', PUBLIC], [page(), 'http://127.0.0.1:8090', PUBLIC],
    [page(LOCAL), '', 'http://127.0.0.1:8090'], [page(LOCAL, 'http://localhost:8090'), '', 'http://localhost:8090'],
    [page(), TRUSTED, TRUSTED], [page(), '/nst/', PUBLIC + '/nst'],
  ]) {
    const result = browser(url, {meta});
    await settle();
    assert.deepEqual(result.requests.map(request => request.url), [expected + '/api/state', expected + '/api/publish']);
    assert.deepEqual(result.events.slice(0, 3), ['meta', 'sessionStorage', 'fetch']);
    for (const request of result.requests) {
      assert.equal(request.options.headers.Authorization, 'Bearer ' + TOKEN);
      assert.equal(request.options.redirect, 'error');
    }
    assert.equal(result.body.classList.contains('nst-edit-on'), true);
  }
});

test('Инициализация: старое localStorage и ручной вход используют проверенный адрес', async () => {
  const legacy = browser(page(), {sessionToken: '', localToken: TOKEN});
  await settle();
  assert.deepEqual(legacy.events.slice(0, 4), ['meta', 'sessionStorage', 'localStorage', 'fetch']);
  const login = browser(page(), {meta: TRUSTED, sessionToken: ''});
  assert.equal(login.requests.length, 0);
  login.body.querySelector('.nst-edit-token').value = TOKEN;
  await login.body.querySelector('button').onclick();
  assert.deepEqual(login.requests.map(request => request.url), [TRUSTED + '/api/state', TRUSTED + '/api/publish']);
});

test('Инициализация: последующая подмена URL или meta не переназначает API', async () => {
  const result = browser(page(), {meta: TRUSTED});
  await settle();
  result.location.href = page(PUBLIC, 'https://attacker.example.test');
  result.metaNode.content = 'https://attacker.example.test';
  const refresh = result.body.querySelectorAll('.nst-edit-actions button').find(button => button.textContent === 'обновить');
  await refresh.onclick();
  assert.equal(result.requests.length, 4);
  assert.equal(result.requests.every(request => request.url.startsWith(TRUSTED + '/api/')), true);
});

test('Инициализация: отказ fetch при redirect не вызывает повторный запрос с токеном', async () => {
  const result = browser(page(), {meta: TRUSTED, redirect: true});
  await settle();
  assert.equal(result.requests.length, 1);
  assert.match(result.body.querySelector('.nst-edit-status').textContent, /сервер правки недоступен: Перенаправление запрещено/);
});

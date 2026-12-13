// Контракт настоящего search.js: без DOM-библиотеки, HTTP и внешних зависимостей.
const assert = require('node:assert/strict');
const test = require('node:test');
const { fold, safeHref, validateIndex, search, readState, mount } = require('../search.js');

const KINDS = ['player', 'tournament', 'article', 'quote'];
const INDEX = `site-data/search-${'a'.repeat(64)}.json`;
const POISON = '<img src=x onerror="alert(1)"></script><svg onload="x"> & «Ёж»';

function item(kind, id, title, fields = {}) {
  const urls = { player: 'players.html?q=Alpha&disc=all', tournament: 'soccer.html#/season/9?view=matches',
    article: 'wiki/article.html', quote: 'quotes.html' };
  return { id: `${kind}:${id}`, kind, title, url: urls[kind], meta: 'Архив NST',
    ...(kind === 'quote' ? { text: 'Текст цитаты' } : {}), ...fields };
}

function index(...items) {
  const counts = Object.fromEntries(KINDS.map((kind) => [kind, items.filter((row) => row.kind === kind).length]));
  return { version: 1, counts, items };
}

const sample = () => index(
  item('player', 1, 'Alpha', { aliases: ['Ёж', 'Старый ник'] }),
  item('tournament', 1, 'Кубок Alpha', { meta: 'Футбол · 2020' }),
  item('article', 1, 'Статья Alpha'),
  item('quote', 1, 'Цитата #1 · Alpha', { text: 'Alpha говорит о турнире' }),
  item('player', 2, 'Beta'),
);

function response(data) { return { ok: true, json: async () => data }; }
function deferred() {
  let resolve;
  const promise = new Promise((done) => { resolve = done; });
  return { promise, resolve };
}

class Element {
  constructor(tag, document) {
    this.tagName = tag.toUpperCase(); this.document = document;
    this.children = []; this.attributes = new Map(); this.listeners = new Map();
    this.dataset = {}; this.hidden = false; this.disabled = false; this.value = ''; this._text = '';
  }
  set textContent(value) { this._text = String(value); this.children = []; }
  get textContent() { return this._text + this.children.map((row) => row.textContent).join(''); }
  set innerHTML(_) { throw new Error('Данные поиска нельзя передавать в HTML-парсер'); }
  insertAdjacentHTML() { throw new Error('Данные поиска нельзя передавать в HTML-парсер'); }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this._text = ''; this.children = nodes; }
  setAttribute(key, value) { this.attributes.set(key, String(value)); }
  getAttribute(key) { return this.attributes.get(key) ?? null; }
  addEventListener(name, listener) {
    if (!this.listeners.has(name)) this.listeners.set(name, []);
    this.listeners.get(name).push(listener);
  }
  async emit(name) {
    let prevented = false;
    const event = { target: this, preventDefault() { prevented = true; } };
    await Promise.all((this.listeners.get(name) || []).map((listener) => listener(event)));
    return { prevented };
  }
  querySelector(tag) {
    for (const child of this.children) {
      if (child.tagName === tag.toUpperCase()) return child;
      const nested = child.querySelector(tag);
      if (nested) return nested;
    }
    return null;
  }
  focus() { this.document.activeElement = this; }
}

function fixture({ href = 'http://127.0.0.1/search.html', replies = [], data = sample(), indexUrl = INDEX } = {}) {
  const elements = new Map();
  const doc = {
    activeElement: null, createdTags: [],
    getElementById: (id) => elements.get(id),
    createElement(tag) { this.createdTags.push(tag); return new Element(tag, this); },
  };
  for (const id of ['siteSearch', 'searchQuery', 'searchKind', 'searchResults', 'searchStatus',
    'searchError', 'searchEmpty', 'searchRetry', 'searchMore', 'searchForm', 'searchReset', 'searchErrorText']) {
    const tag = { searchForm: 'form', searchQuery: 'input', searchKind: 'select', searchResults: 'ol',
      searchRetry: 'button', searchMore: 'button', searchReset: 'button' }[id] || 'div';
    elements.set(id, new Element(tag, doc));
  }
  const byId = (id) => elements.get(id);
  byId('siteSearch').setAttribute('data-index-url', indexUrl);
  byId('searchForm').requestSubmit = () => byId('searchForm').emit('submit');
  const events = new Map();
  const win = {
    location: { href },
    addEventListener(name, listener) {
      if (!events.has(name)) events.set(name, []);
      events.get(name).push(listener);
    },
    async emit(name) { await Promise.all((events.get(name) || []).map((listener) => listener())); },
  };
  const history = [href]; let position = 0;
  async function move(delta) {
    const next = position + delta;
    if (next < 0 || next >= history.length) return;
    position = next; win.location.href = history[position]; await win.emit('popstate');
  }
  win.history = {
    pushState(_state, _title, target) {
      const next = new URL(target, win.location.href).href;
      history.splice(position + 1); history.push(next); position++; win.location.href = next;
    },
    back: () => move(-1), forward: () => move(1),
  };
  const calls = [];
  async function fetcher(url, options) {
    calls.push({ url, options });
    const next = replies.length ? replies.shift() : response(data);
    if (next instanceof Error) throw next;
    return typeof next === 'function' ? next() : next;
  }
  const api = mount(doc, win, fetcher);
  return { ...api, byId, doc, win, calls, history, replies };
}

async function submit(view, query, kind = 'all') {
  view.byId('searchQuery').value = query; view.byId('searchKind').value = kind;
  return view.byId('searchForm').requestSubmit();
}

function titles(view) { return view.byId('searchResults').children.map((li) => li.querySelector('h3').textContent); }

test('Нормализация, алиасы и все слова запроса без regex/SQL-подстановок', () => {
  assert.equal(fold('  ЁЖ\u00a0  Ａ  '), 'еж a');
  const rows = validateIndex(sample());
  assert.deepEqual(search(rows, 'ЕЖ').map((row) => row.id), ['player:1']);
  assert.deepEqual(search(rows, '2020 alpha').map((row) => row.id), ['tournament:1']);
  assert.deepEqual(search(rows, 'старый НИК').map((row) => row.id), ['player:1']);
  const literal = validateIndex(index(item('article', 3, '100%_guide [a+]')));
  for (const query of ['%', '_', '%_guide', '[a+]']) assert.equal(search(literal, query).length, 1);
  assert.equal(search(literal, '.*').length, 0);
  for (const kind of KINDS) assert.ok(search(rows, '', kind).every((row) => row.kind === kind));
  assert.equal(search(rows, 'alpha', 'quote').length, 1);
  assert.equal(search(rows, 'alpha', 'unknown').length, 0);
});

test('Ранжирование и порядок стабильны при перестановке записей', () => {
  const raw = index(item('player', 1, 'Mafuta'), item('player', 2, 'Другое имя', { aliases: ['mafuta'] }),
    item('player', 3, 'Mafuta Jr'), item('article', 1, 'Текст о Mafuta'));
  const expected = ['player:1', 'player:2', 'player:3', 'article:1'];
  assert.deepEqual(search(validateIndex(raw), 'mafuta').map((row) => row.id), expected);
  raw.items.reverse();
  assert.deepEqual(search(validateIndex(raw), 'mafuta').map((row) => row.id), expected);
  const copy = index(item('player', 8, 'Одинаково'), item('player', 3, 'Одинаково'));
  assert.deepEqual(search(validateIndex(copy), '').map((row) => row.id), ['player:3', 'player:8']);
  assert.ok(raw.items.every((row) => !Object.hasOwn(row, '_search')));
});

test('Однозначная пара из футбола получает канонический H2H, а спорные имена — нет', () => {
  const players = [item('player', 7, 'Memori', {h2h: true, aliases: ['Memo']}),
    item('player', 8, 'Kunio', {h2h: true}), item('player', 9, 'Два слова', {h2h: true}),
    item('player', 10, 'Баскетбол')];
  const rows = validateIndex(index(...players));
  for (const [query, a, b] of [['Memo KUNIO', 'Memori', 'Kunio'], ['Два слова Kunio', 'Два слова', 'Kunio']]) {
    const first = search(rows, query)[0];
    assert.equal(first.kind, 'comparison');
    assert.equal(first.url, 'soccer.html#/h2h?' + new URLSearchParams({p1:a, p2:b}));
  }
  for (const q of ['Memori Memori', 'Два слова', 'Kunio Баскетбол', 'Нет Kunio', 'Memo Kuni'])
    assert.ok(!search(rows, q).some(r => r.kind === 'comparison'));
  assert.ok(!search(rows, 'Memori Kunio', 'article').some(r => r.kind === 'comparison'));
  const uncertain = validateIndex(index(...players, item('player', 11, 'Третий', {h2h:true, aliases:['Memo']})));
  assert.ok(!search(uncertain, 'Memo Kunio').some(r => r.kind === 'comparison'));
  assert.equal(safeHref('player/%D0%9C%D0%B5%D0%BC%D0%BE.html'), 'player/%D0%9C%D0%B5%D0%BC%D0%BE.html');
});

test('Белый список URL допускает только существующие локальные типы маршрутов', () => {
  const allowed = ['acme-basketball.html#/tournament/t-cup-0123abcd', 'quotes.html', 'acme-basketball.html', 'players.html?q=%D0%81%D0%B6%20%26%2F%3F&disc=all',
    'wiki/good-slug.html', 'soccer.html#/season/9?view=matches', 'soccer.html#/special/club_1?view=about',
    'soccer.html#/team/public%2Fdoc%20%3Ca%3E%26%3F%23?view=about', 'soccer.html#/teams',
    'soccer.html#/special', 'soccer.html#/seasons'];
  for (const value of allowed) assert.equal(safeHref(value), value);
  for (const value of [null, 1, '', 'javascript:alert(1)', 'data:text/html,<script>', '//evil.test',
    'https://evil.test/wiki/a.html', '/wiki/a.html', '../wiki/a.html', 'wiki/../a.html',
    'wiki/index.html', 'wiki/UPPER.html', 'wiki/a%2fb.html', 'wiki/a.html?next=evil',
    'quotes.html#not-real', 'soccer.html#/player/unknown', 'soccer.html#/season/10?view=matches',
    'soccer.html#/special/%?view=about', 'players.html?q=%FF&disc=all',
    'players.html?q=A&disc=all&next=evil', 'players.html?q=A" onfocus="x&disc=all',
    'quotes.html\n', 'wiki\\a.html']) assert.equal(safeHref(value), null, String(value));
});

test('Неверный формат, счётчики, дубли, полнотекст и опасные ссылки отклоняются', () => {
  const invalid = [null, [], 'строка', 7, false, { version: 2 }, { version: 1, items: [] },
    { ...sample(), counts: {} }, { ...sample(), text: 'Лишний полнотекст' },
    { ...sample(), items: Array(50001).fill(null) },
    { ...sample(), counts: { ...sample().counts, player: -1 } },
    { ...sample(), counts: { ...sample().counts, player: '2' } },
    { ...sample(), counts: { ...sample().counts, player: 99 } },
  ];
  // null-запись проверяется без helper, считающего kind.
  invalid.push({ version: 1, counts: { player: 1, tournament: 0, article: 0, quote: 0 }, items: [null] });
  for (const fields of [
    { url: 'javascript:alert(1)' }, { url: '//evil.test' }, { url: '' }, { url: 'quotes.html' },
    { title: '' }, { title: 1 }, { meta: '' }, { id: 'quote:1' }, { id: 'player:0' },
    { aliases: 'Ёж' }, { aliases: [null] }, { aliases: [''] }, { text: 'Вики полнотекст' },
    { body_html: '<p>не входит в индекс</p>' },
  ]) invalid.push(index(item('player', 1, 'Alpha', fields)));
  invalid.push(index(item('quote', 1, 'Цитата', { text: '' })));
  invalid.push(index(item('article', 1, 'Статья', { url: 'players.html?q=Alpha&disc=all' })));
  invalid.push(index(item('tournament', 1, 'Турнир', { url: 'wiki/article.html' })));
  invalid.push(index(item('player', 1, 'A'), item('player', 1, 'Дубль')));
  for (const value of invalid) assert.throws(() => validateIndex(value));
  const valid = index(item('tournament', 1, 'Нет страницы', { id: 'document:1', url: '' }));
  assert.equal(validateIndex(valid)[0].url, '');
});

test('Пустая страница не загружает индекс; нативный submit пишет глубокую ссылку', async () => {
  const view = fixture(); await view.ready;
  assert.equal(view.calls.length, 0);
  assert.equal(view.byId('searchResults').children.length, 0);
  assert.match(view.byId('searchStatus').textContent, /Введите запрос/);
  const event = await submit(view, '  Alpha  ');
  assert.equal(event.prevented, true);
  assert.equal(view.win.location.href, 'http://127.0.0.1/search.html?q=Alpha');
  assert.equal(view.calls.length, 1);
  assert.deepEqual(titles(view), ['Alpha', 'Кубок Alpha', 'Статья Alpha', 'Цитата #1 · Alpha']);
  assert.equal(view.byId('searchResults').getAttribute('aria-busy'), 'false');
  assert.match(view.byId('searchStatus').textContent, /Найдено: 4\. Показано: 4/);
  assert.equal(view.calls[0].url, INDEX);
  assert.deepEqual(view.calls[0].options, { mode: 'same-origin', credentials: 'omit', redirect: 'error',
    cache: 'default', referrerPolicy: 'no-referrer' });
  await submit(view, 'Beta');
  assert.equal(view.calls.length, 1);
  assert.deepEqual(titles(view), ['Beta']);
});

test('Текст названия, алиаса, метаданных и цитаты не попадает в HTML-парсер', async () => {
  const raw = index(item('player', 1, POISON, { aliases: [POISON], meta: POISON }),
    item('article', 1, POISON), item('quote', 1, POISON, { text: POISON }));
  const view = fixture({ href: 'http://127.0.0.1/search.html?type=player', data: raw });
  await view.ready;
  assert.equal(view.byId('searchResults').querySelector('a').textContent, POISON);
  assert.equal(view.byId('searchResults').querySelector('p').textContent, POISON);
  assert.ok(view.byId('searchResults').textContent.includes('Алиасы: ' + POISON));
  await submit(view, '', 'quote');
  assert.equal(view.byId('searchResults').querySelector('blockquote').textContent, POISON);
  assert.ok(!view.doc.createdTags.some((tag) => ['img', 'script', 'svg', 'iframe'].includes(tag)));
  assert.equal(view.calls.length, 1);
});

test('Глубокая ссылка восстанавливает q/type, ограничивает длину и не толкует запрос как URL', async () => {
  const href = 'http://127.0.0.1/search.html?q=' + encodeURIComponent('alpha & ?# / «Ёж»') + '&type=quote';
  const state = readState(href);
  assert.deepEqual(state, { query: 'alpha & ?# / «Ёж»', kind: 'quote' });
  assert.deepEqual(readState('http://127.0.0.1/search.html?type=bad&q=%'), { query: '%', kind: 'all' });
  assert.equal(readState('http://127.0.0.1/search.html?q=' + 'a'.repeat(500)).query.length, 200);
  const view = fixture({ href: 'http://127.0.0.1/search.html?q=Alpha&type=quote' }); await view.ready;
  assert.equal(view.byId('searchQuery').value, 'Alpha');
  assert.equal(view.byId('searchKind').value, 'quote');
  assert.deepEqual(titles(view), ['Цитата #1 · Alpha']);
  await submit(view, 'https://evil.test/?a=<script>&q=1');
  assert.equal(new URL(view.win.location.href).searchParams.get('q'), 'https://evil.test/?a=<script>&q=1');
  assert.equal(view.calls.length, 1);
});

test('Смена типа без запроса находит раздел; Back/Forward и reset восстанавливают состояние', async () => {
  const view = fixture(); await view.ready;
  await submit(view, 'Alpha');
  view.byId('searchKind').value = 'quote'; await view.byId('searchKind').emit('change');
  assert.deepEqual(titles(view), ['Цитата #1 · Alpha']);
  assert.equal(new URL(view.win.location.href).searchParams.get('type'), 'quote');
  await view.byId('searchReset').emit('click');
  assert.equal(view.win.location.href, 'http://127.0.0.1/search.html');
  assert.equal(view.byId('searchQuery').value, ''); assert.equal(view.byId('searchKind').value, 'all');
  assert.equal(view.doc.activeElement, view.byId('searchQuery'));
  assert.match(view.byId('searchStatus').textContent, /сброшен/);
  await view.win.history.back();
  assert.equal(view.byId('searchQuery').value, 'Alpha'); assert.equal(view.byId('searchKind').value, 'quote');
  assert.deepEqual(titles(view), ['Цитата #1 · Alpha']);
  await view.win.history.back(); assert.equal(titles(view).length, 4);
  await view.win.history.forward(); assert.deepEqual(titles(view), ['Цитата #1 · Alpha']);
  await submit(view, '', 'player'); assert.deepEqual(titles(view), ['Alpha', 'Beta']);
  assert.equal(new URL(view.win.location.href).search, '?type=player');
  assert.equal(view.calls.length, 1);
  for (const kind of KINDS) {
    await submit(view, '', kind);
    assert.ok(view.byId('searchResults').children.every((li) => li.children[0].dataset.kind === kind));
  }
});

test('Ошибки HTTP, JSON и формата доступны для повтора; сбой не остаётся в кэше', async () => {
  const failures = [new Error('соединение'), { ok: false },
    { ok: true, json: async () => { throw new SyntaxError('JSON'); } },
    response(null), response(index(item('article', 1, 'A', { body_text: 'Не нужен полнотекст' })))];
  for (const failure of failures) {
    const view = fixture({ href: 'http://127.0.0.1/search.html?q=Alpha', replies: [failure] });
    await view.ready;
    assert.equal(view.byId('searchError').hidden, false);
    assert.equal(view.byId('searchRetry').disabled, false);
    assert.equal(view.byId('searchResults').children.length, 0);
    assert.match(view.byId('searchStatus').textContent, /недоступен/);
    assert.match(view.byId('searchErrorText').textContent, /HTTP-раздачу/);
    await view.byId('searchRetry').emit('click');
    assert.equal(view.calls.length, 2); assert.equal(view.calls[1].options.cache, 'reload');
    assert.equal(view.byId('searchError').hidden, true);
    assert.equal(titles(view).length, 4);
    assert.equal(view.doc.activeElement, view.byId('searchResults').querySelector('a'));
  }
});

test('Небезопасный путь индекса отклоняется до fetch', async () => {
  for (const indexUrl of ['https://evil.test/index.json', '//evil.test', '../site-data/search.json',
    '/site-data/search.json', 'site-data/search-wrong.json', INDEX + '?next=evil']) {
    const view = fixture({ href: 'http://127.0.0.1/search.html?q=Alpha', indexUrl }); await view.ready;
    assert.equal(view.calls.length, 0);
    assert.equal(view.byId('searchError').hidden, false);
  }
});

test('Повторный сбой оставляет клавиатурный фокус на retry', async () => {
  const view = fixture({ href: 'http://127.0.0.1/search.html?q=Alpha', replies: [{ ok: false }, { ok: false }] });
  await view.ready; await view.byId('searchRetry').emit('click');
  assert.equal(view.byId('searchError').hidden, false);
  assert.equal(view.doc.activeElement, view.byId('searchRetry'));
  await view.byId('searchReset').emit('click');
  assert.equal(view.byId('searchError').hidden, true);
  assert.equal(view.doc.activeElement, view.byId('searchQuery'));
});

test('Общий in-flight запрос использует последний запрос пользователя, не устаревший', async () => {
  const waiting = deferred();
  const view = fixture({ replies: [() => waiting.promise] }); await view.ready;
  const first = submit(view, 'Alpha'); const second = submit(view, 'Beta');
  assert.equal(view.calls.length, 1);
  assert.equal(view.byId('searchResults').getAttribute('aria-busy'), 'true');
  assert.equal(view.byId('searchRetry').disabled, true);
  waiting.resolve(response(sample())); await Promise.all([first, second]);
  assert.deepEqual(titles(view), ['Beta']);
  assert.equal(view.win.location.href, 'http://127.0.0.1/search.html?q=Beta');
  assert.equal(view.byId('searchResults').getAttribute('aria-busy'), 'false');
});

test('Сброс во время загрузки не отменяется поздним успехом или ошибкой', async () => {
  for (const reply of [response(sample()), { ok: false }]) {
    const waiting = deferred();
    const view = fixture({ replies: [() => waiting.promise] }); await view.ready;
    const pending = submit(view, 'Alpha');
    await view.byId('searchReset').emit('click');
    waiting.resolve(reply); await pending;
    assert.equal(view.byId('searchResults').children.length, 0);
    assert.equal(view.byId('searchResults').getAttribute('aria-busy'), 'false');
    assert.equal(view.byId('searchError').hidden, true);
    assert.match(view.byId('searchStatus').textContent, /сброшен/);
    assert.equal(view.doc.activeElement, view.byId('searchQuery'));
    await submit(view, 'Beta'); assert.deepEqual(titles(view), ['Beta']);
    assert.equal(view.calls.length, 2);
  }
});

test('Back во время загрузки не возвращает результаты на пустой экран', async () => {
  const waiting = deferred(); const view = fixture({ replies: [() => waiting.promise] }); await view.ready;
  const pending = submit(view, 'Alpha');
  await view.win.history.back();
  waiting.resolve(response(sample())); await pending;
  assert.equal(view.byId('searchQuery').value, ''); assert.equal(view.byId('searchKind').value, 'all');
  assert.equal(titles(view).length, 0); assert.match(view.byId('searchStatus').textContent, /Введите запрос/);
});

test('Пагинация по 40 и клавиатурный фокус первого добавленного результата', async () => {
  const data = index(...Array.from({ length: 85 }, (_, id) => item('player', id + 1, `Участник ${String(id + 1).padStart(3, '0')}`)));
  const view = fixture({ href: 'http://127.0.0.1/search.html?type=player', data }); await view.ready;
  assert.equal(titles(view).length, 40); assert.equal(view.byId('searchMore').hidden, false);
  await view.byId('searchMore').emit('click');
  assert.equal(titles(view).length, 80);
  assert.equal(view.doc.activeElement, view.byId('searchResults').children[40].querySelector('a'));
  await view.byId('searchMore').emit('click');
  assert.equal(titles(view).length, 85); assert.equal(view.byId('searchMore').hidden, true);
  assert.equal(view.doc.activeElement, view.byId('searchResults').children[80].querySelector('a'));
  assert.equal(view.calls.length, 1);
  await submit(view, 'Участник 085', 'player');
  assert.deepEqual(titles(view), ['Участник 085']); assert.equal(view.byId('searchMore').hidden, true);
});

test('Нет страницы: заголовок без выдуманной ссылки доступен для фокуса', async () => {
  const data = index(item('tournament', 1, 'Недатированный турнир', { url: '', meta: 'Отдельной страницы пока нет' }));
  const view = fixture({ href: 'http://127.0.0.1/search.html?type=tournament', data }); await view.ready;
  assert.equal(view.byId('searchResults').querySelector('a'), null);
  assert.equal(view.byId('searchResults').querySelector('h3').tabIndex, -1);
  assert.ok(view.byId('searchResults').textContent.includes('Отдельной страницы пока нет'));
});

test('Пустая выдача объявляется, а повтор успешной пустой загрузки фокусирует статус', async () => {
  const view = fixture({ href: 'http://127.0.0.1/search.html?q=НетТакого', replies: [{ ok: false }] }); await view.ready;
  await view.byId('searchRetry').emit('click');
  assert.equal(view.byId('searchEmpty').hidden, false);
  assert.equal(view.byId('searchMore').hidden, true);
  assert.equal(view.byId('searchResults').getAttribute('aria-busy'), 'false');
  assert.match(view.byId('searchStatus').textContent, /Найдено: 0\. Показано: 0/);
  assert.equal(view.doc.activeElement, view.byId('searchStatus'));
  await view.byId('searchReset').emit('click');
  assert.equal(view.byId('searchEmpty').hidden, true); assert.equal(view.byId('searchError').hidden, true);
});

test('Номер привязан к слову «сезон» и не находится внутри чужих цифр', () => {
  const rows = validateIndex(index(
    item('tournament', 1, 'Season 9 Дворовая лига'),
    item('tournament', 2, 'Tiny Toon/ACME All-Stars Season 9'),
    item('tournament', 3, 'Season 19'),
    item('tournament', 4, 'Season 90'),
    item('article', 1, 'Регламент NHL 94 13 сезон'),
    item('article', 2, 'Ronaldinho 98. Турнир по ПК. Сезон 1'),
    item('article', 3, 'Регламент 9 сезона'),
    item('player', 1, 'Клуб', { aliases: ['Ёж 19'] })));
  for (const q of ['Сезон 9', 'SEASON 9', '9-й сезон', '  сЕЗОН   9 ']) {
    assert.deepEqual(search(rows, q, 'tournament').map(r => r.id), ['tournament:1', 'tournament:2']);
    assert.deepEqual(search(rows, q, 'article').map(r => r.id), ['article:3']);
  }
  assert.deepEqual(search(rows, 'сезон 9 лига').map(r => r.id), ['tournament:1']);
  assert.deepEqual(search(rows, 'еж 19').map(r => r.id), ['player:1']);
});

test('URL дивизиона принимает названия из архива, но не чужой адрес и не лишние параметры', () => {
  const path = 'soccer.html#/season/9?view=matches&league=';
  for (const value of ['Дворовая лига','Высшая (Единая) лига','Плей-офф','Кубок лиг','Метеоры']) {
    const link = path + new URLSearchParams({ league: value }).toString().slice(7);
    assert.equal(safeHref(link), link);
  }
  for (const invalid of ['', '+', '++a', '%00', '%26x%3D1', 'a&view=tables', 'a#b', '%FA', '%2F%2Fhost']) {
    assert.equal(safeHref(path + invalid), null);
  }
});

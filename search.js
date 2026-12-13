// Общий поиск читает только свой статический индекс; данные вставляются как текст.
(function () {
  'use strict';

  const KINDS = ['player', 'tournament', 'article', 'quote'];
  const LABELS = { comparison: 'Личные встречи', player: 'Игрок', tournament: 'Турнир', article: 'Статья', quote: 'Цитата' };
  const PAGE_SIZE = 40;
  const QUERY_LIMIT = 200;
  const INDEX_URL = /^site-data\/search-[a-f0-9]{64}\.json$/;

  function fold(value) {
    return String(value || '').normalize('NFKC').toLowerCase().replace(/ё/g, 'е').replace(/\s+/g, ' ').trim();
  }

  // Парный запрос о сезоне: «9 сезона» и «Season 9» равны, но не «19 сезон» и не «NHL 94».
  function seasonText(text) {
    return text.replace(/(?<![\p{L}\d])(?:(?:сезон(?:а|е|у|ом)?|season)\s*(\d+)|(\d+)(?:-й|-го)?\s+(?:сезон(?:а|е|у|ом)?|season))(?![\p{L}\d])/gu,
      (_, after, before) => 'season:' + (after || before) + ';');
  }

  function safeHref(value) {
    if (typeof value !== 'string' || /[\s\\\u0000-\u001f\u007f]/.test(value)) return null;
    if (value.startsWith('soccer.html#/season/') && value.includes('&league=')) {
      const match = /^soccer\.html#\/season\/[1-9]\?view=matches&league=([a-zA-Z0-9%+-]{1,480})$/.exec(value);
      if (!match) return null;
      try {
        const name = decodeURIComponent(match[1].replace(/\+/g, ' '));
        return name === name.trim() && /^[a-zа-яё0-9 ()-]{1,80}$/iu.test(name) ? value : null;
      } catch (_) { return null; }
    }
    if (value.startsWith('player/')) {
      const match = /^player\/([A-Za-z0-9_%-]+)\.html$/.exec(value);
      if (!match) return null;
      try {
        const slug = decodeURIComponent(match[1]);
        return /^[\p{L}\p{N}_-]+$/u.test(slug) ? value : null;
      } catch (_) { return null; }
    }
    const allowed = /^(?:quotes\.html|acme-basketball\.html(?:#\/tournament\/t-[a-zA-Z0-9_%~-]+-[a-f0-9]{8})?|players\.html\?q=[a-zA-Z0-9_.~%-]+&disc=all|wiki\/[a-z0-9]+(?:-[a-z0-9]+)*\.html|soccer\.html#\/(?:season\/[1-9]\?view=matches|(?:team|special)\/[a-zA-Z0-9_.~%-]+\?view=about|seasons|teams|special))$/;
    if (!allowed.test(value) || value === 'wiki/index.html') return null;
    try { decodeURIComponent(value); } catch (_) { return null; }
    return value;
  }

  function validateIndex(data) {
    if (!data || typeof data !== 'object' || Array.isArray(data) || data.version !== 1 ||
        Object.keys(data).some((key) => !['version', 'counts', 'items'].includes(key)) ||
        !Array.isArray(data.items) || data.items.length > 50000 ||
        !data.counts || typeof data.counts !== 'object' || Array.isArray(data.counts) ||
        Object.keys(data.counts).length !== KINDS.length ||
        KINDS.some((kind) => !Number.isSafeInteger(data.counts[kind]) || data.counts[kind] < 0)) {
      throw new Error('Неподдерживаемый формат индекса');
    }
    const ids = new Set();
    const counts = Object.fromEntries(KINDS.map((kind) => [kind, 0]));
    const fields = new Set(['id', 'kind', 'title', 'url', 'meta', 'aliases', 'text', 'h2h']);
    const urls = { article: 'wiki/', quote: 'quotes.html', tournament: '' };
    const items = data.items.map((item) => {
      if (!item || typeof item !== 'object' || Array.isArray(item) || Object.keys(item).some((key) => !fields.has(key)) ||
          !KINDS.includes(item.kind) || typeof item.title !== 'string' || !item.title.trim() ||
          typeof item.meta !== 'string' || !item.meta.trim() || typeof item.url !== 'string' ||
          (item.url === '' ? item.kind !== 'tournament' : !safeHref(item.url)) ||
          (item.kind === 'player' && !/^(?:player\/|players\.html\?)/.test(item.url)) ||
          (item.h2h !== undefined && (item.kind !== 'player' || item.h2h !== true)) ||
          (Object.hasOwn(urls, item.kind) && item.kind !== 'tournament' && !item.url.startsWith(urls[item.kind])) ||
          (item.kind === 'tournament' && item.url && !/^(?:soccer|acme-basketball)\.html/.test(item.url)) ||
          typeof item.id !== 'string' || !/^(?:player|tournament|document|article|quote):[1-9][0-9]*$/.test(item.id) ||
          (item.id.split(':')[0] === 'document' ? item.kind !== 'tournament' : item.id.split(':')[0] !== item.kind) ||
          ids.has(item.id) || (item.kind === 'quote' ? typeof item.text !== 'string' || !item.text.trim() : item.text !== undefined) ||
          (item.aliases !== undefined && (!Array.isArray(item.aliases) || item.aliases.some((alias) => typeof alias !== 'string' || !alias.trim())))) {
        throw new Error('Повреждённая запись индекса');
      }
      ids.add(item.id);
      counts[item.kind]++;
      const aliases = item.aliases || [];
      return { ...item, aliases, _title: fold(item.title), _aliases: aliases.map(fold),
        _search: fold([item.title, item.meta, item.text || '', ...aliases].join(' ')) };
    });
    if (KINDS.some((kind) => counts[kind] !== data.counts[kind])) throw new Error('Неверные счётчики индекса');
    return items;
  }

  // Не угадываем коллизии алиасов, разбиения составных ников и полные имена игроков.
  function comparison(items, needle) {
    if (!needle.includes(' ')) return null;
    const names = new Map();
    for (const player of items) {
      if (player.kind !== 'player') continue;
      for (const name of [player._title, ...player._aliases]) {
        if (!names.has(name)) names.set(name, player);
        else if (names.get(name) !== player) names.set(name, null);
      }
    }
    if (names.has(needle)) return null;
    const words = needle.split(' ');
    let pair;
    for (let i = 1; i < words.length; i++) {
      const left = words.slice(0, i).join(' '), right = words.slice(i).join(' ');
      if (!names.has(left) || !names.has(right)) continue;
      const a = names.get(left), b = names.get(right);
      if (!a || !b || a === b || !a.h2h || !b.h2h || (pair && (a !== pair[0] || b !== pair[1]))) return null;
      pair = [a, b];
    }
    if (!pair) return null;
    const [a, b] = pair;
    return {kind: 'comparison', title: a.title + ' — ' + b.title, meta: 'Сравнить игроков в Goal 3',
      url: 'soccer.html#/h2h?' + new URLSearchParams({p1: a.title, p2: b.title})};
  }

  function search(items, query, kind = 'all') {
    const needle = fold(String(query || '').slice(0, QUERY_LIMIT));
    const normalized = seasonText(needle);
    const seasonQuery = normalized !== needle;
    const terms = normalized.split(' ').filter(Boolean);
    function rank(item) {
      if (!needle) return 0;
      if (item._title === needle) return 0;
      if (item._aliases.includes(needle)) return 1;
      if (item._title.startsWith(needle) || (seasonQuery && seasonText(item._title).startsWith(normalized))) return 2;
      if (item._aliases.some((alias) => alias.startsWith(needle))) return 3;
      if (item._title.includes(needle)) return 4;
      return 5;
    }
    const found = items.filter((item) => {
      if (kind !== 'all' && item.kind !== kind) return false;
      const text = seasonQuery ? seasonText(item._search) : item._search;
      return terms.every((term) => text.includes(term));
    })
      .sort((a, b) => rank(a) - rank(b) || KINDS.indexOf(a.kind) - KINDS.indexOf(b.kind) ||
        a.title.localeCompare(b.title, 'ru') || a.id.localeCompare(b.id));
    const pair = (kind === 'all' || kind === 'player') && comparison(items, needle);
    if (pair) found.unshift(pair);
    return found;
  }

  function readState(href) {
    const params = new URL(href).searchParams;
    return { query: (params.get('q') || '').slice(0, QUERY_LIMIT),
      kind: KINDS.includes(params.get('type')) ? params.get('type') : 'all' };
  }

  function mount(doc, win, fetcher = (url, options) => win.fetch(url, options)) {
    const byId = (id) => doc.getElementById(id);
    const root = byId('siteSearch');
    const query = byId('searchQuery'), kind = byId('searchKind'), results = byId('searchResults');
    const status = byId('searchStatus'), error = byId('searchError'), empty = byId('searchEmpty');
    const retry = byId('searchRetry'), more = byId('searchMore');
    const indexUrl = root.getAttribute('data-index-url');
    let state = readState(win.location.href), items = null, pending = null;
    let matches = [], limit = PAGE_SIZE, generation = 0;

    function controls() { query.value = state.query; kind.value = state.kind; }
    function active() { return Boolean(fold(state.query)) || state.kind !== 'all'; }
    function busy(value) { results.setAttribute('aria-busy', String(value)); retry.disabled = value; }
    function clear() { results.replaceChildren(); more.hidden = true; empty.hidden = true; error.hidden = true; }
    function idle(message = 'Введите запрос или выберите раздел. Индекс загрузится только для поиска.') {
      clear(); busy(false); status.textContent = message;
    }
    function node(tag, className, text) {
      const element = doc.createElement(tag);
      if (className) element.className = className;
      if (text !== undefined) element.textContent = text;
      return element;
    }
    function resultNode(item) {
      const li = node('li'), card = node('article', 'search-result clean-card');
      card.dataset.kind = item.kind;
      card.append(node('span', 'result-kind', LABELS[item.kind]));
      const title = node('h3');
      const href = item.kind === 'comparison' ? item.url : safeHref(item.url);
      if (href) {
        const link = node('a', '', item.title); link.href = item.kind === 'quote' ? href + '?id=' + item.id.split(':')[1] : href;
        title.append(link);
      } else { title.textContent = item.title; title.tabIndex = -1; }
      card.append(title, node('p', 'result-meta', item.meta));
      if (item.kind === 'player' && item.aliases.length) {
        card.append(node('p', 'result-aliases', 'Алиасы: ' + item.aliases.join(', ')));
      }
      if (item.text) card.append(node('blockquote', 'result-text', item.text));
      li.append(card);
      return li;
    }
    function renderResults() {
      results.replaceChildren(...matches.slice(0, limit).map(resultNode));
      const shown = Math.min(limit, matches.length);
      more.hidden = shown >= matches.length;
      empty.hidden = matches.length !== 0;
      status.textContent = `Найдено: ${matches.length}. Показано: ${shown}.`;
    }
    function render() {
      clear(); busy(false);
      matches = search(items, state.query, state.kind);
      renderResults();
    }
    function address() {
      const url = new URL(win.location.href);
      url.search = ''; url.hash = '';
      if (state.query) url.searchParams.set('q', state.query);
      if (state.kind !== 'all') url.searchParams.set('type', state.kind);
      if (url.href !== win.location.href) win.history.pushState(null, '', url.href);
    }
    function focusResults() {
      const first = results.querySelector('a') || results.querySelector('h3');
      if (first) first.focus();
      else { status.tabIndex = -1; status.focus(); }
    }
    async function run(reload = false, returnFocus = false) {
      const current = ++generation;
      limit = PAGE_SIZE;
      if (!active()) { idle(); return; }
      if (items && !reload && !pending) { render(); return; }
      clear(); busy(true); status.textContent = 'Загружаем лёгкий указатель архива…';
      if (!pending) {
        pending = (async () => {
          try {
            if (!INDEX_URL.test(indexUrl)) throw new Error('Небезопасный путь индекса');
            const response = await fetcher(indexUrl, {
              mode: 'same-origin', credentials: 'omit', redirect: 'error',
              cache: reload ? 'reload' : 'default', referrerPolicy: 'no-referrer',
            });
            if (!response.ok) throw new Error('Не удалось загрузить индекс');
            return validateIndex(await response.json());
          } catch (_) { return null; }
        })();
      }
      const request = pending;
      const loaded = await request;
      if (pending === request) pending = null;
      if (current !== generation) return;
      items = loaded;
      if (items) { render(); if (returnFocus) focusResults(); return; }
      clear(); busy(false); error.hidden = false;
      byId('searchErrorText').textContent = 'Не удалось загрузить поисковый указатель. Проверьте соединение и повторите загрузку. Если открыт файл с диска, используйте HTTP-раздачу сайта.';
      status.textContent = 'Поиск недоступен: указатель не загружен.';
      if (returnFocus) retry.focus();
    }
    function submit(event) {
      if (event) event.preventDefault();
      state = { query: query.value.trim().slice(0, QUERY_LIMIT), kind: KINDS.includes(kind.value) ? kind.value : 'all' };
      controls(); address(); return run();
    }
    function reset() {
      generation++; matches = []; limit = PAGE_SIZE;
      state = { query: '', kind: 'all' }; controls(); address();
      idle('Поиск сброшен. Введите запрос или выберите раздел.'); query.focus();
    }
    function showMore() {
      const previous = limit;
      limit += PAGE_SIZE; renderResults();
      const next = results.children[previous];
      if (next) (next.querySelector('a') || next.querySelector('h3')).focus();
    }
    byId('searchForm').addEventListener('submit', submit);
    kind.addEventListener('change', submit);
    byId('searchReset').addEventListener('click', reset);
    retry.addEventListener('click', () => run(true, true));
    more.addEventListener('click', showMore);
    win.addEventListener('popstate', () => { state = readState(win.location.href); controls(); return run(); });
    controls();
    return { ready: run(), submit, reset, retry: () => run(true, true), showMore };
  }

  const api = { fold, safeHref, validateIndex, search, readState, mount };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  if (typeof document !== 'undefined' && document.getElementById('siteSearch')) mount(document, window);
})();

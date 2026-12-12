(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const local = location.protocol === 'http:' && ['localhost', '127.0.0.1'].includes(location.hostname);
  const base = local ? `http://${location.hostname}:8090` : location.origin;
  const state = { token: '', busy: false, items: [], page: 0, row: null, detail: null, choice: null, draft: null };
  const size = 20;
  const show = (id, yes) => { $(id).hidden = !yes; };
  const say = message => { $('status').textContent = message; };
  const node = (tag, content) => {
    const el = document.createElement(tag);
    if (content !== undefined) el.textContent = content;
    return el;
  };
  const print = value => JSON.stringify(value, null, 2);
  const describe = value => value === null ? 'Нет активной правки' : Object.entries(value)
    .map(([key, data]) => `${({title: 'Название', note: 'Примечание', scores: 'Счёт', player_id: 'ID', slug: 'Slug'})[key]}: ${Array.isArray(data) ? data.join(':') : data}`).join('\n');

  function logout() {
    Object.assign(state, { token: '', items: [], row: null, detail: null, choice: null, draft: null });
    ['items', 'evidence', 'history', 'candidates', 'comparison', 'current', 'selected'].forEach(id => $(id).replaceChildren());
    ['change', 'catalog', 'browse', 'login'].forEach(id => $(id).reset());
    show('workspace', false);
    show('details', false);
    show('login', true);
  }

  async function call(path, params, body) {
    const query = params ? `?${new URLSearchParams(params)}` : '';
    const response = await fetch(`${base}/api/acme/${path}${query}`, {
      method: body ? 'POST' : 'GET', cache: 'no-store', credentials: 'omit', redirect: 'error',
      headers: { Authorization: `Bearer ${state.token}`, ...(body && {'Content-Type': 'application/json'}) },
      body: body && JSON.stringify(body),
    });
    if (response.status === 401) logout();
    const answer = await response.json();
    if (!response.ok || !answer.ok) throw new Error(answer.error || `HTTP ${response.status}`);
    return answer;
  }

  async function run(action) {
    if (state.busy) return;
    state.busy = true;
    say('Загрузка…');
    $('workspace').setAttribute('aria-busy', 'true');
    try { say(await action() || ''); }
    catch (error) { say(error.message || 'Ошибка запроса'); }
    finally { state.busy = false; $('workspace').removeAttribute('aria-busy'); }
  }

  const button = (label, action) => {
    const el = node('button', label);
    el.type = 'button';
    el.addEventListener('click', action);
    return el;
  };
  function drawList() {
    const start = state.page * size;
    const rows = state.items.slice(start, start + size);
    $('items').replaceChildren(...rows.map(row => {
      const li = node('li');
      const trigger = button(`${row.label}${row.missing ? ' · источник удалён' : ''}${row.version ? ` · v${row.version}` : ''}`,
        () => run(() => open(row)));
      if (state.row?.key === row.key) trigger.setAttribute('aria-current', 'true');
      li.append(trigger);
      return li;
    }));
    $('count').textContent = rows.length ? `${start + 1}–${start + rows.length} из ${state.items.length}` : 'Записи не найдены';
    $('prev').disabled = state.page === 0;
    $('next').disabled = start + size >= state.items.length;
  }

  async function browse() {
    const kind = $('kind').value;
    state.items = [];
    $('items').replaceChildren();
    show('details', false);
    const {items} = await call('items', {kind, q: $('query').value});
    state.items = items.map(row => ({...row, kind})).sort((a, b) => a.label.localeCompare(b.label, 'ru'));
    state.page = 0;
    state.row = null;
    state.detail = null;
    clearDraft();
    show('details', false);
    drawList();
  }

  function clearDraft() {
    state.draft = null;
    show('review', false);
  }

  function protocol(parent, item) {
    parent.append(node('p', [item.tournament, item.stage, item.source_locator || item.source_page, item.ref].filter(Boolean).join(' · ')));
    if (item.sides) parent.append(node('p', `${item.sides.map(side => side.join(' + ')).join(' — ')} · ${item.scores.join(':')}${item.overtime_score ? ` · ОТ ${item.overtime_score.join(':')}` : ''}${item.technical ? ' · технический' : ''}`));
    for (const [label, raw] of item.links || []) {
      try {
        const url = new URL(raw);
        if (!['http:', 'https:'].includes(url.protocol)) continue;
        const link = node('a', `Источник: ${label}`);
        link.href = url.href;
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        const line = node('p');
        line.append(link);
        parent.append(line);
      } catch (_) { /* invalid archived URL */ }
    }
    if (item.source_text || item.table_row) parent.append(node('pre', item.source_text || print(item.table_row)));
    if (item.note) parent.append(node('p', `Примечание источника: ${item.note}`));
  }

  function evidence(kind, source) {
    const box = $('evidence');
    box.replaceChildren();
    if (!source) return box.append(node('p', 'Источник больше не найден в носителе.'));
    if (kind === 'match') return protocol(box, source);
    if (kind === 'tournament') {
      box.append(node('p', `${source.title} · ${source.season} · ${source.kind}`),
        node('pre', source.refs.join('\n')));
      return;
    }
    box.append(node('p', `Точное написание: ${source.nickname} · записей: ${source.evidence.length}`));
    for (const item of source.evidence) {
      const detail = node('details');
      detail.append(node('summary', `${item.tournament} · ${item.source_locator || item.ref}`));
      protocol(detail, item);
      box.append(detail);
    }
  }

  async function open(row) {
    const detail = await call('item', {kind: row.kind, key: row.key});
    Object.assign(state, { row, detail, choice: null });
    row.version = detail.version;
    drawList();
    clearDraft();
    $('change').reset();
    $('catalog').reset();
    $('candidates').replaceChildren();
    show('candidates', false);
    show('selected', false);
    $('detail-title').textContent = row.label;
    $('version').textContent = `Версия ${detail.version}${detail.stale ? ' · Правка не действует: источник или карточка изменились' : ''}`;
    $('current').textContent = describe(detail.current) + (detail.player ? ` · ${detail.player}` : '');
    evidence(row.kind, detail.source);
    const exists = Boolean(detail.source);
    const nickname = row.kind === 'nickname';
    show('catalog', exists && nickname);
    show('title-field', exists && row.kind === 'tournament');
    show('score-field', detail.score_editable);
    show('note-field', exists && !nickname);
    show('preview', exists);
    const removable = detail.history.length > 0 && detail.history[0].value !== null;
    show('remove', removable);
    $('remove').textContent = nickname ? 'Снять связь' : 'Снять правку';
    show('change', exists || removable);
    $('title').value = detail.current?.title ?? '';
    $('note').value = detail.current?.note ?? '';
    $('s1').value = detail.current?.scores?.[0] ?? '';
    $('s2').value = detail.current?.scores?.[1] ?? '';
    $('catalog-query').value = nickname && exists ? row.key : '';
    $('edit-hint').textContent = nickname ? 'Сверьте источник и выберите карточку явно. Каталог не изменится.'
      : row.kind === 'match' && !detail.score_editable ? 'Счёт этого протокола не редактируется.'
      : 'Пустые поля сохраняют исходные значения. Правка заменяет предыдущую редакцию целиком.';
    $('history').replaceChildren(...detail.history.map(event => {
      const li = node('li', `v${event.version} · ${event.editor} · ${event.saved_at} · ${event.reason}`);
      li.append(node('pre', describe(event.value)));
      return li;
    }));
    show('details', true);
    $('detail-title').focus();
  }

  async function findPlayer() {
    const {players} = await call('catalog', {q: $('catalog-query').value});
    const list = node('ul');
    for (const player of players) {
      const label = `${player.nick} · #${player.player_id} · ${player.slug}`;
      const li = node('li');
      li.append(button(`Выбрать ${label}`, () => {
        state.choice = {player_id: player.player_id, slug: player.slug};
        $('selected').textContent = `Выбрано: ${label}`;
        show('selected', true);
        clearDraft();
      }));
      if (player.aliases.length) li.append(node('small', ` · Алиасы: ${player.aliases.join(', ')}`));
      list.append(li);
    }
    $('candidates').replaceChildren(node('p', players.length ? 'Карточки (до 40)' : 'Карточки не найдены'), list);
    show('candidates', true);
  }

  function proposal() {
    if (state.row.kind === 'nickname') {
      if (!state.choice) throw new Error('Сначала выберите карточку каталога.');
      return state.choice;
    }
    const value = {};
    if (!$('title-field').hidden && $('title').value.trim()) value.title = $('title').value;
    if ($('note').value.trim()) value.note = $('note').value;
    if (!$('score-field').hidden && ($('s1').value || $('s2').value)) {
      if (!$('s1').value || !$('s2').value) throw new Error('Укажите счёт обеих сторон.');
      value.scores = [$('s1').valueAsNumber, $('s2').valueAsNumber];
    }
    if (!Object.keys(value).length) throw new Error('Введите правку или воспользуйтесь кнопкой снятия.');
    return value;
  }

  async function preview(remove) {
    clearDraft();
    if (!$('change').reportValidity()) return;
    const {row, detail} = state;
    const body = {kind: row.kind, key: row.key, value: remove ? null : proposal(), reason: $('reason').value,
      persist: false, version: detail.version, source_version: detail.source_version, preview: null};
    const answer = await call('change', null, body);
    if ($('reason').value !== body.reason || (!remove && print(proposal()) !== print(body.value))) return;
    state.draft = {...body, persist: true, preview: answer.preview};
    $('comparison').textContent = `Было:\n${describe(answer.before)}\n\nСтанет:\n${describe(answer.after)}\n\nОснование: ${body.reason}`;
    show('review', true);
    $('review-title').focus();
  }

  $('login').addEventListener('submit', event => {
    event.preventDefault();
    run(async () => {
      state.token = $('token').value.trim();
      $('token').value = '';
      try { await browse(); } catch (error) { logout(); throw error; }
      show('login', false);
      show('workspace', true);
      $('kind').focus();
    });
  });
  $('logout').addEventListener('click', () => { if (!state.busy) { logout(); say('Вы вышли.'); $('token').focus(); } });
  $('browse').addEventListener('submit', event => { event.preventDefault(); run(browse); });
  $('kind').addEventListener('change', () => run(browse));
  for (const [id, delta] of [['prev', -1], ['next', 1]]) {
    $(id).addEventListener('click', () => { if (!state.busy) { state.page += delta; drawList(); } });
  }
  $('catalog').addEventListener('submit', event => { event.preventDefault(); run(findPlayer); });
  $('change').addEventListener('input', clearDraft);
  $('change').addEventListener('submit', event => { event.preventDefault(); run(() => preview(false)); });
  $('remove').addEventListener('click', () => run(() => preview(true)));
  $('save').addEventListener('click', () => run(async () => {
    const draft = state.draft;
    if (!draft) return;
    clearDraft();
    const saved = await call('change', null, draft);
    try { await open(state.row); } catch (error) { return `Версия ${saved.version} сохранена; перечитайте запись: ${error.message}`; }
    return `Версия ${saved.version} сохранена. Архив обновится после сборки и публикации.`;
  }));
})();

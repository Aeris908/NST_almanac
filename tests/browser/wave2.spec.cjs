// Независимая приёмка: реальные генераторы, HTTP-ответы и неизменённый продуктовый JS.
const { test, expect, fault } = require('./fixtures.cjs');

async function assertBracket(page, detail) {
  await page.locator('#tournamentTabs [data-tab="bracket"]').click();
  const groups = page.locator('#tournamentBracketContent .bracket-group');
  await expect(groups).toHaveCount(detail.brackets.length);
  const series = new Map(detail.series.map(row => [row.ref, row]));
  for (const [index, bracket] of detail.brackets.entries()) {
    const group = groups.nth(index);
    await expect(group.locator('h4')).toHaveText(bracket.name);
    const expectedRefs = bracket.rounds.flatMap(round => round.series);
    await expect(group.locator('.series-card')).toHaveCount(expectedRefs.length);
    const actualRefs = [];
    for (const card of await group.locator('.series-card').all()) actualRefs.push(await card.getAttribute('data-series-ref'));
    expect(actualRefs).toEqual(expectedRefs);
    await expect(group.locator('.series-card').first()).toBeVisible();
    if (bracket.mode === 'tree') {
      await expect(group.locator('.bracket-round')).toHaveCount(bracket.rounds.length);
      const links = bracket.links.map(link => {
        const from = series.get(link.from), to = series.get(link.to);
        return `${(from.winner?.names || from.sides[0]).join(' + ')} → ${to.sides[link.side].join(' + ')}`;
      }).join(' · ');
      await expect(group.locator('.bracket-connections')).toHaveText(links);
      await expect(group.locator('.bracket-connections')).not.toContainText('не-массив');
    }
  }
}

test('ACME: один HTTP 200 с nested winner → retry/refetch → полная связанная сетка и повторный вход', async ({ page, request, safety }, testInfo) => {
  await page.goto('/acme-basketball.html#/tournaments');
  await expect(page.locator('#tournamentGrid .tournament-card').first()).toBeVisible();
  const html = await (await request.get('/acme-basketball.html')).text();
  const summary = JSON.parse(html.match(/<script>const ACME = ([\s\S]*?);<\/script>/)[1]);
  let selected;
  for (const row of summary.archive.tournaments) {
    const response = await request.get('/' + row.lazy_url);
    expect(response.status()).toBe(200);
    const detail = await response.json();
    const series = new Map(detail.series.map(item => [item.ref, item]));
    const link = detail.brackets.filter(bracket => bracket.mode === 'tree')
      .flatMap(bracket => bracket.links).find(item => Array.isArray(series.get(item.from)?.winner?.names));
    if (link) { selected = { row, detail, ref: link.from }; break; }
  }
  expect(selected, 'В настоящем fixture есть турнир со связанной tree-сеткой и победителем').toBeTruthy();
  const { row, detail, ref } = selected;
  const path = '/' + row.lazy_url;
  const href = '#/tournament/' + encodeURIComponent(row.id);
  for (const prefix of ['/fixture.db', '/site-data/../fixture.db', '/site-data/%2e%2e/fixture.db', '/site-data/not-a-hash.json']) {
    expect((await request.post('/__fault__', { data: { prefix, status: 200, mode: 'nested-winner' } })).status()).toBe(400);
  }
  expect((await request.post('/__fault__', { data: { prefix: path, status: 200, mode: 'arbitrary-code' } })).status()).toBe(400);
  await fault(request, { prefix: path, status: 200, mode: 'nested-winner' });
  const failed = page.waitForResponse(response => new URL(response.url()).pathname === path);
  await page.locator(`#tournamentGrid a[href="${href}"]`).click();
  const malformedResponse = await failed;
  expect(malformedResponse.status()).toBe(200);
  expect(malformedResponse.headers()['content-type']).toContain('application/json');
  const expectedMalformed = structuredClone(detail);
  expectedMalformed.series.find(item => item.ref === ref).winner.names = 'не-массив';
  const malformed = await malformedResponse.json();
  expect(malformed, 'HTTP-сервер изменил ровно одно поле настоящего JSON').toEqual(expectedMalformed);
  const retry = page.locator('#tournamentLoad').getByRole('button', { name: 'Повторить загрузку', exact: true });
  await expect(retry).toBeVisible();
  await expect(page.locator('#tournamentContent')).not.toBeVisible();
  expect(safety.errors).toEqual([]);
  const recovered = page.waitForResponse(response => new URL(response.url()).pathname === path && response.status() === 200);
  await retry.click();
  const recoveredResponse = await recovered;
  expect(await recoveredResponse.json(), 'Retry заново получил неизменённый чанк').toEqual(detail);
  await expect(retry).toHaveCount(0);
  await expect(page.locator('#tournamentTitle')).toHaveText(row.name);
  await assertBracket(page, detail);
  await page.screenshot({ path: testInfo.outputPath('acme-recovered-tree.png') });
  await page.locator('#tournamentView > .back-link').click();
  await expect(page.locator('#tournamentGrid')).toBeVisible();
  await page.locator(`#tournamentGrid a[href="${href}"]`).click();
  await expect(page.locator('#tournamentTitle')).toHaveText(row.name);
  await assertBracket(page, detail);
  expect(safety.errors).toEqual([]);
  expect(safety.responses.filter(response => response.path === path)).toEqual([
    { path, status: 200 }, { path, status: 200 },
  ]);
  await testInfo.attach('nested-winner-http', {
    body: JSON.stringify({ tournament: row.name, path, mutatedSeries: ref, malformed,
      recovered: detail, browserResponses: safety.responses.filter(response => response.path === path) }, null, 2),
    contentType: 'application/json',
  });
});

async function inspectUnknown(row) {
  // Только чтение пиксельных границ/стилей/верхнего элемента, без изменения DOM или данных.
  return row.evaluate(element => {
    const label = element.querySelector('.mhr-score-unknown');
    const rect = box => ({ left: box.left, top: box.top, right: box.right, bottom: box.bottom,
      width: box.width, height: box.height });
    const clips = [{ left: 0, top: 0, right: innerWidth, bottom: innerHeight, name: 'viewport' }];
    for (let parent = label.parentElement; parent; parent = parent.parentElement) {
      const style = getComputedStyle(parent), box = parent.getBoundingClientRect();
      const clipX = /auto|scroll|hidden|clip/.test(style.overflowX);
      const clipY = /auto|scroll|hidden|clip/.test(style.overflowY);
      if (clipX || clipY) clips.push({ name: parent.id || parent.className,
        left: clipX ? box.left : -Infinity, right: clipX ? box.right : Infinity,
        top: clipY ? box.top : -Infinity, bottom: clipY ? box.bottom : Infinity });
    }
    const text = [], walker = document.createTreeWalker(label, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
      if (!walker.currentNode.textContent.trim()) continue;
      const range = document.createRange();
      range.selectNodeContents(walker.currentNode);
      for (const box of range.getClientRects()) {
        const points = [0.1, 0.5, 0.9].map(fraction => {
          const x = box.left + box.width * fraction, y = box.top + box.height / 2;
          const top = document.elementFromPoint(x, y);
          return { x, y, unobscured: Boolean(top && label.contains(top)),
            top: top ? top.tagName + '.' + top.className : null };
        });
        text.push({ text: walker.currentNode.textContent, ...rect(box),
          clippedBy: clips.filter(clip => box.left < clip.left - 1 || box.right > clip.right + 1
            || box.top < clip.top - 1 || box.bottom > clip.bottom + 1).map(clip => clip.name), points });
      }
    }
    const style = getComputedStyle(label.querySelector('small') || label);
    return { viewport: { width: innerWidth, height: innerHeight }, row: rect(element.getBoundingClientRect()),
      label: rect(label.getBoundingClientRect()), visibleText: label.innerText.replace(/\s+/g, ' ').trim(),
      fontSize: parseFloat(style.fontSize), color: style.color, opacity: style.opacity, text };
  });
}

test('Профиль: настоящий неизвестный счёт виден по-русски на desktop/390×844; известный 0:0 сохранён', async ({ page, request, safety }, testInfo) => {
  const fixtureResponse = await request.get('/browser-fixture.json');
  expect(fixtureResponse.status()).toBe(200);
  const fixture = await fixtureResponse.json();
  const cases = fixture.profile_score_cases;
  expect(cases.unknown.match.score_kind === 'unknown' || cases.unknown.match.score_for == null
    || cases.unknown.match.score_against == null).toBe(true);
  expect(cases.known_zero.match.score_for).toBe(0);
  expect(cases.known_zero.match.score_against).toBe(0);
  const evidence = { cases, views: [] };
  for (const [name, size] of Object.entries({ desktop: { width: 1440, height: 1000 }, mobile: { width: 390, height: 844 } })) {
    await page.setViewportSize(size);
    for (const kind of ['unknown', 'known_zero']) {
      const selected = cases[kind];
      // Переход между hash-маршрутами сам по себе не открывает новый документ.
      // Для проверки каждого HTTP payload начинаем с чистого документа, не сбрасываем кэш кодом.
      await page.goto('about:blank');
      const loaded = page.waitForResponse(response => new URL(response.url()).pathname === '/' + selected.lazy_url && response.status() === 200);
      await page.goto('/soccer.html#/player/' + encodeURIComponent(selected.player));
      const actual = await (await loaded).json();
      expect(actual.match_history[selected.history_index], 'Строка взята из настоящего HTTP payload, а не дополнена тестом').toEqual(selected.match);
      await expect(page.locator('#modalHeader h2')).toHaveText(selected.player);
      const rows = page.locator('#modalMatchesContainer .match-history-row');
      await expect(rows).toHaveCount(selected.history_count);
      const row = rows.nth(selected.history_index);
      await row.scrollIntoViewIfNeeded();
      if (kind === 'unknown') {
        const label = row.locator('.mhr-score-unknown');
        await expect(label).toBeVisible();
        await expect(label).toHaveAttribute('aria-label', 'Счёт голов неизвестен');
        await expect(row.locator('.mhr-score-num')).toHaveCount(0);
        await expect(row.locator('.mhr-score-box')).not.toContainText('null');
        const layout = await inspectUnknown(row);
        evidence.views.push({ name, layout });
        await testInfo.attach(`unknown-layout-${name}`, { body: JSON.stringify(layout, null, 2), contentType: 'application/json' });
        await page.screenshot({ path: testInfo.outputPath(`unknown-score-${name}.png`) });
        expect(layout.visibleText).toBe('Счёт голов неизвестен');
        expect(layout.fontSize, 'Подпись не мельче 12 CSS px').toBeGreaterThanOrEqual(12);
        expect(layout.text.length, 'Обе строки русского текста измерены').toBeGreaterThanOrEqual(2);
        for (const line of layout.text) {
          expect.soft(line.clippedBy, `${name}: текст «${line.text}» не обрезан`).toEqual([]);
          expect.soft(line.points.every(point => point.unobscured), `${name}: текст «${line.text}» не заслонён`).toBe(true);
        }
      } else {
        await expect(row.locator('.mhr-score-unknown')).toHaveCount(0);
        await expect(row.locator('.mhr-score-num')).toHaveText(['0', '0']);
        await expect(row.locator('.mhr-score-divider')).toHaveText(':');
      }
    }
  }
  expect(safety.errors).toEqual([]);
  await testInfo.attach('profile-score-http-fixture', { body: JSON.stringify(evidence, null, 2), contentType: 'application/json' });
});

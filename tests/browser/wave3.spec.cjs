// Независимый broken-leg: настоящий HTTP, неизменённый продукт и точный сохранённый протокол.
const { test, expect, fault } = require('./fixtures.cjs');

async function assertFullTournament(page, detail) {
  await expect(page.locator('#tournamentTitle')).toHaveText(detail.name);
  await expect(page.locator('#tournamentMatchCount')).toHaveText(`${detail.matches.length} матчей · полная выборка`);
  await page.locator('#tournamentTabs [data-tab="matches"]').click();
  const stages = page.locator('#tournamentStageGroups .stage-group');
  await expect(stages).toHaveCount(detail.stages.length);
  const matches = new Map(detail.matches.map(game => [game.ref, game]));
  for (const [index, stage] of detail.stages.entries()) {
    const group = stages.nth(index);
    await expect(group.locator('h4')).toHaveText(stage.name);
    const cards = group.locator('.match-card');
    await expect(cards).toHaveCount(stage.match_refs.length);
    const actual = await cards.evaluateAll(nodes => nodes.map(card => ({
      sides: [...card.querySelectorAll('.match-player strong')].map(node => node.textContent),
      score: card.querySelector('.match-stage b').textContent,
    })));
    expect(actual).toEqual(stage.match_refs.map(ref => {
      const game = matches.get(ref);
      return { sides: game.sides.map(side => side.join(' + ')),
        score: game.display_scores.map(value => value ?? '—').join(':') };
    }));
  }
  await page.locator('#tournamentTabs [data-tab="bracket"]').click();
  const groups = page.locator('#tournamentBracketContent .bracket-group');
  await expect(groups).toHaveCount(detail.brackets.length);
  const series = new Map(detail.series.map(row => [row.ref, row]));
  for (const [index, bracket] of detail.brackets.entries()) {
    const group = groups.nth(index);
    await expect(group.locator('h4')).toHaveText(bracket.name);
    const refs = bracket.rounds.flatMap(round => round.series);
    const cards = group.locator('.series-card');
    await expect(cards).toHaveCount(refs.length);
    expect(await cards.evaluateAll(nodes => nodes.map(node => node.dataset.seriesRef))).toEqual(refs);
    for (const [offset, ref] of refs.entries()) {
      const row = series.get(ref), card = cards.nth(offset);
      await expect(card.locator('.series-side strong')).toHaveText(row.sides.map(side => side.join(' + ')));
      await expect(card.locator('.series-side b')).toHaveText(row.wins.map(value => value == null ? '' : String(value)));
      await expect(card.locator('.leg-chip')).toHaveText(row.legs.map(leg => `${leg.index}. ${leg.scores.map(value => value ?? '—').join(':')}`));
    }
    if (bracket.mode === 'tree') {
      await expect(group.locator('.bracket-round')).toHaveCount(bracket.rounds.length);
      await expect(group.locator('.bracket-round > h5')).toHaveText(bracket.rounds.map(round => round.name));
      const links = bracket.links.map(link => {
        const from = series.get(link.from), to = series.get(link.to);
        return `${(from.winner?.names || from.sides[0]).join(' + ')} → ${to.sides[link.side].join(' + ')}`;
      }).join(' · ');
      await expect(group.locator('.bracket-connections')).toHaveText(links);
    }
  }
}

test('ACME broken leg: один повреждённый HTTP 200 → retry → полная сетка → настоящий protocol HTTP и кэш', async ({ page, request, safety }, testInfo) => {
  await page.goto('/acme-basketball.html#/tournaments');
  await expect(page.locator('#tournamentGrid .tournament-card').first()).toBeVisible();
  const html = await (await request.get('/acme-basketball.html')).text();
  const summary = JSON.parse(html.match(/<script>const ACME = ([\s\S]*?);<\/script>/)[1]);
  let selected;
  for (const descriptor of summary.archive.tournaments) {
    const response = await request.get('/' + descriptor.lazy_url);
    expect(response.status()).toBe(200);
    const detail = await response.json();
    const series = detail.series.at(-1), leg = series?.legs.at(-1);
    if (!leg || !detail.brackets.some(bracket => bracket.mode === 'tree' && bracket.links.length
      && bracket.rounds.some(round => round.series.includes(series.ref)))) continue;
    const match = detail.matches.find(game => game.ref === leg.ref);
    expect(match).toBeTruthy();
    const protocolResponse = await request.get('/' + match.lazy_url);
    expect(protocolResponse.status()).toBe(200);
    const protocol = await protocolResponse.json();
    expect(protocol.ref).toBe(leg.ref);
    expect(protocol.source_text.length, 'Настоящий исходник выбранной игры сохранён').toBeGreaterThan(0);
    selected = { descriptor, detail, series, leg, match, protocol };
    break;
  }
  expect(selected, 'Есть настоящая связанная сетка с последней игрой и сохранённым протоколом').toBeTruthy();
  const { descriptor, detail, series, leg, match, protocol } = selected;
  const path = '/' + descriptor.lazy_url, protocolPath = '/' + match.lazy_url;
  const href = '#/tournament/' + encodeURIComponent(descriptor.id);
  const unknown = 'нет-протокола-browser-broken-leg';
  expect(detail.match_refs).not.toContain(unknown);
  expect(protocolPath).not.toBe(path);
  for (const prefix of ['/fixture.db', '/site-data/../fixture.db', '/site-data/%2e%2e/fixture.db',
    '/site-data/not-a-hash.json', path + '/extra']) {
    expect((await request.post('/__fault__', { data: { prefix, status: 200, mode: 'broken-leg' } })).status()).toBe(400);
  }
  for (const extra of [{ status: 503 }, { body: '{}' }, { field: 'source_text' }, { code: 'arbitrary' }]) {
    expect((await request.post('/__fault__', { data: { prefix: path, status: 200, mode: 'broken-leg', ...extra } })).status()).toBe(400);
  }
  await fault(request, { prefix: path, status: 200, mode: 'broken-leg' });
  const failed = page.waitForResponse(response => new URL(response.url()).pathname === path);
  await page.locator(`#tournamentGrid a[href="${href}"]`).click();
  const malformedResponse = await failed;
  expect(malformedResponse.status()).toBe(200);
  expect(malformedResponse.headers()['content-type']).toContain('application/json');
  const malformed = await malformedResponse.json();
  const expected = structuredClone(detail);
  expected.series.at(-1).legs.at(-1).ref = unknown;
  expect(malformed, 'Настоящий JSON отличается ровно одной фиксированной мутацией').toEqual(expected);
  const restored = structuredClone(malformed);
  restored.series.at(-1).legs.at(-1).ref = leg.ref;
  expect(restored).toEqual(detail);
  const retry = page.locator('#tournamentLoad').getByRole('button', { name: 'Повторить загрузку', exact: true });
  await expect(retry).toBeVisible();
  await expect(page.locator('#tournamentContent')).not.toBeVisible();
  await expect(page.locator('#protocolModal')).not.toBeVisible();
  expect(safety.errors).toEqual([]);
  await page.screenshot({ path: testInfo.outputPath('broken-leg-retry.png') });
  const recovered = page.waitForResponse(response => new URL(response.url()).pathname === path && response.status() === 200);
  await retry.click();
  const recoveredBody = await (await recovered).json();
  expect(recoveredBody, 'Второй HTTP 200 возвращает весь неизменённый оригинал').toEqual(detail);
  await expect(retry).toHaveCount(0);
  await assertFullTournament(page, detail);
  await page.screenshot({ path: testInfo.outputPath('broken-leg-recovered-tree.png') });
  const selectedCard = page.locator('#tournamentBracketContent .series-card');
  const cardIndex = detail.brackets.flatMap(bracket => bracket.rounds.flatMap(round => round.series)).indexOf(series.ref);
  expect(cardIndex).toBeGreaterThanOrEqual(0);
  const exactChip = () => selectedCard.nth(cardIndex).locator('.leg-chip').last();
  await expect(exactChip()).toHaveText(`${leg.index}. ${leg.scores.map(value => value ?? '—').join(':')}`);
  expect(safety.responses.filter(response => response.path === protocolPath)).toEqual([]);
  const protocolLoaded = page.waitForResponse(response => new URL(response.url()).pathname === protocolPath && response.status() === 200);
  await exactChip().click();
  const protocolBody = await (await protocolLoaded).json();
  expect(protocolBody).toEqual(protocol);
  await expect(page.locator('#protocolModal')).toBeVisible();
  expect(await page.locator('#protocolBody .protocol-source pre').textContent()).toBe(protocol.source_text);
  await expect(page.locator('#protocolBody .protocol-score')).toHaveText(match.display_scores.map(value => value ?? '—').join(':'));
  await expect(page.locator('#protocolBody')).not.toContainText('Исходный текст для этого матча не сохранён');
  await page.screenshot({ path: testInfo.outputPath('broken-leg-actual-protocol.png') });
  await page.locator('[data-close="protocolModal"]').click();
  await expect(page.locator('#protocolModal')).not.toBeVisible();
  await page.locator('#tournamentView > .back-link').click();
  await expect(page.locator('#tournamentGrid')).toBeVisible();
  await page.locator(`#tournamentGrid a[href="${href}"]`).click();
  await assertFullTournament(page, detail);
  await exactChip().click();
  expect(await page.locator('#protocolBody .protocol-source pre').textContent()).toBe(protocol.source_text);
  expect(safety.responses.filter(response => response.path === path)).toEqual([{ path, status: 200 }, { path, status: 200 }]);
  expect(safety.responses.filter(response => response.path === protocolPath)).toEqual([{ path: protocolPath, status: 200 }]);
  expect(safety.errors).toEqual([]);
  await testInfo.attach('broken-leg-http', {
    body: JSON.stringify({ tournament: descriptor.name, path, series: series.ref, leg, malformed,
      recovered: recoveredBody, protocolPath, protocol: protocolBody,
      browserResponses: safety.responses.filter(response => [path, protocolPath].includes(response.path)) }, null, 2),
    contentType: 'application/json',
  });
});

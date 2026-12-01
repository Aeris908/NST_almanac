// Run after building acme-basketball.html: node tests/acme_navigation.cjs
const assert = require('node:assert/strict');
const { pathToFileURL } = require('node:url');
const { resolve } = require('node:path');
const { chromium } = require('playwright');

(async () => {
  const browser = await chromium.launch();
  try {
    const page = await browser.newPage({ viewport: { width: 390, height: 844 } });
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.route(/^https?:/, route => route.abort());
    const base = pathToFileURL(resolve('acme-basketball.html')).href;
    await page.goto(base);
    assert.deepEqual(errors, []);
    assert.deepEqual(await page.locator('[id]').evaluateAll(nodes => {
      const ids = nodes.map(node => node.id);
      return ids.filter((id, index) => ids.indexOf(id) !== index);
    }), []);
    const cup = await page.getByRole('link', { name: 'Two Bunnies, One Cup', exact: true }).first().getAttribute('href');
    const archive = await page.evaluate(() => ACME.archive);
    const tree = archive.tournaments.find(row => row.name === 'Two Bunnies, One Cup');
    await page.goto(base + cup + '?view=bracket');
    await page.getByRole('tab', { name: 'Плей-офф', selected: true }).waitFor();
    await page.waitForFunction(() => document.querySelectorAll('.bracket-edges path').length === 2);
    await page.getByRole('button', { name: 'Список серий', exact: true }).click();
    const expectedLegs = tree.brackets.flatMap(group => group.rounds.flatMap(round => round.series
      .flatMap(ref => archive.series.find(series => series.ref === ref).legs.map(leg => leg.ref))));
    assert.deepEqual(await page.locator('.series-list .leg-chip').evaluateAll(nodes => nodes.map(node => node.dataset.matchRef)), expectedLegs);
    const leg = page.locator('.series-list .leg-chip').first();
    const protocol = await leg.getAttribute('href');
    await leg.click();
    await page.locator('#protocolModal[open]').waitFor();
    assert.equal(new URL(page.url()).hash, protocol);
    await page.reload();
    await page.locator('#protocolModal[open]').waitFor();
    const ref = new URLSearchParams(protocol.split('?')[1]).get('match');
    const raw = await page.evaluate(ref => ACME.matches.find(row => row.ref === ref), ref);
    assert.ok((await page.locator('#protocolBody pre').textContent()).includes(raw.source_text));
    assert.equal(await page.locator('#protocolBody a[target=_blank]').first().getAttribute('href'), raw.links[0][1]);
    await page.keyboard.press('Escape');
    await page.waitForURL(base + cup + '?view=bracket');
    await page.getByRole('tab', { name: 'Игроки' }).click();
    await page.waitForURL(base + cup + '?view=players');
    await page.locator('#tournamentPlayersContent .player-card').first().waitFor();
    await page.goBack();
    await page.getByRole('tab', { name: 'Плей-офф', selected: true }).waitFor();

    const matchesTab = page.getByRole('tab', { name: 'Матчи' });
    const stage = page.getByRole('combobox', { name: 'Стадия', exact: true });
    const player = page.getByRole('combobox', { name: 'Игрок', exact: true });
    const format = page.getByRole('combobox', { name: 'Формат', exact: true });
    const division = page.getByRole('combobox', { name: 'Лига / группа', exact: true });
    const cards = page.locator('#tournamentStageGroups .match-card');
    const cupRows = await page.evaluate(refs => ACME.matches.filter(row => refs.includes(row.ref)), tree.match_refs);
    const selected = cupRows.find(row => row.format === '1x1');
    const nick = selected.sides[1][0];
    const expected = cupRows.filter(row => row.stage === selected.stage && row.format === selected.format && row.sides.flat().includes(nick));
    await matchesTab.click();
    await page.getByRole('tab', { name: 'Матчи', selected: true }).waitFor();
    assert.equal(await division.count(), 0);
    assert.ok(await stage.isVisible());
    await stage.selectOption(selected.stage);
    await player.selectOption(nick);
    await format.selectOption(selected.format);
    const filtered = page.url();
    const query = new URLSearchParams(new URL(filtered).hash.split('?')[1]);
    assert.equal(query.get('stage'), selected.stage);
    assert.equal(query.get('player'), nick);
    assert.equal(query.get('format'), selected.format);
    assert.deepEqual(await cards.locator('.protocol-button').evaluateAll(links => links.map(link =>
      new URLSearchParams(link.hash.split('?')[1]).get('match')).sort()), expected.map(row => row.ref).sort());
    assert.equal(await page.locator('#tournamentMatchCount').textContent(), `${expected.length} из ${cupRows.length} матчей`);
    assert.equal(await page.locator('#currentViewLink').getAttribute('href'), filtered);
    await page.evaluate(() => Object.defineProperty(navigator, 'clipboard', { configurable: true, value: {
      writeText: async url => { window.copiedView = url; }
    } }));
    await page.locator('#copyViewLink').click();
    assert.equal(await page.evaluate(() => window.copiedView), filtered);
    await page.reload();
    assert.equal(await player.inputValue(), nick);
    assert.equal(await cards.count(), expected.length);
    await cards.first().getByRole('link', { name: 'Протокол' }).click();
    await page.locator('#protocolModal[open]').waitFor();
    assert.equal(new URLSearchParams(new URL(page.url()).hash.split('?')[1]).get('player'), nick);
    await page.reload();
    await page.locator('#protocolModal[open]').waitFor();
    await page.goBack();
    await page.waitForURL(filtered);
    await page.locator('#protocolModal').waitFor({ state: 'hidden' });
    assert.equal(await cards.count(), expected.length);
    await cards.first().getByRole('link', { name: 'Протокол' }).click();
    await page.locator('#protocolModal[open]').waitFor();
    await page.keyboard.press('Escape');
    await page.waitForURL(filtered);
    await page.getByRole('tab', { name: 'Плей-офф' }).click();
    await page.getByRole('tab', { name: 'Плей-офф', selected: true }).waitFor();
    assert.equal(new URLSearchParams(new URL(page.url()).hash.split('?')[1]).get('player'), nick);
    await matchesTab.click();
    await page.waitForURL(filtered);
    const emptyNick = cupRows.flatMap(row => row.sides.flat()).find(name =>
      !cupRows.some(row => row.stage === selected.stage && row.format === selected.format && row.sides.flat().includes(name)));
    await player.selectOption(emptyNick);
    await page.getByText('Нет матчей по выбранным фильтрам.').waitFor();
    assert.equal(await cards.count(), 0);
    assert.equal(await page.locator('#tournamentMatchCount').textContent(), `0 из ${cupRows.length} матчей`);
    await page.locator('#tournamentMatches').getByRole('button', { name: 'Сбросить' }).click();
    await page.waitForURL(base + cup + '?view=matches');
    assert.equal(await cards.count(), cupRows.length);

    const withDivision = archive.tournaments.find(row => row.name === 'Tiny Toon/ACME All-Stars Season 10');
    const leagueRows = await page.evaluate(refs => ACME.matches.filter(row => refs.includes(row.ref)), withDivision.match_refs);
    const divisionValue = leagueRows.find(row => row.league).league;
    await page.goto(base + `#/tournament/${withDivision.id}?view=matches&league=${encodeURIComponent(divisionValue)}&player=unknown`);
    assert.equal(await division.inputValue(), divisionValue);
    assert.equal(await player.inputValue(), '');
    assert.equal(await cards.count(), leagueRows.filter(row => row.league === divisionValue).length);

    const league = archive.tournaments.find(row => row.name === 'ACME Season 4');
    await page.goto(base + `#/tournament/${league.id}?view=tables`);
    assert.equal(await page.locator('#tournamentTablesContent details').count(), league.standing_refs.length);
    await page.getByRole('tab', { name: 'Плей-офф' }).click();
    await page.locator('.series-list .leg-chip:visible').first().waitFor();
    assert.equal(await page.locator('.bracket-edges path').count(), 0);
    // A valid match ref from another tournament must not open here.
    await page.goto(base + `#/tournament/${league.id}?view=matches&match=${encodeURIComponent(ref)}`);
    await page.getByRole('tab', { name: 'Матчи', selected: true }).waitFor();
    assert.equal(await page.locator('#protocolModal[open]').count(), 0);
    await page.goto(base + '#/tournament/%');
    await page.locator('#tournamentHub:visible').waitFor();
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });

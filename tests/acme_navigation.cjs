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
    assert.equal(tree.brackets[0].mode, 'tree');
    await page.goto(base + cup + '?view=bracket');
    await page.getByRole('tab', { name: 'Плей-офф', selected: true }).waitFor();
    const paths = page.locator('.bracket-edges path');
    await paths.first().waitFor({ state: 'attached' });
    assert.equal(await paths.count(), tree.brackets[0].links.length);
    assert.ok(await paths.first().getAttribute('d'));
    const leg = page.locator('.bracket-board .leg-chip').first();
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
    await page.getByRole('button', { name: 'Список серий', exact: true }).click();
    assert.equal(await page.locator('.series-list .leg-chip').count(), await page.locator('.bracket-board .leg-chip').count());
    await page.getByRole('tab', { name: 'Игроки' }).click();
    await page.waitForURL(base + cup + '?view=players');
    await page.locator('#tournamentPlayersContent .player-card').first().waitFor();
    await page.goBack();
    await page.getByRole('tab', { name: 'Плей-офф', selected: true }).waitFor();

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

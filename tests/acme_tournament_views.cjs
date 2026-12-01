// Run with Playwright against the checked-in archive snapshot.
const assert = require('node:assert/strict');
const { pathToFileURL } = require('node:url');
const { resolve } = require('node:path');
const { chromium } = require('playwright');

(async () => {
  const browser = await chromium.launch();
  try {
    for (const width of [390, 1280]) {
      const page = await browser.newPage({ viewport: { width, height: 844 } });
      const errors = [];
      page.on('pageerror', error => errors.push(error.message));
      await page.route(/^https?:/, route => route.abort());
      const base = pathToFileURL(resolve('acme-basketball.html')).href;
      await page.goto(base);
      const cup = await page.getByRole('link', { name: 'Two Bunnies, One Cup', exact: true }).first().getAttribute('href');
      await page.goto(base + cup);
      const research = page.locator('#tournamentResearch');
      await research.getByRole('heading', { name: 'О турнире и его итогах' }).waitFor();
      const expected = await page.evaluate(() => ACME.research[location.hash.split('/').pop()]);
      assert.ok((await research.textContent()).includes(expected.summary_ru));
      assert.equal(await research.locator('.research-placements li').count(), expected.placements.length);
      assert.deepEqual(await research.locator('.research-citation').evaluateAll(nodes => nodes.map(node => node.href)),
        [...expected.summary_sources, ...expected.placements.flatMap(place => place.sources)].map(id => expected.sources[id].url));
      await research.getByText('Источники', { exact: true }).click();
      await research.locator('blockquote').first().waitFor();
      const incomplete = await page.evaluate(() => Object.keys(ACME.research).find(id => id.includes('season-6')));
      await page.goto(base + '#/tournament/' + incomplete);
      await research.getByText(/итоговые места не подтверждены/).waitFor();
      assert.equal(await research.locator('.research-placements').count(), 0);
      const address = base + cup + '?view=tables';
      await page.goto(address);
      const region = page.getByRole('region', { name: /Кросс-таблица/ });
      const table = region.getByRole('table', { name: /Кросс-таблица/ });
      await table.waitFor();
      await region.focus();
      assert.equal(await region.evaluate(node => node === document.activeElement), true);
      assert.ok(await region.evaluate(node => node.getBoundingClientRect().right <= innerWidth));
      assert.ok(await table.getByRole('rowheader').count());
      assert.ok(await table.getByRole('columnheader').count());
      assert.ok(await table.getByRole('cell', { name: 'Нет записи', exact: true }).count());
      assert.ok(await table.getByRole('cell', { name: 'Не применимо', exact: true }).count());
      const link = table.getByRole('link', { name: /Протокол/ }).first();
      const href = await link.getAttribute('href');
      const ref = new URLSearchParams(href.split('?')[1]).get('match');
      const texts = await table.locator(`[data-match-ref="${ref}"]`).allTextContents();
      assert.equal(texts.length, 2);
      assert.equal(texts[0].split(' · ')[0], texts[1].split(' · ')[0].split(':').reverse().join(':'));
      await link.click();
      await page.locator('#protocolModal[open]').waitFor();
      await page.reload();
      await page.locator('#protocolModal[open]').waitFor();
      await page.keyboard.press('Escape');
      await page.waitForURL(address);
      assert.deepEqual(errors, []);
      await page.close();
    }
    const page = await browser.newPage();
    await page.setContent('<main></main>');
    await page.addStyleTag({ path: 'tournament-views.css' });
    await page.addScriptTag({ path: 'tournament-views.js' });
    await page.evaluate(() => {
      const series = (ref, sides) => ({ ref, sides, wins: [1, 0], winner: { side: 0 }, complete: true,
        legs: [{ ref: `${ref}-1`, index: 1, scores: [10, 4] }, { ref: `${ref}-2`, index: 2, scores: [8, 7] }] });
      TournamentViews.renderBracket(document.querySelector('main'), [{ name: 'Cup', rounds: [
        { name: 'First', series: [series('q1', [['A'], ['B']]), series('q2', [['C'], ['D']])] },
        { name: 'Final', series: [series('f', [['A'], ['C']])] },
      ], edges: [{ from: 'q1', to: 'f', side: 0 }] }], { protocolLink: () => null,
        labels: { tree: 'Bracket', list: 'Series list', complete: 'Complete', aggregate: () => '' } });
    });
    const paths = page.locator('.bracket-edges path');
    await paths.first().waitFor({ state: 'attached' });
    assert.equal(await paths.count(), 1); // C also advances by name, but no edge was supplied.
    const toggle = page.getByRole('button', { name: 'Series list' });
    await toggle.click();
    assert.equal(await toggle.getAttribute('aria-pressed'), 'true');
    assert.equal(await page.locator('.series-list .leg-chip').count(), 6);
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });

// Run with Playwright/Chromium installed: node tests/acme_duels.cjs
const assert = require('node:assert/strict');
const { pathToFileURL } = require('node:url');
const { resolve } = require('node:path');
const { chromium } = require('playwright');

(async () => {
  const browser = await chromium.launch();
  try {
    for (const width of [390, 1440]) {
      const page = await browser.newPage({ viewport: { width, height: 900 } });
      page.setDefaultTimeout(5000);
      const errors = [];
      page.on('pageerror', error => errors.push(error.message));
      await page.route(/^https?:/, route => route.abort());
      const base = pathToFileURL(resolve('acme-basketball.html')).href;
      const profile = '#/player/Memori';
      await page.goto(base + profile);
      const link = page.locator('#playerDossier a').filter({ hasText: 'Сравнить с Blade' });
      await link.click();
      const hash = new URL(page.url()).hash;
      const expected = await page.evaluate(() => ACME.matches.filter(({ format, sides }) =>
        format === '1x1' && sides.every(side => side.length === 1) &&
        ['Memori', 'Blade'].every(name => sides.some(side => side[0] === name))));
      assert.ok(expected.length > 0);
      assert.ok(await page.evaluate(() => ACME.matches.some(m => m.format === '2x2' &&
        m.sides.some(s => s.includes('Memori')) && m.sides.some(s => s.includes('Blade')))));
      const cards = page.locator('#duelResult .match-card');
      const checkRefs = async () => assert.deepEqual(await cards.locator('[data-match-ref]').evaluateAll(nodes =>
        nodes.map(n => n.dataset.matchRef)), expected.map(m => m.ref));
      await checkRefs();
      await page.reload();
      await checkRefs();
      const metrics = () => page.locator('.duel-summary .dossier-metrics strong').allTextContents();
      const totals = (first, games) => {
        const wins = [0, 0, 0], points = [0, 0];
        for (const game of games) {
          const i = game.sides[0][0] === first ? 0 : 1;
          const scores = game.scores.map((score, side) => score +
            (game.scores[0] === game.scores[1] ? game.overtime_score?.[side] ?? 0 : 0));
          points[0] += scores[i];
          points[1] += scores[1 - i];
          wins[Math.sign(scores[1 - i] - scores[i]) + 1]++;
        }
        return [String(games.length), wins.join('–'), points.join(':'),
          `${games.filter(m => m.phase === 'overtime').length} / ${games.filter(m => m.technical).length}`];
      };
      assert.deepEqual(await metrics(), totals('Memori', expected));
      assert.equal(await page.locator('#currentViewLink').getAttribute('href'), base + hash);
      const first = cards.first();
      assert.equal(await first.locator('.match-source').getAttribute('href'), expected[0].links[0][1]);
      const protocol = await first.locator('.protocol-button').getAttribute('href');
      await first.locator('.protocol-button').click();
      await page.locator('#protocolModal[open]').waitFor();
      await page.reload();
      await page.locator('#protocolModal[open]').waitFor();
      assert.equal(new URL(page.url()).hash, protocol);
      await page.keyboard.press('Escape');
      await page.waitForURL(base + hash);
      await checkRefs();
      await page.goto(base + profile);
      await link.click();
      await page.goBack();
      await page.waitForURL(base + profile);
      await page.locator('#playerDossier select').selectOption('2x2');
      const formats = await page.locator('#playerDossier .match-card .format-badge').allTextContents();
      assert.ok(formats.length > 0 && formats.every(format => format === '2×2'));
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      await page.goto(base + hash);
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      await page.locator('#duelSecond').selectOption('Memori');
      await page.getByText('Выберите два разных ника.', { exact: true }).waitFor();
      assert.equal(await cards.count(), 0);
      const duel = (p1, p2, match) => base + '#/h2h?' + new URLSearchParams({ p1, p2, ...(match && { match }) });
      await page.goto(duel('Blade', 'Memori'));
      assert.deepEqual(await metrics(), totals('Blade', expected));
      const mixed = await page.evaluate(() => ACME.matches.filter(m => m.format === '1x1' &&
        m.sides.some(s => s[0] === 'ucdo153b') && m.sides.some(s => s[0] === 'Devil_K17')));
      await page.goto(duel('ucdo153b', 'Devil_K17'));
      assert.deepEqual(await metrics(), totals('ucdo153b', mixed));
      assert.ok(await cards.getByText('ТП', { exact: true }).count() > 0);
      assert.ok(await cards.getByText('ОТ', { exact: true }).count() > 0);
      await page.goto(duel('Ucdo153b', 'Devil_K17', mixed[0].ref));
      assert.ok(await cards.count() > 0);
      assert.equal(await cards.locator(`[data-match-ref="${mixed[0].ref}"]`).count(), 0);
      assert.equal(await page.locator('#protocolModal[open]').count(), 0);
      await page.goto(duel('Ucdo153b', 'ucdo153b'));
      await page.getByText('В архиве нет очных матчей 1×1 для этой пары.', { exact: true }).waitFor();
      assert.deepEqual(errors, []);
      await page.close();
      console.log(`ACME dossier and duels passed at ${width}px (${expected.length} Memori–Blade meetings)`);
    }
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });

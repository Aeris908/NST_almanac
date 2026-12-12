// Run with Playwright/Chromium installed: node tests/acme_career.cjs
const assert = require('node:assert/strict');
const { pathToFileURL } = require('node:url');
const { resolve } = require('node:path');
const { chromium } = require('playwright');

(async () => {
  const browser = await chromium.launch();
  try {
    for (const width of [390, 1440]) {
      const page = await browser.newPage({ viewport: { width, height: 900 } });
      page.setDefaultTimeout(20000);
      const errors = [];
      page.on('pageerror', error => errors.push(error.message));
      await page.route(/^https?:/, route => route.abort());
      const url = file => pathToFileURL(resolve(file)).href;
      await page.goto(url('soccer.html'), { waitUntil: 'domcontentloaded' });
      await page.locator('.nav-btn').filter({ hasText: 'Зал славы' }).click();
      await page.locator('#tab-clutch').getByText(/ОФИЦИАЛЬНЫЙ МЕДАЛЬНЫЙ ЗАЧЁТ/).waitFor();
      await page.locator('.nav-btn').filter({ hasText: 'Рейтинг' }).evaluate(el => el.click());
      const base = url('acme-basketball.html');
      await page.goto(base);
      await page.locator('.nav-btn[href="#/tables"]').click();
      await page.locator('#leadersTitle:visible').waitFor();
      const rows = page.locator('#leadersBody tr');
      const names = () => rows.locator('a').allTextContents();
      assert.deepEqual(await names(), await page.evaluate(() => ACME.leaders.map(r => r.player)));
      const expected = await page.evaluate(() => [...ACME.leaders].sort((a, b) => a.matches - b.matches).map(r => r.player));
      const sort = page.locator('button[data-career-sort="matches"]');
      await sort.click();
      assert.equal(await sort.locator('..').getAttribute('aria-sort'), 'descending');
      await sort.click();
      assert.equal(await sort.locator('..').getAttribute('aria-sort'), 'ascending');
      assert.deepEqual(await names(), expected);
      const share = page.url();
      assert.equal(await page.locator('#currentViewLink').evaluate(a => a.href), share);
      await page.reload();
      assert.deepEqual(await names(), expected);
      await rows.first().locator('a').click();
      await page.locator('#playerView:visible').waitFor();
      await page.goBack();
      await page.waitForURL(share);
      assert.deepEqual(await names(), expected);
      await page.locator('.nav-btn[href="#/hof"]').click();
      await page.locator('#hofTitle:visible').waitFor();
      const honors = page.locator('#hofBody tr');
      assert.ok(await honors.count() > 0);
      const cup = honors.filter({ hasText: 'ACME Cup Season 1' });
      assert.equal(await cup.count(), 2);
      assert.deepEqual(await cup.locator('td:nth-child(3) a').allTextContents(), ['Blade', 'Palka Palych']);
      assert.deepEqual(await cup.locator('td:nth-child(2)').allTextContents(), ['1', '2']);
      assert.equal(await honors.filter({ hasText: 'Season 10' }).count(), 0);
      assert.equal(await honors.filter({ hasText: 'Tiny Toon/ACME All-Stars Season 4' }).count() +
        await honors.filter({ hasText: /^ACME Season 4/ }).count(), 3);
      assert.equal(await cup.first().locator('.honor-source').getAttribute('href'), 'https://vk.com/topic-66162180_40171359?offset=0#post19689');
      const protocol = await cup.first().locator('.honor-protocol').getAttribute('href');
      await cup.first().locator('.honor-protocol').click();
      await page.waitForURL(base + protocol);
      await page.locator('#protocolModal[open]').waitFor();
      await page.goBack();
      await page.waitForURL(base + '#/hof');
      await page.reload();
      await page.locator('#hofTitle:visible').waitFor();
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      assert.deepEqual(errors, []);
      console.log(`ACME career and honors passed at ${width}px (${expected.length} nicks, ${await honors.count()} results)`);
      await page.close();
    }
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });

// Run from the repo root after building both pages.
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
    const url = file => pathToFileURL(resolve(file)).href;
    const style = (selector, property) => page.locator(selector).evaluate((el, key) => getComputedStyle(el)[key], property);
    await page.goto(url('soccer.html'), { waitUntil: 'domcontentloaded' });
    const sharedLinks = page.locator('.header-meta-stats a');
    const soccerLinks = await sharedLinks.evaluateAll(links => links.map(a => a.getAttribute('href')));
    const base = url('acme-basketball.html');
    await page.goto(base);
    assert.equal(await style('body > header', 'position'), 'sticky');
    assert.notEqual(await style('.nav-btn.active', 'backgroundColor'), await style('.nav-btn:not(.active) >> nth=0', 'backgroundColor'));
    const basketballLinks = await sharedLinks.evaluateAll(links => links.map(a => a.getAttribute('href')));
    for (const href of soccerLinks.filter(href => href && ['index.html', 'quotes.html', 'players.html', 'wiki/index.html'].includes(href))) {
      assert.ok(basketballLinks.includes(href), `Missing common sports link: ${href}`);
    }
    assert.ok(await page.locator('#featuredSource').isVisible());
    assert.ok(await page.locator('header a[href="soccer.html"]').isVisible());
    await page.locator('.skip-link').focus();
    await page.keyboard.press('Enter');
    assert.equal(await page.locator(':focus').getAttribute('id'), 'mainContent');
    await page.locator('.nav-btn[href="#/players"]').click();
    await page.locator('#players:visible').waitFor();
    assert.ok(await page.locator('#tournamentHub').isHidden());
    await page.keyboard.press('/');
    assert.equal(await page.locator(':focus').getAttribute('id'), 'playerSearch');
    const name = await page.locator('#playersGrid .player-card a[href^="#/player/"]').first().evaluate(a => decodeURIComponent(a.hash.split('/').pop()));
    await page.locator('#playerSearch').fill(name);
    await page.waitForURL(/#\/players\?search=/);
    const filtered = page.url();
    assert.equal(await page.locator('#currentViewLink').evaluate(a => a.href), filtered);
    await page.reload();
    assert.equal(await page.locator('#playerSearch').inputValue(), name);
    await page.locator('#playersGrid a[href^="#/player/"]').first().click();
    await page.locator('#playerView:visible').waitFor();
    await page.goBack();
    await page.locator('#players:visible').waitFor();
    assert.equal(await page.locator('#playerSearch').inputValue(), name);
    await page.goto(base + '#standings');
    await page.locator('#standings:visible').waitFor();
    assert.ok(await page.locator('#players').isHidden());
    await page.goto(base + '#/matches?search=not-an-acme-match');
    await page.locator('#emptyState:visible').waitFor();
    await page.locator('#resetFilters').click();
    await page.waitForURL(base + '#/matches');
    assert.equal(await page.locator('#matchFeed .match-card').count(), await page.evaluate(() => ACME.matches.length));
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });

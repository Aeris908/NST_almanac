// Сбой отдаёт scratch HTTP-сервер, а не подмена fetch/DOM/ответа через route.fulfill.
const { test, expect, fault } = require('./fixtures.cjs');

for (const status of [503, 200]) {
  for (const kind of ['index', 'tournament', 'dossier', 'protocol']) {
    test(`ACME ${kind}: ${status === 503 ? 'HTTP 503' : 'HTTP 200 с {}'} → retry`, async ({ page, request }) => {
      await page.goto('/acme-basketball.html#/tournaments');
      await expect(page.locator('#tournamentGrid .tournament-card').first()).toBeVisible();
      const summary = await page.evaluate(() => ACME);
      let url, host, ready, action;
      if (kind === 'index') {
        url = summary.match_index.lazy_url;
        host = page.locator('#matchFeed');
        ready = host.locator('.match-card').first();
        action = () => page.locator('#archive').scrollIntoViewIfNeeded();
      } else if (kind === 'tournament') {
        const row = summary.archive.tournaments[0];
        url = row.lazy_url;
        host = page.locator('#tournamentLoad');
        ready = page.locator('#tournamentRecent .match-card').first();
        action = () => page.locator('#tournamentGrid a').filter({ hasText: row.name }).click();
      } else if (kind === 'dossier') {
        const link = page.locator('#playersGrid a[href^="#/player/"]').first();
        const name = decodeURIComponent((await link.getAttribute('href')).slice('#/player/'.length));
        url = summary.archive.players.find(row => row.player === name).lazy_url;
        host = page.locator('#playerDossier');
        ready = host.locator('.match-card').first();
        action = () => link.click();
      } else {
        const row = summary.archive.tournaments[0];
        const response = await request.get('/' + row.lazy_url);
        const detail = await response.json();
        await page.locator('#tournamentGrid a').filter({ hasText: row.name }).click();
        await expect(page.locator('#tournamentRecent .match-card').first()).toBeVisible();
        const ref = detail.match_refs[0];
        url = detail.matches.find(game => game.ref === ref).lazy_url;
        host = page.locator('#protocolBody');
        ready = host.locator('.protocol-source pre');
        action = () => page.locator('#tournamentRecent .protocol-button').first().click();
      }
      await fault(request, { prefix: '/' + url, status, ...(status === 200 ? { body: '{}' } : {}) });
      const failed = page.waitForResponse(response => response.url().endsWith('/' + url) && response.status() === status);
      await action();
      await failed;
      const retry = host.getByRole('button', { name: 'Повторить загрузку', exact: true });
      await expect(retry).toBeVisible();
      await expect(ready).not.toBeVisible();
      const recovered = page.waitForResponse(response => response.url().endsWith('/' + url) && response.ok());
      await retry.click();
      await recovered;
      await expect(ready).toBeVisible();
      await expect(retry).toHaveCount(0);
    });
  }
}

// Новые разделы собираются штатными генераторами из того же fixture-среза.
const { test, expect, fault } = require('./fixtures.cjs');

async function playerURL(request) {
  const response = await request.get('/browser-fixture.json');
  expect(response.ok()).toBe(true);
  const fixture = await response.json();
  const pair = Object.entries(fixture.player_pages).find(([slug]) => slug.toLowerCase() === 'ectopower');
  expect(pair, 'Постоянная страница ectoPower существует в реальном fixture').toBeTruthy();
  return '/' + pair[1];
}

test('Поиск: ленивый HTTP-индекс, фильтр и переход к игроку', async ({ page, safety }) => {
  await page.goto('/search.html');
  await expect(page.locator('#searchQuery')).toBeVisible();
  expect(safety.responses.filter(row => row.path.startsWith('/site-data/search-'))).toHaveLength(0);
  await page.locator('#searchQuery').fill('ectoPower');
  const loaded = page.waitForResponse(response => /\/site-data\/search-/.test(response.url()) && response.ok());
  await page.getByRole('button', { name: 'Найти', exact: true }).click();
  await loaded;
  await expect(page.locator('#searchStatus')).toContainText('Найдено:');
  await page.locator('#searchKind').selectOption('player');
  await expect(page).toHaveURL(/type=player/);
  const link = page.locator('#searchResults [data-kind="player"] h3 a').filter({ hasText: /^ectoPower$/ });
  await expect(link).toBeVisible();
  await page.reload();
  await expect(link).toBeVisible();
  await link.click();
  await expect(page).toHaveURL(/\/player\/[^/]+\.html$/);
  await expect(page.locator('#player-title')).toHaveText('ectoPower');
});

test('Поиск известных соперников открывает их личную встречу', async ({ page }) => {
  await page.goto('/search.html?q=Memori+Kunio');
  await page.locator('#searchResults [data-kind=comparison] a').click();
  await expect(page).toHaveURL(/soccer\.html#\/h2h\?p1=Memori&p2=Kunio$/);
  await expect(page.locator('#h2hSelectP1')).toHaveValue('Memori');
  await expect(page.locator('#h2hSelectP2')).toHaveValue('Kunio');
});

test('Поиск: реальный HTTP 503 индекса и успешный retry', async ({ page, request }) => {
  await fault(request, { prefix: '/site-data/search-' });
  const failed = page.waitForResponse(response => /\/site-data\/search-/.test(response.url()) && response.status() === 503);
  await page.goto('/search.html?q=ectoPower&type=player');
  const response = await failed;
  await expect(page.locator('#searchError')).toBeVisible();
  await expect(page.locator('#searchResults li')).toHaveCount(0);
  const recovered = page.waitForResponse(row => row.url() === response.url() && row.ok());
  await page.locator('#searchRetry').click();
  await recovered;
  await expect(page.locator('#searchError')).not.toBeVisible();
  await expect(page.locator('#searchResults h3 a').first()).toHaveText('ectoPower');
});

test('Постоянная страница игрока: карьера, источники и футбольный профиль', async ({ page, request }) => {
  const response = await page.goto(await playerURL(request));
  expect(response.ok()).toBe(true);
  await expect(page.locator('#player-title')).toHaveText('ectoPower');
  await expect(page.locator('.career-entry').first()).toBeVisible();
  await page.locator('.career-entry details summary').first().click();
  await expect(page.locator('.career-entry details[open] .source-identifiers')).toBeVisible();
  await page.getByRole('link', { name: 'Футбольный профиль', exact: true }).click();
  await expect(page.locator('#modalHeader h2')).toHaveText('ectoPower');
  await expect(page.locator('#modalBody .match-history-row').first()).toBeVisible();
});

test.describe('Хронология без JavaScript', () => {
  test.use({ javaScriptEnabled: false, viewport: { width: 390, height: 844 } });

  test('Хронология: явные даты, неизвестные годы и раскрытие provenance', async ({ page }) => {
    const response = await page.goto('/timeline.html');
    expect(response.ok()).toBe(true);
    await expect(page.locator('#timeline-title')).toHaveText('Хронология архива');
    const first = page.locator('.dated-timeline .event-card').first();
    await expect(first.locator('time').first()).toHaveAttribute('datetime', /^\d{4}(?:-\d{2}-\d{2})?$/);
    const id = await first.getAttribute('id');
    await page.goto('/timeline.html#' + id);
    await expect(page.locator(':target')).toHaveAttribute('id', id);
    await first.locator('h3 a').click();
    await expect(page).toHaveURL(new RegExp('/site-data/timeline-[0-9]{4}\\.html#' + id + '$'));
    const detail = page.locator('#' + id);
    await detail.locator('summary').click();
    await expect(detail.locator('details[open]')).toContainText('Запись контейнера:');
    const canonical = 'https://almanac.nekketsu.site' + new URL(page.url()).pathname;
    await expect(page.locator('link[rel="canonical"]')).toHaveAttribute('href', canonical);
    await expect(page.locator('meta[property="og:url"]')).toHaveAttribute('content', canonical);
    await detail.getByRole('link', { name: 'Постоянная ссылка на событие' }).click();
    await expect(page.locator(':target')).toHaveAttribute('id', id);
    await expect(page).toHaveURL(url => url.pathname === '/timeline.html' && url.hash === '#' + id);
    await page.locator('.year-nav a[href="#undated"]').click();
    await expect(page).toHaveURL(/#undated$/);
    await expect(page.locator('.undated-section .event-card').first()).toContainText('Год неизвестен');
    await expect(page.locator('.undated-section time')).toHaveCount(0);
    const undated = page.locator('.undated-section .event-card').first();
    const undatedId = await undated.getAttribute('id');
    await undated.locator('h3 a').click();
    await expect(page).toHaveURL(url => url.pathname === '/site-data/timeline-undated.html' && url.hash === '#' + undatedId);
    await expect(page.locator(':target')).toHaveAttribute('id', undatedId);
  });
});

for (const section of ['search', 'player', 'timeline']) {
  test(`Мобильный smoke 390×844: ${section}`, async ({ page, request }, testInfo) => {
    await page.setViewportSize({ width: 390, height: 844 });
    const url = section === 'player' ? await playerURL(request)
      : section === 'search' ? '/search.html?q=ectoPower&type=player' : '/timeline.html';
    const response = await page.goto(url);
    expect(response.ok()).toBe(true);
    await expect(page.locator('h1')).toBeVisible();
    if (section === 'search') await expect(page.locator('#searchResults h3 a').first()).toBeVisible();
    const widths = await page.evaluate(() => ({ viewport: innerWidth, content: document.documentElement.scrollWidth }));
    expect(widths.content, 'Нет общего горизонтального переполнения').toBeLessThanOrEqual(widths.viewport + 1);
    await page.screenshot({ path: testInfo.outputPath(`mobile-${section}.png`), fullPage: false });
  });
}

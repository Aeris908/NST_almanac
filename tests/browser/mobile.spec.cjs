// На телефоне первые результаты доступны без прокрутки страницы.
const { test, expect } = require('./fixtures.cjs');

for (const width of [320, 390]) {
  test('Мобильная навигация, рейтинг и каталог при ширине ' + width, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    await page.goto('/soccer.html');
    const first = page.locator('#tableBody tr').first();
    await expect(first).toBeInViewport();
    await expect(page.locator('.nav-btn').first()).toBeInViewport({ ratio: 1 });
    await expect(first.locator('td:visible')).toHaveCount(4);
    await expect(page.locator('#cardsGrid .clean-card')).toHaveCount(0);
    await page.locator('#fullRating').check();
    await expect(first.locator('td').nth(4)).toBeVisible();
    await page.locator('#fullRating').uncheck();
    await page.locator('.nav-btn').filter({ hasText: 'Игроки' }).click();
    await expect(page.locator('#cardsGrid .clean-card').first()).toBeVisible();
    await page.locator('.nst-more summary').click();
    await expect(page.locator('.nst-more[open]')).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(page.locator('.nst-more[open]')).toHaveCount(0);
    await page.goto('/players.html');
    await expect(page.locator('.pcard').first()).toBeInViewport();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(width);
  });
}

test('Каталог ищет во всех карточках, восстанавливает вид и открывает досье', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 844 });
  await page.goto('/players.html');
  const cards = page.locator('#playersGrid .pcard');
  await expect(cards).toHaveCount(12);
  await page.locator('#morePlayers').click();
  await expect(cards).toHaveCount(24);
  await expect(cards.nth(12)).toBeFocused();
  await page.locator('[data-layout=list]').click();
  const rows = page.locator('.player-row');
  expect(await rows.count()).toBeGreaterThan(24);
  const last = await rows.last().getAttribute('data-nick');
  await page.locator('[data-layout=cards]').click();
  await page.locator('#playerSearch').fill(last);
  await expect(cards.filter({ hasText: last }).first()).toBeVisible();
  await page.locator('#playerSearchReset').click();
  await expect(cards).toHaveCount(12);
  await page.locator('[data-layout=list]').click();
  await page.reload();
  await expect(rows.first()).toBeVisible();
  await page.locator('#playerSort').selectOption('elo');
  const ratings = await rows.locator('span:last-child').allTextContents();
  const values = ratings.map(value => parseInt(value, 10) || 0);
  expect(values).toEqual([...values].sort((a, b) => b - a));
  await rows.first().press('Enter');
  await expect(page.locator('#dossierTitle')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(rows.first()).toBeFocused();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(320);
});

test('Личные встречи загружаются отдельно, допускают повтор и сохраняют пару', async ({ page, request }) => {
  const { fault } = require('./fixtures.cjs');
  await page.setViewportSize({ width: 320, height: 844 });
  const chunks = [];
  page.on('request', r => { if (r.url().includes('/site-data/')) chunks.push(r.url()); });
  await page.goto('/soccer.html');
  expect(chunks).toHaveLength(0);
  await fault(request, {status: 200, body: '{}'});
  await page.locator('.nav-btn').filter({ hasText: 'Личные встречи' }).click();
  const result = page.locator('#h2hComparisonResult');
  await result.getByText('Повторить загрузку').click();
  await expect(result.locator('.duel-score-large')).toBeVisible();
  expect(chunks).toHaveLength(2);
  expect(chunks[0]).toBe(chunks[1]);
  await page.locator('#h2hSelectP1').selectOption('ectoPower');
  await page.locator('#h2hSelectP2').selectOption('PacnyTHuK');
  await expect(page).toHaveURL(/#\/h2h\?p1=ectoPower&p2=PacnyTHuK$/);
  const score = await result.locator('.duel-score-large').innerText();
  await page.reload();
  await expect(page.locator('.nav-btn.active')).toBeInViewport({ ratio: 0.99 });
  await expect(page.locator('#h2hSelectP1')).toHaveValue('ectoPower');
  await expect(page.locator('#h2hSelectP2')).toHaveValue('PacnyTHuK');
  await expect(result.locator('.duel-score-large')).toHaveText(score);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(320);
});

test('Зал славы загружается по запросу и повторно открывается без сети', async ({page, request}) => {
  const {fault} = require('./fixtures.cjs');
  const chunks = [];
  page.on('request', r => { if (r.url().includes('/site-data/')) chunks.push(r.url()); });
  await page.goto('/soccer.html');
  await expect(page.locator('#tableBody tr').first()).toBeVisible();
  expect(chunks).toHaveLength(0);
  await fault(request, {status:200, body:'{}'});
  const hall = page.locator('#tab-clutch');
  const tab = page.locator('.nav-btn').filter({hasText:'Зал славы'});
  await tab.click();
  await hall.getByText('Повторить загрузку').click();
  await expect(hall).toContainText('ЗАЛ СЛАВЫ РЕКОРДОВ');
  await expect(hall.locator('[data-profile-name]').first()).toBeVisible();
  expect(chunks).toHaveLength(2);
  await page.locator('.nav-btn').first().click();
  await tab.click();
  await expect(hall).toBeVisible();
  expect(chunks).toHaveLength(2);
  await page.reload();
  await expect(hall).toContainText('ЗАЛ СЛАВЫ РЕКОРДОВ');
});

test('Редактор и его стили загружаются только при одном edit=1', async ({page}) => {
  const assets = [];
  page.on('request', r => {
    const path = new URL(r.url()).pathname;
    if (path === '/editor.js' || path === '/editor.css') assets.push(path);
  });
  for (const suffix of ['', '?edit=0', '?edit=1&edit=1']) {
    await page.goto('/soccer.html' + suffix);
    await expect(page.locator('#tableBody tr').first()).toBeVisible();
    expect(assets).toHaveLength(0);
  }
  await page.goto('/soccer.html?edit=1');
  await expect(page.locator('.nst-edit-bar')).toBeVisible();
  expect(assets.sort()).toEqual(['/editor.css','/editor.js']);
});

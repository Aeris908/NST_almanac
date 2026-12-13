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

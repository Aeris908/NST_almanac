// Селекторы взяты из шаблонов soccer/acme и настоящих обработчиков маршрутов.
const { test, expect, fault } = require('./fixtures.cjs');

test('Рейтинг → игрок → сезон → плей-офф → личные встречи', async ({ page }) => {
  await page.goto('/soccer.html#/leaderboard');
  await expect(page.locator('#tab-leaderboard')).toBeVisible();
  const player = page.locator('#tab-leaderboard [data-profile-name]').first();
  const name = await player.getAttribute('data-profile-name');
  const returnUrl = page.url();
  await player.click();
  await expect(page).toHaveURL(url => url.hash === `#/player/${encodeURIComponent(name)}`);
  await expect(page.locator('#playerModal')).toBeVisible();
  await expect(page.locator('#modalHeader h2')).toHaveText(name);
  await expect(page.locator('#modalBody .match-history-row').first()).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.locator('#playerModal')).not.toBeVisible();
  await expect(page).toHaveURL(returnUrl);

  await page.locator('button.nav-btn[onclick="switchTab(\'seasons\')"]').click();
  await page.locator('#seasonsBar button[onclick="selectSeason(\'8\')"]').click();
  await expect(page.locator('#seasonDetails .h2h-match-item').first()).toBeVisible();
  await expect(page).toHaveURL(/#\/season\/8/);
  await page.locator('#seasonDetails button[onclick="switchSeasonSubTab(\'playoff\')"]').click();
  await expect(page.locator('#seasonDetails .bracket-match-card').first()).toBeVisible();
  await expect(page).toHaveURL(/view=playoff/);
  // Глубокая ссылка должна восстановить выбранный подраздел после перезагрузки.
  await page.reload();
  await expect(page.locator('#seasonDetails .bracket-match-card').first()).toBeVisible();

  await page.locator('button.nav-btn[onclick="switchTab(\'h2h\')"]').click();
  await expect(page.locator('#h2hList')).not.toContainText('Загружаем протоколы');
  await expect(page.locator('#h2hSelectP1 option[value="ectoPower"]')).toBeAttached();
  await page.locator('#h2hSelectP1').selectOption('ectoPower');
  await page.locator('#h2hSelectP2').selectOption('PacnyTHuK');
  await expect(page.locator('#h2hComparisonResult')).toContainText('ectoPower');
  await expect(page.locator('#h2hComparisonResult')).toContainText('PacnyTHuK');
  await expect(page.locator('#h2hComparisonResult')).toContainText('ИСТОРИЯ ОЧНЫХ МАТЧЕЙ');
});

test('ACME: турнир, результаты, плей-офф, игрок и исходный протокол', async ({ page }) => {
  await page.goto('/acme-basketball.html#/tournaments');
  const tournament = page.locator('#tournamentGrid a[href^="#/tournament/"]').first();
  const title = await tournament.textContent();
  await tournament.click();
  await expect(page.locator('#tournamentTitle')).toHaveText(title);
  await page.locator('#tournamentTabs [data-tab="matches"]').click();
  await expect(page.locator('#tournamentStageGroups .match-card').first()).toBeVisible();
  await page.locator('#tournamentTabs [data-tab="bracket"]').click();
  await expect(page.locator('[data-panel="bracket"]')).toBeVisible();
  await expect(page.locator('#tournamentBracketContent')).not.toBeEmpty();
  await expect(page.locator('#tournamentBracketContent .bracket-round .series-card').first()).toBeVisible();
  await page.locator('#tournamentTabs [data-tab="players"]').click();
  const player = page.locator('#tournamentPlayers a[href^="#/player/"]').first();
  const name = await player.textContent();
  await player.click();
  await expect(page.locator('#playerTitle')).toHaveText(name);
  await expect(page.locator('#playerDossier .match-card').first()).toBeVisible();
  await page.locator('#playerDossier button').filter({ hasText: 'Протокол' }).first().click();
  await expect(page.locator('#protocolModal')).toBeVisible();
  await expect(page.locator('#protocolModal')).toContainText('Сохранённый фрагмент источника');
  await expect(page.locator('#protocolModal .protocol-source pre')).not.toBeEmpty();
  await expect(page.locator('#protocolModal a[target="_blank"]').first()).toHaveAttribute('href', /^https:\/\/vk\.(ru|com)\//);
});

test('Сбой чанка: понятный отказ и успешная повторная загрузка', async ({ page, request }) => {
  await page.goto('/soccer.html#/leaderboard');
  await expect(page.locator('#tab-leaderboard [data-profile-name]').first()).toBeVisible();
  await fault(request);
  const failed = page.waitForResponse(response => response.url().includes('/site-data/') && response.status() === 503);
  await page.locator('#tab-leaderboard [data-profile-name]').first().click();
  const failedResponse = await failed;
  await expect(page.locator('#modalBody [role="status"]')).toContainText('Протоколы не загрузились');
  await expect(page.locator('#modalBody .match-history-row')).toHaveCount(0);
  await expect(page.locator('#modalBody button')).toHaveText('Повторить загрузку');
  const recovered = page.waitForResponse(response => response.url() === failedResponse.url() && response.status() === 200);
  await page.getByRole('button', { name: 'Повторить загрузку', exact: true }).click();
  await recovered;
  await expect(page.locator('#modalBody .match-history-row').first()).toBeVisible();
  await expect(page.locator('#modalBody [role="status"]')).toHaveCount(0);
});

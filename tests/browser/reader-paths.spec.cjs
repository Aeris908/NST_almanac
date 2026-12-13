const {test, expect} = require('./fixtures.cjs');

// Отдельная временная сборка из носителей, не данные редактора.
for (const width of [390, 1440]) {
  test('Поиск → лига → Назад, номер сезона и кубок: ' + width, async ({page}) => {
    await page.setViewportSize({width, height: 844});
    const results = page.locator('#searchResults [data-kind="tournament"] a');
    for (const q of ['Season 9', 'Сезон 9']) {
      await page.goto('/search.html?' + new URLSearchParams({q, type:'tournament'}));
      await expect(results).toHaveCount(5);
      const urls = await results.evaluateAll(links => links.map(link => link.getAttribute('href')));
      expect(new Set(urls).size).toBe(5);
      expect(urls.filter(url => url.includes('&league='))).toHaveLength(4);
      expect(urls.some(url => url.startsWith('acme-basketball.html#/tournament/'))).toBeTruthy();
    }
    const original = page.url();
    const matches = page.locator('#seasonDetails .h2h-match-item');
    for (const [league,count] of [['Дворовая лига',40],['Высшая лига',42],['Средняя лига',44],['Кубок лиг',17]]) {
      await page.getByRole('link', {name:'Season 9 ' + league, exact:true}).click();
      await expect(matches).toHaveCount(count);
      await expect(page.getByRole('combobox', {name:'Лига',exact:true})).toHaveValue(league);
      expect(new URLSearchParams(new URL(page.url()).hash.split('?')[1]).get('league')).toBe(league);
      expect(await matches.locator('.league-badge').allTextContents().then(labels => labels.every(x => x.trim() === league))).toBe(true);
      await expect(page.locator('#tab-seasons .season-banner .season-meta')).toContainText('2015–2022, 2024–2025');
      if (league === 'Дворовая лига') {
        await page.reload();
        await expect(matches).toHaveCount(40);
      }
      await page.goBack();
      await expect(page).toHaveURL(original);
      await expect(results).toHaveCount(5);
    }
    await page.goto('/soccer.html#/season/9?view=matches');
    await expect(matches).toHaveCount(143);
  });

  test('Хронология → таблица выбранной лиги → источники: ' + width, async ({page}) => {
    await page.setViewportSize({width, height:844});
    await page.goto('/timeline.html#year-2025');
    const card = page.locator('#tournament-4-records-2025');
    await card.locator('h3 a').click();
    await expect(page).toHaveURL(/timeline-2025\.html#tournament-4-records-2025$/);
    await expect(card).toContainText('Дворовая лига');
    await expect(card.locator('details .muted').filter({hasText:'date_precision'})).toBeHidden();
    await card.locator('summary').click();
    await expect(card.locator('details .muted').filter({hasText:'date_precision'})).toContainText('duplicate_of');
    await expect(card.locator('.source-links a').first()).toHaveAttribute('href', /^https:\/\/vk\./);
    await card.locator('.season-actions a').filter({hasText:'Таблица'}).click();
    const tables=page.locator('#seasonDetails .special-table');
    await expect(tables).toHaveCount(1);
    await expect(page.locator('#seasonDetails .league-badge').first()).toContainText('Дворовая лига');
    await page.getByRole('button', {name:'Все таблицы сезона'}).click();
    await expect(tables).toHaveCount(3);
    await page.goBack();
    await card.locator('.season-actions a').filter({hasText:'Матчи'}).click();
    await expect(page.locator('#seasonDetails .h2h-match-item')).toHaveCount(40);
    expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
  });

  test('Футбольная статистика → первоисточники в полном досье: ' + width, async ({page}) => {
    await page.setViewportSize({width, height:844});
    await page.goto('/soccer.html#/player/Transistor');
    const modal=page.locator('#playerModal');
    await expect(modal.locator('.profile-scope')).toContainText('без технических исходов');
    await modal.getByRole('link',{name:/Полное досье и источники/}).click();
    await expect(page).toHaveURL(/player\/transistor\.html#career-title$/);
    await expect(page.locator('#career-title')).toBeInViewport();
    await expect(page.locator('.overview')).toContainText('Почему цифры отличаются?');
    await page.getByRole('link',{name:'Футбольный профиль', exact:true}).click();
    await expect(modal).toBeVisible();
    expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
  });
}

test.describe('Чтение архива без JavaScript', () => {
  test.use({javaScriptEnabled:false});
  test('Адрес лиги сохраняется в статике, источники и профиль доступны', async({page})=>{
    await page.goto('/site-data/timeline-2025.html#tournament-6-records-2025');
    const card = page.locator('#tournament-6-records-2025');
    await expect(card.locator('.season-actions a').first()).toHaveAttribute('href', /season\/9\?view=matches&league=/);
    await card.locator('summary').click();
    await expect(card.locator('details .muted').filter({hasText:'date_precision'})).toBeVisible();
    await page.goto('/player/transistor.html#career-title');
    await expect(page.locator('#career-title')).toBeVisible();
    await expect(page.locator('.overview')).toContainText('Почему цифры отличаются?');
  });
});

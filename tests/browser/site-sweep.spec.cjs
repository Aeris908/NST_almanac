const {test, expect} = require('./fixtures.cjs');

for (const width of [320,390,1440]) {
  test(`Узкий и широкий экран: таблица сезона, очередь и порции матчей ${width}`,async({page})=>{
    await page.setViewportSize({width,height:844});
    for (const path of ['queue.html','soccer.html#/players','soccer.html#/season/1?view=tables','soccer.html#/season/1?view=about','soccer.html#/season/1?view=playoff']) {
      await page.goto('/'+path);
      if(path.includes('view=tables')) await expect(page.locator('#seasonDetails .nst-table-scroll').first()).toBeVisible();
      if(path.includes('view=about')) await expect(page.locator('#seasonDetails')).toContainText(/сезон/i);
      expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
    }
    await page.goto('/acme-basketball.html#archive');
    const rows=page.locator('#matchFeed .match-card');await expect(rows).toHaveCount(24);
    const first=await rows.first().elementHandle();
    await page.locator('#loadMore').press('Enter');await expect(rows).toHaveCount(48);
    expect(await first.evaluate(e=>e===document.querySelector('#matchFeed .match-card'))).toBe(true);
    await expect(rows.nth(24).locator('.protocol-button')).toBeFocused();
    await page.locator('#showFullFeed').press('Enter');
    const count=await rows.count();expect(count).toBeGreaterThan(500);
    await expect(page.locator('#matchCount')).toContainText(`показано: ${count}`);
    await page.locator('#acmeSearch').fill('невозможный-результат-333');await expect(rows).toHaveCount(0);
    await page.locator('#resetFilters').press('Enter');await expect(rows).toHaveCount(24);
  });
}

test('Видео и вложенный матчевый протокол: фокус, Escape и возврат в досье',async({page})=>{
  await page.goto('/soccer.html#/player/ectoPower');
  const profile=page.locator('#playerModal');await expect(profile).toBeVisible();
  const opener=profile.locator('.modal-close');await opener.focus();
  await page.evaluate(()=>openProtocolModalById(registerProtocol('Финал','10:9','2023-01-01','1','')));
  const d=page.getByRole('dialog',{name:'Финал'}), close=d.locator('.modal-close');
  await expect(close).toBeFocused();await page.keyboard.press('Shift+Tab');
  expect(await d.evaluate(e=>e.contains(document.activeElement))).toBe(true);
  await page.keyboard.press('Escape');await expect(d).toBeHidden();await expect(profile).toBeVisible();await expect(opener).toBeFocused();
  await page.evaluate(()=>openVideoModal('https://www.youtube.com/watch?list=arch&v=abcdefghijk','Финал — запись'));
  const video=page.getByRole('dialog',{name:'Финал — запись'});await expect(video.locator('.modal-close')).toBeFocused();
  await expect(video.locator('iframe')).toHaveAttribute('src',/youtube\.com\/embed\/abcdefghijk/);
  await page.keyboard.press('Escape');await expect(video).toBeHidden();await expect(opener).toBeFocused();
});

test.describe('Доступные без JavaScript разделы',()=>{
  test.use({javaScriptEnabled:false});
  test('Поиск предлагает рабочий каталог, досье и общую навигацию страницы года',async({page})=>{
    await page.goto('/search.html');await page.getByRole('link',{name:'досье игроков',exact:true}).click();
    const players=page.getByRole('region',{name:'Досье игроков'});expect(await players.locator('a').count()).toBeGreaterThan(100);
    const person=players.getByRole('link',{name:'ectoPower',exact:true});await person.click();
    await expect(page.locator('#player-title')).toHaveText('ectoPower');
    await page.goto('/timeline.html');await page.locator('a[href^="site-data/timeline-"]').first().click();
    const nav=page.getByRole('navigation',{name:'Разделы альманаха'});
    await nav.getByRole('link',{name:'Поиск',exact:true}).click();await expect(page).toHaveURL(/\/search\.html$/);
  });
});

test('Аудиоплейлист с локальными тестовыми треками открывается и закрывается клавиатурой',async({page})=>{
  // Фикстура заменяет только манифест тестовой страницы; внешнего аудиосервиса нет.
  const tracks=[{title:'Демо A',file:'data:audio/wav;base64,UklGRiQAAABXQVZFZm10IBAAAAABAAEAgD4AAAB9AAACABAAZGF0YQAAAAA='},
    {title:'Демо Б',file:'data:audio/wav;base64,UklGRiQAAABXQVZFZm10IBAAAAABAAEAgD4AAAB9AAACABAAZGF0YQAAAAA='}];
  await page.route(/\/audio\/playlist-manifest\.js$/,r=>r.fulfill({contentType:'application/javascript',body:'window.NEKKETSU_AUDIO_MANIFEST='+JSON.stringify({quotes:{tracks}})}));
  await page.goto('/quotes.html');const toggle=page.locator('#deckPlaylistBtn');
  await expect(toggle).toBeVisible();await toggle.press('Enter');await expect(toggle).toHaveAttribute('aria-expanded','true');
  const close=page.getByRole('button',{name:'Закрыть список треков'});await expect(close).toBeFocused();
  await page.keyboard.press('Tab');await expect(page.locator('#deckPlaylistItems button').first()).toBeFocused();
  await page.keyboard.press('Escape');await expect(toggle).toBeFocused();await expect(toggle).toHaveAttribute('aria-expanded','false');
});

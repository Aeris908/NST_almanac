// Читаем только штатную carrier-фикстуру; форму не отправляем в рабочий API.
const { test, expect, fault } = require('./fixtures.cjs');

test('Очередь: максимум 25 сводок, полный поиск и фильтр, клавиатурный переход', async ({page}) => {
  await page.goto('/queue.html');
  const index = await page.evaluate(() => window.__INITIAL_QUEUE__);
  const cards = page.locator('#queueList > article');
  const first = page.locator('[data-task-open]').first();
  await expect(cards).toHaveCount(25);
  await expect(page.locator('#queueList form')).toHaveCount(0);
  await expect(page.locator('#queuePrev')).toBeDisabled();
  await page.locator('#queueNext').press('Enter');
  await expect(cards.first()).toHaveAttribute('id','task-'+index[25].id);
  await expect(first).toBeFocused();
  await page.locator('#queuePrev').press('Enter');
  await expect(cards.first()).toHaveAttribute('id','task-'+index[0].id);
  const last=index.at(-1);
  await page.keyboard.press('/');
  await expect(page.locator('#queueSearch')).toBeFocused();
  await page.locator('#queueSearch').fill('#'+last.id);
  await expect(cards).toHaveCount(1);
  await expect(cards).toHaveAttribute('id','task-'+last.id);
  await page.locator('#queueReset').click();
  const byNoGames=index.filter(t=>!t._has_games);
  await page.locator('#queueWorkFilter').selectOption('no-games');
  await expect(page.locator('#queueCount')).toContainText('из '+byNoGames.length+' по фильтрам');
  if (byNoGames.length>25) {
    await page.locator('#queueNext').press('Enter');
    await expect(cards.first()).toHaveAttribute('id','task-'+byNoGames[25].id);
  }
  await page.locator('#queueReset').click();
  const late=index.findLast(t=>t.batch==='team_archive_review' && t._tournament);
  await page.locator('#queueTournament').selectOption(late._tournament);
  await expect(page.locator('#queueCount')).toContainText('из '+index.filter(t=>t._tournament===late._tournament).length+' по фильтрам');
});

test('Прямая ссылка, ленивый протокол, повтор и сохранение двух видов черновика', async ({page,request}) => {
  await page.goto('/queue.html');
  const index=await page.evaluate(()=>window.__INITIAL_QUEUE__);
  const last=index.findLast(t=>t.batch!=='team_archive_review' && t.match_id);
  const team=index.findLast(t=>t.batch==='team_archive_review');
  const detailRequests=[];
  page.on('request',req=>{ if(new URL(req.url()).pathname.includes('/site-data/')) detailRequests.push(req.url()); });
  await page.reload();
  await expect(page.locator('#queueList > article')).toHaveCount(25);
  expect(detailRequests).toEqual([]);
  await fault(request,{prefix:'/'+last._detail,status:503});
  await page.goto('/queue.html#task-'+last.id);
  const legacy=page.locator('#task-'+last.id);
  await expect(legacy.getByRole('button',{name:'Повторить'})).toBeVisible();
  await legacy.getByRole('button',{name:'Повторить'}).press('Enter');
  await expect(legacy.locator('.decision-form')).toBeVisible();
  await legacy.locator('.input-note').fill('Локальный черновик: протокол');
  await legacy.locator('.input-s1').fill('100');
  await legacy.locator('.input-note').focus();
  await expect(legacy.locator('.input-s1')).toHaveAttribute('aria-invalid','true');
  await page.locator('#queuePrev').press('Enter');
  await expect(legacy).toHaveCount(0);
  await page.locator('#queueWorkFilter').selectOption('draft');
  await expect(legacy).toBeVisible();
  await legacy.locator('[data-task-open]').press('Enter');
  await expect(legacy.locator('.input-note')).toHaveValue('Локальный черновик: протокол');
  await expect(legacy.locator('.input-s1')).toHaveValue('100');
  await page.goto('/queue.html#task-'+team.id);
  const card=page.locator('#task-'+team.id);
  await card.locator('[data-review-open]').press('Enter');
  await card.locator('.review-note').fill('Локальный командный черновик');
  await card.locator('[data-add-game]').press('Enter');
  const rowCount=await card.locator('.review-game').count();
  await page.locator('#queueSearch').fill('#'+last.id);
  await expect(card).toHaveCount(0);
  await page.locator('#queueSearch').fill('#'+team.id);
  await card.locator('[data-task-open]').press('Enter');
  await card.locator('[data-review-open]').press('Enter');
  await expect(card.locator('.review-note')).toHaveValue('Локальный командный черновик');
  await expect(card.locator('.review-game')).toHaveCount(rowCount);
});

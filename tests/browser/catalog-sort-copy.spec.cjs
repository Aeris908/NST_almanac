const { test, expect } = require('./fixtures.cjs');

for (const width of [320, 390, 1440]) {
  test.describe('Тестовая версия при ширине ' + width, () => {
    test.use({ viewport: { width, height: 844 } });

    test('ACME: 12 карточек, поиск вне первой порции, старые ссылки и возврат', async ({page}) => {
      await page.goto('/acme-basketball.html#/players');
      const cards = page.locator('#playersGrid .player-card'), more = page.locator('#morePlayers');
      await expect(cards).toHaveCount(12);
      expect(await page.locator('#leadersTitle').evaluate(el =>
        !!(el.compareDocumentPosition(document.querySelector('#playersTitle')) & Node.DOCUMENT_POSITION_FOLLOWING))).toBe(true);
      const old = await cards.first().elementHandle();
      await more.focus(); await page.keyboard.press('Enter');
      await expect(cards).toHaveCount(24);
      expect(await old.evaluate(el => el === document.querySelector('#playersGrid .player-card'))).toBe(true);
      await expect(cards.nth(12).locator('h3 a')).toBeFocused();
      const names = await page.evaluate(() => ACME.archive.players.map(p => p.player));
      const firstNames = await cards.locator('h3 a').allTextContents();
      const later = names.find(n => !firstNames.includes(n) && !names.some(m => m !== n && m.toLowerCase() === n.toLowerCase()));
      expect(later).toBeTruthy();
      await page.locator('#playerSearch').fill(later);
      const link = cards.locator('h3 a').filter({ hasText: new RegExp('^'+later.replace(/[.*+?^${}()|[\]\\]/g,'\\$&')+'$') });
      await expect(link).toHaveCount(1);
      const href = await link.getAttribute('href');
      expect(decodeURIComponent(href)).toBe('#/player/'+later);
      await link.click(); await expect(page.locator('#playerTitle')).toContainText(later);
      await page.goBack(); await expect(page.locator('#playerSearch')).toHaveValue(later);
      await page.locator('#playerSearch').fill('нет-такого-игрока-00000');
      await expect(more).toBeHidden(); await expect(cards).toHaveCount(0);
      await page.locator('#playerSearch').fill('');
      await expect(cards).toHaveCount(12);
      let shown = 12;
      while(shown < names.length) {
        await more.click(); shown = Math.min(shown+12,names.length);
        await expect(cards).toHaveCount(shown);
      }
      await expect(more).toBeHidden();
      expect(new Set(await cards.locator('h3 a').allTextContents()).size).toBe(names.length);
      expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBe(width);
    });

    test('Рейтинг: сортировка клавиатурой, направление и номер в рейтинге', async ({page}) => {
      await page.goto('/soccer.html#/leaderboard');
      const table=page.locator('#ratingBox'), active=table.locator('th[aria-sort]');
      const rate=table.locator('[data-sort-column="win_rate"] button');
      await expect(table.locator('th button')).toHaveCount(9);
      await expect(active).toHaveAttribute('data-sort-column','active_elo');
      await rate.focus(); await page.keyboard.press('Enter');
      await expect(active).toHaveAttribute('data-sort-column','win_rate');
      await expect(active).toHaveAttribute('aria-sort','descending');
      // Ranking rules keep ineligible players after the official list regardless of sort.
      const rates=()=>table.locator('tbody tr').evaluateAll(rows=>rows.map(tr=>{
        const cells=tr.querySelectorAll('td');
        return {ranked:/^[0-9]+$/.test(cells[0].textContent.trim()),value:parseFloat(cells[7].textContent.replace(',','.'))};
      }));
      const descending=await rates(); expect(new Set(descending.map(x=>x.value)).size).toBeGreaterThan(1);
      expect(descending.map(x=>x.ranked)).toEqual([...descending].sort((a,b)=>b.ranked-a.ranked).map(x=>x.ranked));
      for(const ranked of [true,false]){
        const v=descending.filter(x=>x.ranked===ranked).map(x=>x.value);
        expect(v).toEqual([...v].sort((a,b)=>b-a));
      }
      await page.keyboard.press('Space'); await expect(active).toHaveAttribute('aria-sort','ascending');
      const ascending=await rates();
      expect(ascending.map(x=>x.ranked)).toEqual(descending.map(x=>x.ranked));
      for(const ranked of [true,false]){
        const d=descending.filter(x=>x.ranked===ranked).map(x=>x.value);
        expect(ascending.filter(x=>x.ranked===ranked).map(x=>x.value)).toEqual([...d].sort((a,b)=>a-b));
      }
      await expect(rate).toBeFocused();
      const rank=table.locator('[data-sort-column="rating_rank"] button');
      await rank.focus(); await page.keyboard.press('Enter');
      let positions=await table.locator('tbody tr td:first-child').allTextContents();
      positions=positions.map(Number).filter(n=>Number.isFinite(n)&&n>0);
      expect(positions.length).toBeGreaterThan(1); expect(positions).toEqual([...positions].sort((a,b)=>a-b));
      await page.keyboard.press('Enter'); await expect(active).toHaveAttribute('aria-sort','descending');
      let reverse=await table.locator('tbody tr td:first-child').allTextContents();
      expect(reverse.map(Number).filter(n=>Number.isFinite(n)&&n>0)).toEqual([...positions].reverse());
      await expect(active).toHaveCount(1);
    });

    test('Цитаты: разрешённое и запрещённое копирование, включая случайную цитату', async({page})=>{
      await page.addInitScript(()=>Object.defineProperty(navigator,'clipboard',{configurable:true,value:{writeText:async(text)=>{
        if(!window.__copyAllowed) throw new DOMException('Denied','NotAllowedError');
        window.__copiedText=text;
      }}}));
      await page.goto('/quotes.html');
      for(const trigger of [page.locator('#quotesGrid .copy-btn').first(),page.locator('.random-hero .copy-btn')]) {
        await trigger.click();
        const dialog=page.locator('#manualCopy'),field=page.locator('#manualQuote');
        await expect(dialog).toBeVisible(); await expect(field).toBeFocused();
        const text=await field.inputValue(), id=text.match(/#(\d+)\]$/)[1];
        expect(await field.evaluate(e=>e.selectionEnd-e.selectionStart)).toBe(text.length);
        await expect(page.locator('#manualQuoteLink')).toHaveAttribute('href',new RegExp('quotes\\.html\\?id='+id+'$'));
        await page.keyboard.press('Escape'); await expect(dialog).toBeHidden(); await expect(trigger).toBeFocused();
        await page.evaluate(()=>{window.__copyAllowed=true;}); await trigger.click();
        await expect(trigger).toHaveText('✅ Скопировано!'); expect(await page.evaluate(()=>window.__copiedText)).toBe(text);
        await page.evaluate(()=>{window.__copyAllowed=false;});
      }
    });
  });
}

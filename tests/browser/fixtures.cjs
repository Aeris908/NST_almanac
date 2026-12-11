// Общая изоляция каждого контекста, включая вкладки, открытые ссылкой.
const base = require('@playwright/test');
const fs = require('node:fs/promises');

const test = base.test.extend({
  safety: [async ({ context, browser, request }, use, testInfo) => {
    const diagnostics = { browser: browser.version(), errors: [], api: [], externalBlocked: [], responses: [] };
    context.on('page', page => page.on('pageerror', error => diagnostics.errors.push(error.message)));
    context.on('response', response => {
      const url = new URL(response.url());
      if (url.origin === 'http://127.0.0.1:4178') {
        diagnostics.responses.push({ path: url.pathname, status: response.status() });
      }
    });
    await context.route('**/*', route => {
      const url = new URL(route.request().url());
      if (url.origin === 'http://127.0.0.1:4178') {
        if (/^\/api(?:\/|$)/.test(url.pathname)) {
          diagnostics.api.push(url.pathname);
          return route.abort();
        }
        // Музыка не входит в Git; аудиоплеер не относится к этой приёмке.
        if (/^\/audio\/.*\.(mp3|ogg|wav)$/i.test(url.pathname)) {
          return route.fulfill({ status: 204, body: '' });
        }
        return route.continue();
      }
      diagnostics.externalBlocked.push(url.origin);
      return route.fulfill({ status: 200, contentType: 'text/plain', body: '' });
    });
    base.expect((await request.delete('/__fault__')).status()).toBe(200);
    await use(diagnostics);
    base.expect((await request.delete('/__fault__')).status()).toBe(200);
    const report = testInfo.outputPath('browser-network.json');
    await fs.writeFile(report, JSON.stringify(diagnostics, null, 2) + '\n');
    await testInfo.attach('browser-network', { path: report, contentType: 'application/json' });
    base.expect(diagnostics.errors, 'Необработанные ошибки JavaScript').toEqual([]);
    base.expect(diagnostics.api, 'Публичный архив не зависит от API').toEqual([]);
  }, { auto: true }],
});

async function fault(request, options = {}) {
  const response = await request.post('/__fault__', { data: { prefix: '/site-data/', status: 503, ...options } });
  base.expect(response.status(), 'Локальный стенд принял одноразовый HTTP-отказ').toBe(200);
}

module.exports = { test, expect: base.expect, fault };

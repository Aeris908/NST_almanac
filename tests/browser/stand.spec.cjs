// Защитные свойства именно временной раздачи, не настоящего API/редактора.
const { test, expect } = require('./fixtures.cjs');

test('Scratch-раздача не публикует fixture.db, служебные файлы и каталоги', async ({ request }) => {
  for (const url of ['/fixture.db', '/fixture.%64b', '/fixture.db?download=1', '/.nst-search-manifest.json', '/', '/site-data/']) {
    expect((await request.get(url)).status(), url).toBe(404);
    expect((await request.head(url)).status(), `HEAD ${url}`).toBe(404);
  }
  expect((await request.get('/soccer.html')).status()).toBe(200);
});

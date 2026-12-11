// Контракт загрузчика: неудачный ответ не меняет заголовок и допускает повтор.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const source = fs.readFileSync(path.join(__dirname, '..', 'site-data.js'), 'utf8');

function loader(fetcher) {
  const context = { window: {}, fetch: fetcher, Map, Error };
  vm.runInNewContext(source, context);
  return context.window.NSTData;
}

async function main() {
  for (const invalid of [null, [], 'текст', 17, false, JSON.parse('{"__proto__":{"polluted":true}}')]) {
    let calls = 0;
    const data = loader(async () => ({ok: true, json: async () => ++calls === 1 ? invalid : {matches: [1]}}));
    const item = {lazy_url: 'site-data/chunk.json', title: 'Протокол'};
    await assert.rejects(data.load(item), /не загрузились/);
    assert.equal(item.lazy_url, 'site-data/chunk.json');
    assert.equal(item.title, 'Протокол');
    await data.load(item);
    assert.equal(calls, 2);
    assert.equal(item.lazy_url, undefined);
    assert.equal(item.matches[0], 1);
  }
  let calls = 0;
  const data = loader(async () => {calls++; return {ok: true, json: async () => ({matches: [2]})};});
  const first = {lazy_url: 'site-data/shared.json'};
  const second = {lazy_url: 'site-data/shared.json'};
  await Promise.all([data.load(first), data.load(second)]);
  assert.equal(calls, 1);
  assert.equal(first.matches[0], 2);
  assert.equal(second.matches[0], 2);
  console.log('OK: 6 неверных форматов, повторная загрузка и дедупликация запросов');
}

main().catch(error => {console.error(error); process.exitCode = 1;});

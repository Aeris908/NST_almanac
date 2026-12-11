// Сравнение первого открытия двух готовых статических деревьев. Ничего не собирает.
const { chromium } = require('playwright');
const fs = require('node:fs');
const http = require('node:http');
const path = require('node:path');

const args = new Map();
for (let index = 2; index < process.argv.length; index += 2) args.set(process.argv[index], process.argv[index + 1]);
if (!args.get('--baseline') || !args.get('--final') || !args.get('--ready')) {
  console.error('Нужны --baseline <каталог> --final <каталог> --ready <CSS>; необязательно --page, --runs, --output, --channel');
  process.exit(2);
}
const runs = Number(args.get('--runs') || 3);
if (!Number.isInteger(runs) || runs < 1 || runs > 20) throw Error('--runs должен быть целым от 1 до 20');
const temporary = path.resolve('scratch/browser-temp');
fs.mkdirSync(temporary, { recursive: true });
process.env.TMPDIR = temporary; process.env.TEMP = temporary; process.env.TMP = temporary;

async function serve(directory) {
  const root = fs.realpathSync(path.resolve(directory));
  const types = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.json': 'application/json', '.svg': 'image/svg+xml', '.png': 'image/png', '.webp': 'image/webp' };
  const server = http.createServer((request, response) => {
    let file;
    try {
      const pathname = decodeURIComponent(new URL(request.url, 'http://localhost').pathname);
      file = path.resolve(root, '.' + pathname);
      if (!file.startsWith(root + path.sep) || /(^|[\\/])\.(?:env|git)(?:[.\\/]|$)|\.(?:db|sqlite)(?:-|$)/i.test(file)) throw Error();
      file = fs.realpathSync(file);
      if (!file.startsWith(root + path.sep) || !fs.statSync(file).isFile()) throw Error();
    } catch {
      response.writeHead(404); response.end(); return;
    }
    const body = fs.readFileSync(file);
    response.writeHead(200, { 'Content-Type': types[path.extname(file)] || 'application/octet-stream', 'Content-Length': body.length, 'Cache-Control': 'no-store' });
    response.end(body);
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  return { root, origin: `http://127.0.0.1:${server.address().port}`, close: () => new Promise(resolve => server.close(resolve)) };
}

async function measure(browser, site) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 }, serviceWorkers: 'block' });
  try {
    const page = await context.newPage();
    const errors = [], api = [], responses = new Map(), transferred = [];
    page.on('pageerror', error => errors.push(error.message));
    await context.route('**/*', route => {
      const url = new URL(route.request().url());
      if (url.origin !== site.origin) return route.fulfill({ status: 200, body: '' });
      if (url.pathname.startsWith('/api/')) { api.push(url.pathname); return route.abort(); }
      if (/^\/audio\/.*\.(mp3|ogg|wav)$/i.test(url.pathname)) return route.fulfill({ status: 204, body: '' });
      return route.continue();
    });
    const cdp = await context.newCDPSession(page);
    await cdp.send('Network.enable');
    await cdp.send('Network.setCacheDisabled', { cacheDisabled: true });
    cdp.on('Network.responseReceived', event => {
      const url = new URL(event.response.url);
      if (url.origin === site.origin) responses.set(event.requestId, { path: url.pathname, type: event.type, status: event.response.status });
    });
    cdp.on('Network.loadingFinished', event => {
      const response = responses.get(event.requestId);
      if (response) transferred.push({ ...response, encodedBytes: event.encodedDataLength });
    });
    const response = await page.goto(site.origin + '/' + (args.get('--page') || 'soccer.html#/leaderboard'), { waitUntil: 'load' });
    if (!response?.ok()) throw Error(`Страница не открылась: HTTP ${response?.status()}`);
    await page.locator(args.get('--ready')).first().waitFor({ state: 'visible', timeout: 20_000 });
    const contentReadyMs = await page.evaluate(() => performance.now());
    await page.waitForFunction(() => performance.getEntriesByName('first-contentful-paint').length > 0);
    await page.waitForLoadState('networkidle');
    const timing = await page.evaluate(() => {
      const navigation = performance.getEntriesByType('navigation')[0];
      return { responseStartMs: navigation.responseStart, domContentLoadedMs: navigation.domContentLoadedEventEnd,
        loadMs: navigation.loadEventEnd, firstContentfulPaintMs: performance.getEntriesByName('first-contentful-paint')[0].startTime };
    });
    if (api.length) throw Error('Публичная страница обратилась к API; бенч остановлен');
    return { ...timing, contentReadyMs, encodedBytes: transferred.reduce((sum, row) => sum + row.encodedBytes, 0),
      requests: transferred.length, javascriptErrors: errors, resources: transferred.sort((a, b) => a.path.localeCompare(b.path)) };
  } finally {
    await context.close();
  }
}

async function main() {
  const baseline = await serve(args.get('--baseline'));
  let final, browser;
  try {
    final = await serve(args.get('--final'));
    const channel = args.get('--channel') || process.env.NST_BROWSER_CHANNEL;
    browser = await chromium.launch({ channel });
    const report = { conditions: { browser: browser.version(), channel: channel || 'chromium', headless: true, viewport: '1440x1000',
      cache: 'Новый контекст, HTTP-кеш отключён, service workers запрещены',
      network: 'Локальный HTTP без сжатия; внешние ресурсы и музыка исключены; API запрещён',
      bytes: 'Сумма CDP Network.loadingFinished.encodedDataLength до networkidle',
      readySelector: args.get('--ready'), page: args.get('--page') || 'soccer.html#/leaderboard',
      note: 'Без визуальных/мобильных проверок; файловый кеш ОС и фоновая нагрузка не контролируются' },
      baselineRoot: baseline.root, finalRoot: final.root, baseline: [], final: [] };
    for (let run = 0; run < runs; run++) {
      // Чередование уменьшает влияние прогрева браузерного процесса и дрейфа нагрузки.
      for (const key of run % 2 ? ['final', 'baseline'] : ['baseline', 'final']) {
        report[key].push(await measure(browser, key === 'baseline' ? baseline : final));
      }
    }
    const keys = ['encodedBytes', 'requests', 'responseStartMs', 'domContentLoadedMs', 'loadMs', 'firstContentfulPaintMs', 'contentReadyMs'];
    const median = values => { const ordered = [...values].sort((a, b) => a - b); const i = Math.floor(ordered.length / 2); return ordered.length % 2 ? ordered[i] : (ordered[i - 1] + ordered[i]) / 2; };
    report.medians = Object.fromEntries(['baseline', 'final'].map(key => [key, Object.fromEntries(keys.map(metric => [metric, median(report[key].map(run => run[metric]))]))]));
    const output = path.resolve(args.get('--output') || 'scratch/browser-bench.json');
    fs.mkdirSync(path.dirname(output), { recursive: true });
    fs.writeFileSync(output, JSON.stringify(report, null, 2) + '\n');
    console.log(`Бенч сохранён: ${output}`);
    console.log(JSON.stringify(report.medians, null, 2));
  } finally {
    if (browser) await browser.close();
    if (final) await final.close();
    await baseline.close();
  }
}

main().catch(error => { console.error(error.message); process.exitCode = 1; });

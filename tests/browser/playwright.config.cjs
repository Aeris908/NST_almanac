// Браузер получает только временный статический стенд; API и production не запускаются.
const { defineConfig } = require('@playwright/test');
const fs = require('node:fs');
const path = require('node:path');

const root = path.resolve(__dirname, '../..');
const reports = path.resolve(process.env.NST_BROWSER_REPORT_DIR || path.join(root, 'scratch', 'browser-results'));
if (!reports.startsWith(path.join(root, 'scratch') + path.sep)) {
  throw new Error('Отчёты браузерной проверки разрешены только внутри scratch/');
}
const temporary = path.join(reports, 'temp');
fs.mkdirSync(temporary, { recursive: true });
process.env.TMPDIR = temporary;
process.env.TEMP = temporary;
process.env.TMP = temporary;

module.exports = defineConfig({
  testDir: __dirname,
  testMatch: '*.spec.cjs',
  outputDir: path.join(reports, 'artifacts'),
  fullyParallel: false,
  workers: 1,
  forbidOnly: Boolean(process.env.CI),
  retries: 0,
  timeout: 45_000,
  expect: { timeout: 10_000 },
  reporter: [['list'], ['junit', { outputFile: path.join(reports, 'results.xml') }],
    ['json', { outputFile: path.join(reports, 'results.json') }]],
  use: {
    baseURL: 'http://127.0.0.1:4178',
    browserName: 'chromium',
    channel: process.env.NST_BROWSER_CHANNEL || undefined,
    launchOptions: {
      args: [
        '--disable-background-networking', '--disable-component-update',
        '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1, EXCLUDE localhost',
        '--proxy-server=http://127.0.0.1:9', '--proxy-bypass-list=127.0.0.1;localhost',
      ],
    },
    viewport: { width: 1440, height: 1000 },
    serviceWorkers: 'block',
    screenshot: 'on',
    trace: 'retain-on-failure',
  },
  webServer: {
    command: 'python -B tests/run_offline.py --script tests/browser/serve.py',
    cwd: root,
    url: 'http://127.0.0.1:4178/__ready__',
    reuseExistingServer: false,
    timeout: 120_000,
    stdout: 'pipe',
    stderr: 'pipe',
    gracefulShutdown: { signal: 'SIGTERM', timeout: 5000 },
  },
});

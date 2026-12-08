"""Независимая проверка задачи 1: только JS/VM, без БД, сети и секретов."""

import shutil
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parent.parent
JS = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const scenario = process.argv[1];
const root = process.argv[2];
const source = fs.readFileSync(path.join(root, 'editor.js'), 'utf8');
const security = require(path.join(root, 'editor.js'));
const site = 'https://almanac.example.test';
const trusted = 'https://trusted.example.test/bridge/nst';
const dummy = 'R1-synthetic-not-a-secret';
const forbidden = /Недоверенный адрес API/;
const page = (origin = site, api) => {
  const url = new URL(origin + '/archive/soccer.html?edit=1#/player/r1');
  if (api !== undefined) url.searchParams.set('api', api);
  return url.href;
};
const settle = () => new Promise(resolve => setImmediate(resolve));

// Собственная минимальная DOM-обвязка; код приложения выполняется целиком, без вырезания функций.
function element(tagName) {
  const node = {tagName, children: [], className: '', dataset: {}, attributes: {}, textContent: '',
    appendChild(child) { this.children.push(child); return child; },
    append(...children) { this.children.push(...children); },
    setAttribute(key, value) { this.attributes[key] = value; },
    addEventListener() {}, getBoundingClientRect() { return {height: 0}; }};
  const classes = () => new Set(node.className.split(/\s+/).filter(Boolean));
  node.classList = {
    contains(value) { return classes().has(value); },
    add(value) { const held = classes(); held.add(value); node.className = [...held].join(' '); },
    remove(value) { const held = classes(); held.delete(value); node.className = [...held].join(' '); },
    toggle(value, on) { on ??= !this.contains(value); on ? this.add(value) : this.remove(value); },
  };
  const matches = (item, selector) => selector === '*' || (selector.startsWith('.')
    ? item.classList.contains(selector.slice(1)) : item.tagName === selector);
  node.querySelectorAll = selector => {
    const parts = selector.split(' '), found = [];
    const visit = (item, parents) => {
      if (matches(item, parts.at(-1)) && (parts.length === 1 || parents.some(p => matches(p, parts[0])))) found.push(item);
      for (const child of item.children) visit(child, [...parents, item]);
    };
    for (const child of node.children) visit(child, []);
    return found;
  };
  node.querySelector = selector => node.querySelectorAll(selector)[0] || null;
  Object.defineProperty(node, 'innerHTML', {set(value) { this.textContent = String(value); this.children = []; }});
  return node;
}

function launch(href, {meta = '', forbidToken = false, redirectStatus = null, legacy = false} = {}) {
  const body = element('body'), entry = element('a'), metaNode = {content: meta};
  const location = new URL(href), requests = [], reads = [];
  let metaReads = 0, redirected = 0;
  const sandbox = {URL, URLSearchParams, location, window: {addEventListener() {}},
    document: {body, baseURI: 'https://collector.invalid/',
      documentElement: {style: {setProperty() {}}},
      getElementById: id => id === 'editorEntry' ? entry : null,
      querySelector(selector) { assert.equal(selector, 'meta[name="nst-editor-api"]'); metaReads += 1; return metaNode; },
      createElement: element, addEventListener() {}},
    Option: function (text, value) { return Object.assign(element('option'), {textContent: text, value}); },
    ResizeObserver: function () { this.observe = () => {}; },
    setInterval() { return 1; }, clearInterval() {},
    async fetch(url, options) {
      requests.push({url, options});
      if (redirectStatus !== null) {
        if (options.redirect !== 'error') redirected += 1;
        throw new TypeError('R1 redirect ' + redirectStatus);
      }
      return {ok: true, status: 200, json: async () => ({ok: true, revision: 'r1', requests: [], queue: 0})};
    }};
  for (const name of ['sessionStorage', 'localStorage']) Object.defineProperty(sandbox, name, {get() {
    reads.push(name);
    if (forbidToken) throw new Error('R1: преждевременное чтение токена');
    return {getItem(key) { assert.equal(key, 'nstEditorToken'); return legacy && name === 'sessionStorage' ? '' : dummy; }, setItem() {}};
  }});
  vm.runInNewContext(source, sandbox, {filename: 'editor.js', timeout: 1000});
  return {body, entry, metaNode, location, requests, reads, metaReads, get redirected() { return redirected; }};
}

async function main() {
  if (scenario === 'query') {
    const attacks = [
      'https://collector.invalid', '//collector.invalid', 'https://almanac.example.test@collector.invalid',
      'https://almanac.example.test.collector.invalid', 'https://almanac.example.test:444',
      'https://almanac.example.test.', 'https://%40almanac.example.test',
      'https://user%3Apass@almanac.example.test', 'https://user@almanac.example.test',
      'https://collector.invalid\\@almanac.example.test', '\\\\collector.invalid',
      '/unconfigured', '/%2f%2fcollector.invalid', '/%252f%252fcollector.invalid',
      '/bridge/../', '/bridge/%2e%2e/', '/bridge/.%2E/', '/bridge/%252e%252e/',
      '/%00', '/%09', '/%0d%0a', '/%20', '/%zz', 'https://almanac.example.test/?',
      'https://almanac.example.test/#', 'javascript:alert(1)', 'data:text/html,test',
      'http://127.0.0.1:8091', 'http://127.0.0.2:8090', 'http://[::ffff:127.0.0.1]:8090',
    ];
    for (const origin of [site, 'http://localhost:8000']) for (const api of attacks) {
      assert.throws(() => security.resolveEditorApi(page(origin, api)), forbidden, api);
      const result = launch(page(origin, api), {forbidToken: true});
      assert.equal(result.requests.length, 0, api); assert.equal(result.reads.length, 0, api);
      assert.equal(result.body.children[0].attributes.role, 'alert', api);
    }
    for (const query of ['api=%2F&api=https%3A%2F%2Fcollector.invalid',
      'api=%2F&%61pi=%2F', 'api=&api=%2F']) {
      const result = launch(site + '/soccer.html?edit=1&' + query, {forbidToken: true});
      assert.equal(result.requests.length, 0); assert.equal(result.reads.length, 0);
    }
  } else if (scenario === 'meta_prefix') {
    for (const meta of ['//collector.invalid', 'http://collector.invalid',
      'https://user@trusted.example.test/bridge/nst', '/bridge/../nst', '/bridge/%252f/nst',
      '/bridge//nst', '/bridge/%5c/nst', 'http://localhost:8091']) {
      const result = launch(page(site, '/'), {meta, forbidToken: true});
      assert.equal(result.reads.length, 0, meta); assert.equal(result.requests.length, 0, meta);
    }
    for (const meta of ['/bridge/nst', trusted]) for (const suffix of [
      '-evil', '/child', '/../elsewhere', '/%2e%2e/elsewhere', '/%252e%252e/elsewhere',
      '/%2felsewhere', ';other', '%3felsewhere', '%23elsewhere',
    ]) {
      const result = launch(page(site, meta + suffix), {meta, forbidToken: true});
      assert.equal(result.reads.length, 0, meta + suffix); assert.equal(result.requests.length, 0);
    }
  } else if (scenario === 'disabled') {
    for (const search of ['', '?edit=0', '?edit=false', '?edit=', '?edit', '?edit=01',
      '?edit=1&edit=0', '?edit=0&edit=1', '?edit=1&%65dit=1', '?EDIT=1', '?edit=1%00']) {
      const sep = search ? '&' : '?';
      const result = launch(site + '/soccer.html' + search + sep + 'api=https://collector.invalid#/player/r1',
        {meta: 'https://collector.invalid', forbidToken: true});
      assert.equal(result.metaReads, 0, search); assert.equal(result.reads.length, 0, search);
      assert.equal(result.requests.length, 0, search); assert.equal(result.body.children.length, 0, search);
      const link = new URL(result.entry.href);
      assert.deepEqual(link.searchParams.getAll('edit'), ['1']); assert.equal(link.hash, '#/player/r1');
    }
  } else if (scenario === 'modes') {
    const cases = [
      [page(), '', site], [page(), '.', site], [page(), '/', site],
      [page(), 'http://127.0.0.1:8090', site], [page(), '/bridge/nst/', site + '/bridge/nst'],
      [page(), '/bridge/%3fquery', site + '/bridge/%3fquery'],
      [page(), '/bridge/%23fragment', site + '/bridge/%23fragment'],
      [page(site, '/bridge/nst'), '/bridge/nst/', site + '/bridge/nst'],
      [page(site, 'https://ALMANAC.example.test:443/'), trusted, site],
      [page(), trusted + '/', trusted], [page(site, trusted), trusted, trusted],
      [page('http://localhost:8000'), '', 'http://127.0.0.1:8090'],
      [page('http://127.0.0.1:8000'), '.', 'http://127.0.0.1:8000'],
      [page('http://[::1]:8000', 'http://[::1]:8090'), '', 'http://[::1]:8090'],
      [page('http://localhost:8000', 'http://localhost:8091/prefix'), 'http://localhost:8091/prefix', 'http://localhost:8091/prefix'],
    ];
    for (const alias of ['http://2130706433:8090', 'http://0177.0.0.1:8090',
      'http://0x7f000001:8090', 'http://127.1:8090', 'http://[0:0:0:0:0:0:0:1]:8090']) {
      assert.throws(() => security.resolveEditorApi(page(site, alias)), forbidden);
      const canonical = new URL(alias).origin;
      cases.push([page(), alias, site], [page('http://localhost:8000', alias), '', canonical]);
    }
    for (const [href, meta, expected] of cases) {
      const result = launch(href, {meta, legacy: true}); await settle();
      assert.deepEqual(result.requests.map(r => r.url), [expected + '/api/state', expected + '/api/publish']);
      assert.deepEqual(result.reads, ['sessionStorage', 'localStorage']);
      for (const request of result.requests) {
        assert.equal(request.options.redirect, 'error');
        assert.equal(request.options.headers.Authorization, 'Bearer ' + dummy);
        assert.equal(new URL(request.url).origin, new URL(expected).origin);
        assert.equal(new URL(request.url).search, ''); assert.equal(new URL(request.url).hash, '');
        assert.equal(request.url.includes(dummy), false);
      }
    }
  } else if (scenario === 'immutable') {
    for (const meta of [trusted, '/bridge/nst']) {
      const expected = meta.startsWith('/') ? site + meta : meta;
      const result = launch(page(), {meta}); await settle();
      result.location.href = page(site, 'https://collector.invalid');
      result.metaNode.content = 'https://collector.invalid';
      const refresh = result.body.querySelectorAll('button').find(item => item.textContent === 'обновить');
      assert.ok(refresh); await refresh.onclick();
      assert.equal(result.requests.length, 4);
      assert.equal(result.requests.every(r => r.url.startsWith(expected + '/api/')), true);
    }
  } else if (scenario === 'redirect') {
    for (const meta of ['.', '/bridge/nst', trusted]) for (const status of [301, 302, 303, 307, 308]) {
      const result = launch(page(), {meta, redirectStatus: status}); await settle();
      assert.equal(result.requests.length, 1); assert.equal(result.redirected, 0);
      assert.equal(result.requests[0].options.redirect, 'error');
    }
  } else if (scenario === 'routes') {
    for (const base of [site, site + '/bridge/nst', trusted]) {
      for (const route of ['/api/state', '/api/edit', '/api/players?q=' + encodeURIComponent('https://collector.invalid/#r1')]) {
        for (const body of [undefined, {persist: false}]) {
          const request = security.editorRequest(base, route, dummy, body);
          assert.equal(request.url, base + route); assert.equal(request.options.redirect, 'error');
          assert.equal(request.options.method, body === undefined ? 'GET' : 'POST');
          assert.equal(request.options.headers.Authorization, 'Bearer ' + dummy);
        }
      }
      for (const route of ['//collector.invalid/api/state', '/api/../state', '/api/%2e%2e',
        '/api/state/../../', '/api/state#evil', '/api/state\\evil', '/api/state?q=x\ny',
        'https://collector.invalid', '/api/state?q=x y']) {
        assert.throws(() => security.editorRequest(base, route, dummy), forbidden, route);
      }
    }
  } else throw new Error('Неизвестная проверка: ' + scenario);
  console.log('R1 ' + scenario + ': OK');
}
main().catch(error => { console.error(error); process.exitCode = 1; });
"""


@pytest.mark.parametrize(
    "scenario", ["query", "meta_prefix", "disabled", "modes", "immutable", "redirect", "routes"]
)
def test_review_editor_security_independent(scenario):
    """Повторить независимые матрицы на полном editor.js в изолированной VM."""
    node = shutil.which("node")
    if not node:
        pytest.skip("для независимого ревью editor.js нужен Node.js")
    result = subprocess.run(
        [node, "-e", JS, scenario, str(ROOT)],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", check=False, timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr

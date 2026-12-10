// DOM редактора обращается через локальный JSON-протокол к настоящему synthetic SQLite API.
'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const root = path.resolve(__dirname, '..');
const {JSDOM, VirtualConsole} = require(require.resolve('jsdom', {
  paths: [path.join(root, 'wiki/admin')],
}));

function rpc(message) {
  fs.writeSync(1, JSON.stringify(message) + '\n');
  let line = '';
  const byte = Buffer.alloc(1);
  while (fs.readSync(0, byte, 0, 1, null)) {
    if (byte[0] === 10) return JSON.parse(line);
    line += byte.toString('latin1');
  }
  throw new Error('Python API закрыл канал ответа');
}

async function main() {
  const scenario = process.argv[2];
  const errors = [], requests = [], checkpoints = [];
  const dom = new JSDOM(`<!doctype html><body><a id="editorEntry"></a>
    <div class="h2h-match-item"><span>Игрок А</span><span class="score-badge">3:1</span>
    <span>Игрок Б</span></div></body>`, {
    url: 'http://127.0.0.1:8000/soccer.html?edit=1', runScripts: 'outside-only',
    virtualConsole: new VirtualConsole().on('jsdomError', error => errors.push(error.message)),
  });
  const {window} = dom, document = window.document;
  window.ResizeObserver = class {observe() {}};
  window.sessionStorage.setItem('nstEditorToken', 'synthetic-editor-token');
  window.fetch = async (url, options) => {
    const pathname = new URL(url).pathname;
    const body = options.body ? JSON.parse(options.body) : null;
    const response = rpc({kind: 'fetch', path: pathname, body});
    requests.push({path: pathname, body, response: response.answer});
    return {ok: response.status < 400, status: response.status, json: async () => response.answer};
  };
  const settle = async () => {
    for (let index = 0; index < 6; index++) await new Promise(resolve => setImmediate(resolve));
  };
  const button = (label, scope = '.nst-edit-panel') => {
    const found = [...document.querySelectorAll(scope + ' button')].find(node => node.textContent === label);
    assert.ok(found, 'Нет кнопки: ' + label);
    return found;
  };
  const click = async (label, scope) => { await button(label, scope).onclick(); await settle(); };
  const change = (node, value, event = 'input') => {
    node.value = value;
    node.dispatchEvent(new window.Event(event, {bubbles: true}));
  };
  const writes = () => requests.filter(item => item.path === '/api/edit' && item.body.persist);
  const mark = label => checkpoints.push({label, writes: writes().length,
    status: document.querySelector('.nst-edit-status').textContent,
    delta: document.querySelector('.nst-edit-delta')?.textContent || ''});
  try {
    vm.runInContext(fs.readFileSync(path.join(root, 'editor.js'), 'utf8'), dom.getInternalVMContext());
    await settle();
    document.querySelector('.h2h-match-item').click();
    await settle();
    const scores = document.querySelectorAll('.nst-edit-score');
    change(scores[0], '7'); change(scores[1], '2');

    if (scenario.startsWith('direct-')) {
      await click('предпросмотр');
      const input = document.querySelector('.nst-edit-video-url');
      if (scenario === 'direct-video') {
        change(input, 'https://example.test/video-1');
        await click('Прикрепить видео');
        change(input, 'https://example.test/video-2');
        await click('Прикрепить видео');
      } else if (scenario === 'direct-video-conflict') {
        rpc({kind: 'concurrent'});
        await click('обновить', '.nst-edit-bar');
        change(input, 'https://example.test/video-1');
        await click('Прикрепить видео'); mark('отказ видео');
        await click('Прикрепить видео'); mark('повтор видео');
      } else if (scenario === 'direct-drop') {
        await click('удалить игру из базы');
        assert.equal(writes().length, 0);
        await click('удалить игру из базы — нажми ещё раз');
      } else if (scenario === 'direct-undo') {
        await click('записать');
        await click('журнал', '.nst-edit-bar');
        await click('откатить последнюю операцию целиком');
      } else if (scenario === 'direct-undo-conflict') {
        await click('записать');
        await click('журнал', '.nst-edit-bar');
        rpc({kind: 'concurrent'});
        await click('обновить', '.nst-edit-bar');
        await click('откатить последнюю операцию целиком'); mark('отказ отката');
        await click('откатить последнюю операцию целиком'); mark('повтор отката');
      } else throw new Error('Неизвестный прямой сценарий: ' + scenario);
    } else {
      if (scenario !== 'without-preview') await click('предпросмотр');
      if (scenario === 'concurrent') {
        rpc({kind: 'concurrent'});
        await click('обновить', '.nst-edit-bar');
      } else if (scenario === 'changed-form' || scenario === 'changed-back') {
        change(scores[0], '8');
        if (scenario === 'changed-back') change(scores[0], '7', 'change');
      } else if (scenario === 'changed-without-event') {
        scores[0].value = '8';
      } else if (scenario === 'different-operation') {
        await click('записать состав'); mark('другая операция');
      } else if (scenario === 'reopened-panel') {
        await click('×');
        document.querySelector('.h2h-match-item').click();
        await settle();
        const reopened = document.querySelectorAll('.nst-edit-score');
        change(reopened[0], '7'); change(reopened[1], '2');
      }
      await click('записать'); mark('первая запись');
      if (scenario === 'concurrent') {
        await click('записать'); mark('повтор после отказа');
        await click('предпросмотр');
        await click('записать'); mark('после нового предпросмотра');
      } else if (scenario === 'changed-form') {
        await click('предпросмотр');
        await click('записать'); mark('новая форма после предпросмотра');
      } else if (scenario === 'stable') {
        await click('записать'); mark('повтор успешной записи');
      }
    }
    assert.deepEqual(errors, []);
    rpc({kind: 'done', requests, checkpoints, errors});
  } finally {
    dom.window.close();
  }
}

main().catch(error => {console.error(error.stack); process.exitCode = 1;});

import assert from "node:assert/strict";
import test from "node:test";

import "./setup.js";

import { Editor } from "@tiptap/core";

import { wikiExtensions } from "../src/extensions.js";

function editor(content) {
  return new Editor({ element: null, extensions: wikiExtensions(), content });
}

test("editor preserves archive spans, hiders, tables and safe video embeds", () => {
  const instance = editor(`<p><span class="wiki-align-center"><strong>Заголовок</strong></span></p>
<details class="hider"><summary>Скрытый блок</summary><div class="hider-body"><p>Текст</p></div></details>
<table class="wiki-table-compact"><tr><th>Игрок</th><td>Сокол</td></tr></table>
<p><iframe class="wiki-video" src="https://www.youtube.com/embed/abc" title="Видео"></iframe></p>`);
  const html = instance.getHTML();
  assert.match(html, /wiki-align-center/);
  assert.match(html, /<details/);
  assert.match(html, /<summary>Скрытый блок<\/summary>/);
  assert.match(html, /hider-body/);
  assert.match(html, /<table/);
  assert.match(html, /Сокол/);
  assert.match(html, /<iframe/);
  assert.match(html, /youtube\.com\/embed\/abc/);
  assert.match(html, /sandbox=/);
  instance.destroy();
});

test("editor refuses executable embeds and base64 images while keeping surrounding text", () => {
  const instance = editor(`<p>До</p><iframe src="https://example.org/embed/x"></iframe>
<img src="data:image/png;base64,AAAA"><p>После</p>`);
  const html = instance.getHTML();
  assert.doesNotMatch(html, /<iframe/);
  assert.doesNotMatch(html, /data:image/);
  assert.match(html, /До/);
  assert.match(html, /После/);
  instance.destroy();
});

test("editor can insert a table and a hider through real commands", () => {
  const instance = editor("<p>Текст</p>");
  assert.equal(instance.commands.insertTable({ rows: 2, cols: 2, withHeaderRow: true }), true);
  assert.match(instance.getHTML(), /<table/);
  assert.equal(instance.commands.insertHider(), true);
  assert.match(instance.getHTML(), /<details/);
  instance.destroy();
});

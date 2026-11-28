import assert from "node:assert/strict";
import test from "node:test";

import {
  draftFromArticle,
  isDirty,
  previewDocument,
  publicArticleUrl,
  revisionLabel,
  safeContentUrl,
  savePayload,
  statusLabel,
} from "../src/model.js";

const article = {
  id: 7,
  slug: "p49265990",
  title: "Первый турнир",
  body_html: "<p>История</p>",
  status: "published",
  revision: 3,
};

test("draft keeps the editable snapshot and an empty change note", () => {
  assert.deepEqual(draftFromArticle(article), {
    title: "Первый турнир",
    bodyHtml: "<p>История</p>",
    note: "",
  });
});

test("dirty state compares title, body and note with the loaded snapshot", () => {
  const draft = draftFromArticle(article);
  assert.equal(isDirty(draft, draftFromArticle(article)), false);
  assert.equal(isDirty({ ...draft, title: "Новое название" }, draft), true);
  assert.equal(isDirty({ ...draft, bodyHtml: "<p>Правка</p>" }, draft), true);
  assert.equal(isDirty({ ...draft, note: "уточнение" }, draft), true);
});

test("save payload always carries the optimistic-lock revision", () => {
  assert.deepEqual(
    savePayload({ title: " Статья ", bodyHtml: "<p>Текст</p>", note: " источник " }, 4),
    { title: "Статья", body_html: "<p>Текст</p>", note: "источник", expect: 4 },
  );
  assert.throws(() => savePayload(draftFromArticle(article), null), /ревизии/);
  assert.throws(() => savePayload({ ...draftFromArticle(article), title: " " }, 3), /название/);
});

test("content URLs allow web links and internal wiki links only", () => {
  assert.equal(safeContentUrl(" https://example.org/a?q=1 "), "https://example.org/a?q=1");
  assert.equal(safeContentUrl("/wiki/p49265990", { internal: true }), "/wiki/p49265990");
  for (const value of [
    "javascript:alert(1)", "data:text/html,<script>", "https://user:pass@example.org/",
    "https://example.org/a b", "//example.org/a", "/wiki\\p1",
  ]) {
    assert.equal(safeContentUrl(value, { internal: true }), "");
  }
});

test("embed URLs match the server host and path allowlist", () => {
  const allowed = [
    "https://www.youtube.com/embed/abc",
    "https://www.youtube-nocookie.com/embed/abc",
    "https://player.vk.com/video_ext.php?oid=1&vid=2",
    "https://vk.com/video_ext.php?oid=1&vid=2",
    "https://player.vimeo.com/video/123",
    "https://rutube.ru/play/embed/abc",
  ];
  for (const value of allowed) assert.equal(safeContentUrl(value, { embed: true }), value);
  for (const value of [
    "https://youtube.com/watch?v=abc", "https://player.vk.com/watch",
    "https://example.org/embed/abc", "https://rutube.ru/video/abc",
  ]) assert.equal(safeContentUrl(value, { embed: true }), "");
});

test("public links, status and revision labels use the article contract", () => {
  assert.equal(publicArticleUrl(article), "/wiki/p49265990.html");
  assert.equal(statusLabel("draft"), "Черновик");
  assert.equal(statusLabel("published"), "Опубликовано");
  assert.equal(statusLabel("unknown"), "Неизвестно");
  assert.equal(revisionLabel(3), "r.003");
});

test("preview escapes the title and blocks scripts in a sandboxed document", () => {
  const document = previewDocument('<img src=x onerror="alert(1)">', "<p>Текст</p>");
  assert.match(document, /&lt;img src=x onerror=&quot;alert\(1\)&quot;&gt;/);
  assert.match(document, /Content-Security-Policy/);
  assert.match(document, /script-src 'none'/);
  assert.match(document, /<p>Текст<\/p>/);
  assert.doesNotMatch(document, /<title><img/);
});

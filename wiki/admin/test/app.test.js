import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import "./setup.js";

globalThis.Event = window.Event;
globalThis.HTMLDialogElement = window.HTMLDialogElement;
window.HTMLDialogElement.prototype.showModal = function showModal() {
  this.open = true;
};
window.HTMLDialogElement.prototype.close = function close() {
  this.open = false;
};

const { mountWikiAdmin, resolveApiBase } = await import("../src/main.js");
const PAGE = readFileSync(new URL("../src/index.html", import.meta.url), "utf8");

test.afterEach(() => {
  window.history.replaceState(null, "", "/wiki/admin/");
});

function memoryStorage() {
  const values = new Map();
  return {
    getItem: (key) => values.get(key) || null,
    setItem: (key, value) => values.set(key, String(value)),
    removeItem: (key) => values.delete(key),
  };
}

function article(overrides = {}) {
  return {
    id: 7,
    legacy_id: 1007,
    slug: "p1007",
    title: "Сокол",
    source_format: "vk",
    legacy_source: "== Сокол ==\nТекст архива",
    legacy_metadata: { history: [{ length: 18, date: "2024-01-02" }] },
    body_html: "<p>Исходный текст</p>",
    body_text: "Исходный текст",
    media: {},
    view_url: "https://nekketsu.site/page-1007",
    status: "published",
    revision: 1,
    created_at: "2024-01-01T00:00:00Z",
    updated_at: "2024-01-02T00:00:00Z",
    published_at: "2024-01-02T00:00:00Z",
    has_published_revision: true,
    editor_name: "Лоровед",
    ...overrides,
  };
}

function response(body, status = 200) {
  return { ok: status < 400, status, json: async () => body };
}

async function eventually(predicate) {
  for (let attempt = 0; attempt < 50; attempt += 1) {
    if (predicate()) return;
    await new Promise((resolve) => setTimeout(resolve, 0));
  }
  assert.fail("условие не выполнилось после ожидания");
}

async function mount(fetch, options = {}) {
  document.body.innerHTML = PAGE;
  const storage = memoryStorage();
  const app = await mountWikiAdmin({
    root: document.getElementById("wiki-app"),
    fetch,
    storage,
    confirm: () => true,
    ...options,
  });
  return { app, storage };
}

test("login, catalog, save and publish use the current revision", async () => {
  let current = article();
  const requests = [];
  const fakeFetch = async (url, options = {}) => {
    const path = new URL(url).pathname;
    const body = options.body ? JSON.parse(options.body) : null;
    requests.push({ path, body, options });
    assert.equal(options.headers.Authorization, "Bearer test-token");
    if (path === "/api/wiki/articles") return response({ ok: true, total: 1, limit: 50, offset: 0, articles: [current] });
    if (path === "/api/wiki/articles/p1007") return response({ ok: true, article: current });
    if (path === "/api/wiki/articles/p1007/save") {
      assert.equal(body.expect, 1);
      current = article({ title: body.title, body_html: "<p>Сохранённый текст</p>", revision: 2, status: "draft", published_at: null });
      return response({ ok: true, article: current });
    }
    if (path === "/api/wiki/articles/p1007/publish") {
      assert.equal(body.expect, 2);
      current = article({ title: "Сокол", body_html: "<p>Сохранённый текст</p>", revision: 2 });
      return response({ ok: true, article: current });
    }
    assert.fail(`неожиданный запрос ${path}`);
  };
  const { app, storage } = await mount(fakeFetch);
  document.getElementById("editor-token").value = "test-token";
  document.getElementById("login-form").dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
  await eventually(() => document.getElementById("login-form").hidden);
  assert.equal(storage.getItem("nstEditorToken"), "test-token");
  assert.equal(document.querySelectorAll(".article-item").length, 1);

  document.querySelector(".article-button").click();
  await eventually(() => !document.getElementById("editor-pane").hidden);
  assert.equal(document.getElementById("article-title").value, "Сокол");
  assert.equal(app.editor.getHTML(), "<p>Исходный текст</p>");

  document.getElementById("article-title").value = "Сокол и команда";
  app.editor.commands.setContent("<p>Новый текст</p>");
  document.getElementById("save-button").click();
  await eventually(() => document.getElementById("notice").textContent.includes("сохранён"));
  assert.equal(document.getElementById("article-revision").textContent, "r.002");
  assert.equal(document.getElementById("article-status").textContent, "Черновик");
  assert.equal(document.getElementById("save-button").disabled, true);
  assert.equal(document.getElementById("publish-button").disabled, false);
  assert.equal(document.getElementById("public-link").hidden, false);

  document.getElementById("publish-button").click();
  await eventually(() => document.getElementById("notice").textContent.includes("Опубликовано"));
  assert.equal(document.getElementById("article-status").textContent, "Опубликовано");
  assert.equal(document.getElementById("public-link").hidden, false);
  assert.equal(requests.filter(({ path }) => path.endsWith("/save")).length, 1);
  assert.equal(requests.filter(({ path }) => path.endsWith("/publish")).length, 1);
  app.destroy();
});

test("empty article opens with a normalized clean baseline", async () => {
  const current = article({ body_html: "", body_text: "", status: "draft", published_at: null,
    has_published_revision: false });
  const fakeFetch = async (url) => {
    const path = new URL(url).pathname;
    if (path === "/api/wiki/articles") return response({ ok: true, total: 1, limit: 50, offset: 0,
      articles: [current] });
    if (path === "/api/wiki/articles/p1007") return response({ ok: true, article: current });
    assert.fail(`неожиданный запрос ${path}`);
  };
  const { app } = await mount(fakeFetch);
  document.getElementById("editor-token").value = "test-token";
  document.getElementById("login-form").dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
  await eventually(() => document.getElementById("login-form").hidden);
  document.querySelector(".article-button").click();
  await eventually(() => !document.getElementById("editor-pane").hidden);

  assert.equal(app.editor.getHTML(), "<p></p>");
  assert.equal(document.getElementById("dirty-state").dataset.dirty, "false");
  assert.equal(document.getElementById("dirty-state").textContent, "Изменений нет");
  assert.equal(document.getElementById("save-button").disabled, true);
  app.destroy();
});


test("history restores into a new revision and keeps the archive source read-only", async () => {
  let current = article({ revision: 3, body_html: "<p>Текущая версия</p>" });
  let restored = false;
  const fakeFetch = async (url, options = {}) => {
    const path = new URL(url).pathname;
    const body = options.body ? JSON.parse(options.body) : null;
    if (path === "/api/wiki/articles") return response({ ok: true, total: 1, limit: 50, offset: 0, articles: [current] });
    if (path === "/api/wiki/articles/p1007") return response({ ok: true, article: current });
    if (path === "/api/wiki/articles/p1007/revisions") {
      return response({ ok: true, revisions: [
        { ...current, note: "текущая" },
        { ...current, revision: 2, title: "Старое название", body_html: "<p>Версия для восстановления</p>", note: "правка" },
        { ...current, revision: 1, title: "Первое название", body_html: "<p>Первая версия</p>", note: "перенос" },
      ] });
    }
    if (path === "/api/wiki/articles/p1007/restore") {
      assert.deepEqual(body, { revision: 2, expect: 3 });
      restored = true;
      current = article({ revision: 4, title: "Старое название", body_html: "<p>Версия для восстановления</p>", status: "draft", published_at: null });
      return response({ ok: true, article: current });
    }
    assert.fail(`неожиданный запрос ${path}`);
  };
  const { app, storage } = await mount(fakeFetch);
  storage.setItem("nstEditorToken", "test-token");
  window.history.replaceState(null, "", "/wiki/admin/?article=p1007");
  app.destroy();
  const loaded = await mount(fakeFetch, { storage });
  await eventually(() => !document.getElementById("editor-pane").hidden);

  document.getElementById("history-button").click();
  await eventually(() => document.querySelectorAll(".revision-button").length === 3);
  const revisionButtons = document.querySelectorAll(".revision-button");
  revisionButtons[1].click();
  assert.equal(document.getElementById("restore-button").disabled, false);
  document.getElementById("restore-button").click();
  await eventually(() => restored && !document.getElementById("history-dialog").open);
  assert.equal(loaded.app.editor.getHTML(), "<p>Версия для восстановления</p>");
  assert.equal(document.getElementById("article-title").value, "Старое название");
  assert.equal(document.getElementById("article-revision").textContent, "r.004");

  document.getElementById("source-button").click();
  assert.equal(document.getElementById("legacy-source").value, "== Сокол ==\nТекст архива");
  assert.equal(document.getElementById("legacy-source").readOnly, true);
  assert.match(document.getElementById("legacy-metadata").textContent, /history/);
  loaded.app.destroy();
});

test("trash confirms deletion, keeps the article read-only and recovers it", async () => {
  let current = article();
  const requests = [];
  const confirmations = [];
  const fakeFetch = async (url, options = {}) => {
    const path = new URL(url).pathname;
    const body = options.body ? JSON.parse(options.body) : null;
    requests.push({ path, body });
    if (path === "/api/wiki/articles") {
      return response({ ok: true, total: current.deleted_at ? 0 : 1, limit: 50, offset: 0,
        articles: current.deleted_at ? [] : [current] });
    }
    if (path === "/api/wiki/articles/p1007") return response({ ok: true, article: current });
    if (path === "/api/wiki/articles/p1007/delete") {
      assert.deepEqual(body, { expect: 1 });
      current = article({ deleted_at: "2026-11-28T12:00:00Z", deleted_by: "Лоровед" });
      return response({ ok: true, article: current });
    }
    if (path === "/api/wiki/articles/p1007/recover") {
      assert.deepEqual(body, { expect: 1 });
      current = article({ deleted_at: null, deleted_by: null });
      return response({ ok: true, article: current });
    }
    assert.fail(`неожиданный запрос ${path}`);
  };
  const { app } = await mount(fakeFetch, { confirm: (message) => {
    confirmations.push(message);
    return true;
  } });
  document.getElementById("editor-token").value = "test-token";
  document.getElementById("login-form").dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
  await eventually(() => document.getElementById("login-form").hidden);
  document.querySelector(".article-button").click();
  await eventually(() => !document.getElementById("editor-pane").hidden);

  document.getElementById("delete-button").click();
  await eventually(() => document.getElementById("recover-button").hidden === false);
  assert.match(confirmations[0], /исходник и историю/i);
  assert.equal(document.getElementById("article-status").textContent, "В корзине");
  assert.equal(document.getElementById("article-status").dataset.status, "deleted");
  assert.equal(document.getElementById("article-title").readOnly, true);
  assert.equal(app.editor.isEditable, false);
  assert.equal(document.getElementById("delete-button").hidden, true);
  assert.equal(document.getElementById("save-button").hidden, true);
  assert.equal(document.getElementById("publish-button").hidden, true);
  assert.equal(document.getElementById("public-link").hidden, true);

  document.getElementById("recover-button").click();
  await eventually(() => document.getElementById("recover-button").hidden);
  assert.equal(document.getElementById("article-status").textContent, "Опубликовано");
  assert.equal(document.getElementById("article-title").readOnly, false);
  assert.equal(app.editor.isEditable, true);
  assert.equal(document.getElementById("delete-button").hidden, false);
  assert.equal(document.getElementById("public-link").hidden, false);
  assert.deepEqual(requests.filter(({ path }) => /\/(delete|recover)$/.test(path)).map(({ body }) => body), [
    { expect: 1 }, { expect: 1 },
  ]);
  app.destroy();
});

test("cancelled deletion leaves the article untouched", async () => {
  let deleted = false;
  const fakeFetch = async (url, options = {}) => {
    const path = new URL(url).pathname;
    if (path === "/api/wiki/articles") return response({ ok: true, total: 1, limit: 50, offset: 0, articles: [article()] });
    if (path === "/api/wiki/articles/p1007") return response({ ok: true, article: article() });
    if (path.endsWith("/delete")) deleted = true;
    assert.fail(`неожиданный запрос ${path}`);
  };
  const { app } = await mount(fakeFetch, { confirm: () => false });
  document.getElementById("editor-token").value = "test-token";
  document.getElementById("login-form").dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
  await eventually(() => document.getElementById("login-form").hidden);
  document.querySelector(".article-button").click();
  await eventually(() => !document.getElementById("editor-pane").hidden);
  document.getElementById("delete-button").click();
  assert.equal(deleted, false);
  assert.equal(document.getElementById("article-status").textContent, "Опубликовано");
  app.destroy();
});

test("API query cannot send the editor token to an unrelated host", () => {
  const location = new URL("https://nst.example/wiki/admin/");
  assert.equal(resolveApiBase("?api=https://nst.example/api-root", "", location), "https://nst.example/api-root");
  assert.equal(resolveApiBase("?api=http://127.0.0.1:8090", "", location), "http://127.0.0.1:8090");
  assert.throws(() => resolveApiBase("?api=https://other.example", "", location), /только на этот сайт/);
  assert.throws(() => resolveApiBase("?api=https://user:password@nst.example", "", location), /без логина/);
});

test("toolbar inserts safe internal links, linked images and embed video", async () => {
  const { app } = await mount(async (url) => {
    const path = new URL(url).pathname;
    if (path === "/api/wiki/articles") return response({ ok: true, total: 0, limit: 50, offset: 0, articles: [] });
    assert.fail(`неожиданный запрос ${path}`);
  });
  document.getElementById("editor-token").value = "test-token";
  document.getElementById("login-form").dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
  await eventually(() => document.getElementById("login-form").hidden);
  document.getElementById("new-article").click();

  for (const [command, url] of [
    ["link", "/wiki/p1007"],
    ["image", "https://images.example/photo.jpg"],
    ["video", "https://www.youtube.com/embed/abc"],
  ]) {
    document.querySelector(`[data-command="${command}"]`).click();
    document.getElementById("media-url").value = url;
    if (command === "image") document.getElementById("image-alt").value = "Сокол";
    document.getElementById("media-form").dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    assert.equal(document.getElementById("media-dialog").open, false);
  }
  const html = app.editor.getHTML();
  assert.match(html, /href="\/wiki\/p1007"/);
  assert.match(html, /src="https:\/\/images\.example\/photo\.jpg"/);
  assert.match(html, /alt="Сокол"/);
  assert.match(html, /youtube\.com\/embed\/abc/);
  assert.match(html, /sandbox=/);
  app.destroy();
});

test("new drafts reject executable media and guard unsaved navigation", async () => {
  const fakeFetch = async (url, options = {}) => {
    const path = new URL(url).pathname;
    if (path === "/api/wiki/articles" && !options.body) return response({ ok: true, total: 0, limit: 50, offset: 0, articles: [] });
    if (path === "/api/wiki/articles") {
      const body = JSON.parse(options.body);
      assert.equal(body.title, "Новая статья");
      return response({ ok: true, article: article({ id: 8, legacy_id: null, slug: "novaya-statya", title: body.title, body_html: body.body_html, source_format: "html", legacy_source: "", legacy_metadata: {}, status: "draft", revision: 1, published_at: null }) });
    }
    assert.fail(`неожиданный запрос ${path}`);
  };
  const { app } = await mount(fakeFetch);
  document.getElementById("editor-token").value = "test-token";
  document.getElementById("login-form").dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
  await eventually(() => document.getElementById("login-form").hidden);
  document.getElementById("new-article").click();
  document.getElementById("article-title").value = "Новая статья";
  app.editor.commands.setContent("<p>Черновик</p>");
  assert.equal(document.getElementById("dirty-state").dataset.dirty, "true");

  document.querySelector('[data-command="video"]').click();
  document.getElementById("media-url").value = "javascript:alert(1)";
  document.getElementById("media-form").dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
  assert.equal(document.getElementById("media-error").hidden, false);
  assert.doesNotMatch(app.editor.getHTML(), /iframe|javascript:/);
  document.getElementById("media-dialog").close();

  const navigation = new Event("beforeunload", { bubbles: true, cancelable: true });
  window.dispatchEvent(navigation);
  assert.equal(navigation.defaultPrevented, true);

  document.getElementById("create-button").click();
  await eventually(() => document.getElementById("notice").textContent.includes("создан"));
  assert.equal(document.getElementById("article-slug").value, "novaya-statya");
  assert.equal(document.getElementById("article-slug").readOnly, true);
  assert.equal(document.getElementById("dirty-state").dataset.dirty, "false");
  app.destroy();
});

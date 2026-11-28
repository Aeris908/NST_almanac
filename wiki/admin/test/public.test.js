import assert from "node:assert/strict";
import test from "node:test";

import "./setup.js";

globalThis.Event = window.Event;

const { filterArticles, mountWikiSearch } = await import("../../assets/wiki.js");

function article(slug, title, text) {
  return {
    slug,
    title,
    text,
    url: `/wiki/${slug}.html`,
    excerpt: text,
    published_at: "2026-01-02 00:00:00",
    revision: 1,
    hash: "abcdef1234567890",
  };
}

function page() {
  document.body.innerHTML = `
    <main id="wiki-search" data-search-url="search-index.json">
      <label>Поиск <input id="wiki-query" type="search"></label>
      <select id="wiki-sort"><option value="title">По названию</option><option value="updated">По дате</option></select>
      <button id="wiki-reset" type="button">Сбросить</button>
      <p id="wiki-count" role="status"></p>
      <div id="wiki-results"></div>
      <p id="wiki-empty" hidden>Ничего не найдено.</p>
      <button id="wiki-more" type="button" hidden>Показать ещё</button>
    </main>`;
  return document.getElementById("wiki-search");
}

test("public search folds Cyrillic and treats percent and underscore literally", () => {
  const items = [article("one", "100%_Чай", "Первый текст"), article("two", "100X Чай", "Второй текст")];
  assert.deepEqual(filterArticles(items, "100%_чай", "title").map(({ slug }) => slug), ["one"]);
  assert.deepEqual(filterArticles(items, "ЧАЙ", "title").map(({ slug }) => slug), ["one", "two"]);
  assert.deepEqual(filterArticles(items, "второй", "title").map(({ slug }) => slug), ["two"]);
});

test("mounted public search renders text safely, syncs the URL and resets", async () => {
  page();
  const items = [
    article("one", '<img src=x onerror="alert(1)">', "Опасный <strong>текст</strong>"),
    article("two", "Вторая статья", "Другой текст"),
  ];
  const app = await mountWikiSearch({
    root: document.getElementById("wiki-search"),
    fetch: async () => ({ ok: true, json: async () => items }),
    location: window.location,
    history: window.history,
  });
  assert.equal(document.querySelectorAll("#wiki-results a").length, 2);
  assert.equal(document.querySelector("#wiki-results img"), null);
  assert.match(document.querySelector("#wiki-results").textContent, /<img src=x/);
  assert.match(document.querySelector("#wiki-results").textContent, /<strong>текст<\/strong>/);

  const input = document.getElementById("wiki-query");
  input.value = "вторая";
  input.dispatchEvent(new Event("input", { bubbles: true }));
  assert.equal(document.querySelectorAll("#wiki-results a").length, 1);
  assert.match(document.getElementById("wiki-count").textContent, /1/);
  assert.equal(new URL(window.location.href).searchParams.get("q"), "вторая");

  document.getElementById("wiki-reset").click();
  assert.equal(input.value, "");
  assert.equal(new URL(window.location.href).searchParams.has("q"), false);
  assert.equal(document.querySelectorAll("#wiki-results a").length, 2);
  app.destroy();
});

test("invalid search URLs do not consume pagination slots", async () => {
  page();
  const items = [
    { ...article("bad", "A — invalid", "invalid"), url: "https://other.example/wiki/bad.html" },
    ...Array.from({ length: 50 }, (_, index) => article(`valid-${index}`, `B ${index}`, "valid")),
  ];
  const app = await mountWikiSearch({
    root: document.getElementById("wiki-search"),
    fetch: async () => ({ ok: true, json: async () => items }),
    location: window.location,
    history: window.history,
  });
  const links = [...document.querySelectorAll("#wiki-results a")];
  assert.equal(links.length, 50);
  assert.ok(links.every((link) => /^\/wiki\/valid-\d+\.html$/.test(link.getAttribute("href"))));
  assert.match(document.getElementById("wiki-count").textContent, /50/);
  assert.equal(document.getElementById("wiki-more").hidden, true);
  app.destroy();
});


test("empty public search explains the result and failed loading keeps server HTML", async () => {
  page();
  document.getElementById("wiki-results").innerHTML = '<a href="/wiki/server.html">Серверная выдача</a>';
  const app = await mountWikiSearch({
    root: document.getElementById("wiki-search"),
    fetch: async () => ({ ok: false, status: 503 }),
    location: window.location,
    history: window.history,
  });
  assert.equal(document.querySelector("#wiki-results a").getAttribute("href"), "/wiki/server.html");
  assert.match(document.getElementById("wiki-count").textContent, /Не удалось обновить поиск/);
  document.getElementById("wiki-query").value = "запрос";
  document.getElementById("wiki-query").dispatchEvent(new Event("input", { bubbles: true }));
  assert.equal(document.querySelector("#wiki-results a").getAttribute("href"), "/wiki/server.html");
  app.destroy();

  const empty = await mountWikiSearch({
    root: document.getElementById("wiki-search"),
    fetch: async () => ({ ok: true, json: async () => [] }),
    location: window.location,
    history: window.history,
  });
  document.getElementById("wiki-query").value = "нет";
  document.getElementById("wiki-query").dispatchEvent(new Event("input", { bubbles: true }));
  assert.equal(document.getElementById("wiki-empty").hidden, false);
  empty.destroy();
});

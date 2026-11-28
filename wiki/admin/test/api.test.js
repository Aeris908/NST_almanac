import assert from "node:assert/strict";
import test from "node:test";

import { WikiApi } from "../src/api.js";

function response(payload, { ok = true, status = 200 } = {}) {
  return new Response(JSON.stringify(payload), {
    ok,
    status,
    headers: { "Content-Type": "application/json" },
  });
}

test("article list encodes search and pagination without changing literal percent signs", async () => {
  const calls = [];
  const api = new WikiApi({
    base: "http://127.0.0.1:8090",
    token: "secret",
    fetch: async (url, init) => {
      calls.push({ url: String(url), init });
      return response({ total: 0, articles: [] });
    },
  });
  await api.list({ q: "100%_ чемпионат", status: "draft", limit: 50, offset: 100 });
  const parsed = new URL(calls[0].url);
  assert.equal(parsed.pathname, "/api/wiki/articles");
  assert.equal(parsed.searchParams.get("q"), "100%_ чемпионат");
  assert.equal(parsed.searchParams.get("status"), "draft");
  assert.equal(parsed.searchParams.get("limit"), "50");
  assert.equal(parsed.searchParams.get("offset"), "100");
  assert.equal(calls[0].init.headers.Authorization, "Bearer secret");
});

test("save sends the complete revision guard and ignores a client editor field", async () => {
  let sent;
  const api = new WikiApi({
    base: "",
    token: "secret",
    fetch: async (url, init) => {
      sent = { url: String(url), init };
      return response({ article: { id: 1 } });
    },
  });
  const payload = { title: "Текст", body_html: "<p>Текст</p>", note: "", expect: 4, editor: "чужой" };
  await api.save("p123", payload);
  assert.equal(sent.url, "/api/wiki/articles/p123/save");
  assert.equal(sent.init.method, "POST");
  assert.deepEqual(JSON.parse(sent.init.body), payload);
});

test("delete and recover send the current revision guard", async () => {
  const calls = [];
  const api = new WikiApi({
    token: "secret",
    fetch: async (url, init) => {
      calls.push({ url: String(url), init });
      return response({ article: { id: 7 } });
    },
  });
  await api.delete("p123", 4);
  await api.recover("p123", 4);
  assert.deepEqual(calls.map(({ url }) => url), [
    "/api/wiki/articles/p123/delete",
    "/api/wiki/articles/p123/recover",
  ]);
  for (const { init } of calls) {
    assert.equal(init.method, "POST");
    assert.deepEqual(JSON.parse(init.body), { expect: 4 });
  }
});

test("API errors preserve the server explanation and non-JSON failures stay readable", async () => {
  const api = new WikiApi({
    base: "",
    token: "secret",
    fetch: async () => response({ ok: false, error: "статья уже изменилась" }, { ok: false, status: 400 }),
  });
  await assert.rejects(api.list({}), /статья уже изменилась/);

  const broken = new WikiApi({
    base: "",
    token: "secret",
    fetch: async () => new Response("не JSON", { status: 502 }),
  });
  await assert.rejects(broken.list({}), /сервер ответил не JSON/);
});

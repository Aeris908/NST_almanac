"""Лёгкий каталог вики, ленивый полнотекстовый поиск и повтор после ошибки."""

import hashlib
import json
import shutil
import sqlite3
import subprocess
from pathlib import Path

import pytest

import build_wiki

ROOT = Path(__file__).resolve().parent.parent
FULLTEXT_MARKER = "МАРКЕР-ПОЛНОГО-ТЕКСТА-ТОЛЬКО-В-КОНЦЕ"


@pytest.fixture
def wiki_snapshot(tmp_path):
    """Минимальный независимый snapshot с опубликованными и приватными ревизиями."""
    path = tmp_path / "wiki.db"
    with sqlite3.connect(path) as con:
        con.executescript("""
            create table wiki_articles (id integer primary key, slug text, deleted_at text);
            create table wiki_revisions (
                article_id integer, revision integer, title text, body_html text, published_at text
            );
        """)
        con.executemany("insert into wiki_articles values (?, ?, ?)", [
            (1, "long-article", None), (2, "empty", None), (3, "edited", None),
            (4, "draft", None), (5, "deleted", "2026-12-01"),
        ])
        con.executemany("insert into wiki_revisions values (?, ?, ?, ?, ?)", [
            (1, 1, "Длинная статья", "<p>" + "Архивный фрагмент. " * 200
             + FULLTEXT_MARKER + "</p>", "2026-12-01 10:00:00"),
            (2, 1, "Пустая статья", "", "2026-12-01 10:00:00"),
            (3, 1, "Опубликованная статья", "<p>Опубликованный текст</p>", "2026-11-01 10:00:00"),
            (3, 2, "СЕКРЕТ правки", "<p>СЕКРЕТ черновика</p>", None),
            (4, 1, "СЕКРЕТ новой статьи", "<p>СЕКРЕТ новой статьи</p>", None),
            (5, 1, "СЕКРЕТ корзины", "<p>СЕКРЕТ корзины</p>", "2026-11-01 10:00:00"),
        ])
    return path


def _tree_bytes(directory):
    return {path.relative_to(directory).as_posix(): path.read_bytes()
            for path in directory.rglob("*") if path.is_file()}


def test_catalog_excludes_fulltext_and_preserves_public_metadata(wiki_snapshot, tmp_path):
    before = hashlib.sha256(wiki_snapshot.read_bytes()).hexdigest()
    output = tmp_path / "wiki"
    assert build_wiki.main(wiki_snapshot, output) == {"articles": 3, "empty": 1}
    catalog_bytes = (output / "catalog-index.json").read_bytes()
    search_bytes = (output / "search-index.json").read_bytes()
    catalog = json.loads(catalog_bytes)
    search = json.loads(search_bytes)

    assert catalog == [{key: value for key, value in item.items() if key != "text"} for item in search]
    assert all("text" not in item and len(item["excerpt"]) <= 220 for item in catalog)
    assert FULLTEXT_MARKER not in catalog_bytes.decode("utf-8")
    assert FULLTEXT_MARKER not in (output / "index.html").read_text(encoding="utf-8")
    assert FULLTEXT_MARKER in search_bytes.decode("utf-8")
    assert len(catalog_bytes) < len(search_bytes) / 2
    assert "СЕКРЕТ" not in b"".join(_tree_bytes(output).values()).decode("utf-8")
    assert hashlib.sha256(wiki_snapshot.read_bytes()).hexdigest() == before


def test_server_directory_keeps_every_article_link_but_only_first_fifty_cards():
    items = [{
        "slug": f"p{i}", "title": f"Статья <{i}>", "excerpt": f"Выдержка {i}!",
        "published_date": "2026-01-01", "display_date": "1 января 2026",
        "revision": 1, "hash": "1" * 64,
    } for i in range(120)]
    markup = build_wiki._initial_catalog(items)
    assert markup.count('class="wiki-result-card"') == 50
    assert "Остальные статьи (70)" in markup
    assert "Выдержка 49!" in markup and "Выдержка 50!" not in markup
    for i in range(len(items)):
        assert markup.count(f'href="/wiki/p{i}.html"') == 1
        assert f"Статья &lt;{i}&gt;" in markup
    assert "<details" not in build_wiki._initial_catalog(items[:50])
    assert build_wiki._initial_catalog([]) == ""


def test_both_indexes_are_managed_and_deterministic(wiki_snapshot, tmp_path):
    output = tmp_path / "wiki"
    build_wiki.main(wiki_snapshot, output)
    before = _tree_bytes(output)
    manifest = json.loads(before[build_wiki.MANIFEST_NAME])
    assert manifest["version"] == 1
    assert {"catalog-index.json", "search-index.json"} <= set(manifest["files"])
    assert set(manifest["files"]) == set(before) - {build_wiki.MANIFEST_NAME}
    build_wiki.main(wiki_snapshot, output)
    assert _tree_bytes(output) == before


def test_old_manifest_can_gain_the_catalog_without_touching_assets(wiki_snapshot, tmp_path):
    output = tmp_path / "wiki"
    (output / "assets").mkdir(parents=True)
    (output / "assets/wiki.js").write_text("чужой исходный asset", encoding="utf-8")
    (output / "index.html").write_text("прежняя страница", encoding="utf-8")
    (output / "search-index.json").write_text("[]", encoding="utf-8")
    (output / build_wiki.MANIFEST_NAME).write_text(json.dumps({
        "version": 1, "files": ["index.html", "search-index.json"],
    }), encoding="utf-8")

    build_wiki.main(wiki_snapshot, output)

    assert (output / "catalog-index.json").exists()
    assert (output / "assets/wiki.js").read_text(encoding="utf-8") == "чужой исходный asset"


def test_unowned_catalog_is_not_overwritten(wiki_snapshot, tmp_path):
    output = tmp_path / "wiki"
    output.mkdir()
    (output / "catalog-index.json").write_text("чужой каталог", encoding="utf-8")
    before = _tree_bytes(output)
    with pytest.raises(ValueError, match="не принадлежит"):
        build_wiki.main(wiki_snapshot, output)
    assert _tree_bytes(output) == before


def test_catalog_and_fulltext_roll_back_together(wiki_snapshot, tmp_path, monkeypatch):
    output = tmp_path / "wiki"
    build_wiki.main(wiki_snapshot, output)
    before = _tree_bytes(output)
    original_replace = Path.replace

    def fail_search(path, target):
        if Path(target) == output / "search-index.json":
            raise OSError("проверочный отказ полнотекстового индекса")
        return original_replace(path, target)

    monkeypatch.setattr(Path, "replace", fail_search)
    with pytest.raises(OSError, match="проверочный отказ"):
        build_wiki._write_output(output, {
            "catalog-index.json": "новый каталог", "search-index.json": "новый полный индекс",
        })
    assert _tree_bytes(output) == before


@pytest.mark.parametrize("name", ["../catalog-index.json", "catalog-index.json/evil", "fulltext.json"])
def test_catalog_does_not_widen_manifest_to_arbitrary_files(tmp_path, name):
    (tmp_path / build_wiki.MANIFEST_NAME).write_text(json.dumps({
        "version": 1, "files": [name],
    }), encoding="utf-8")
    with pytest.raises(ValueError, match="небезопасные"):
        build_wiki._owned_files(tmp_path)


NODE_TESTS = r"""
import assert from "node:assert/strict";
import test from "node:test";

// Минимальный DOM проверяет настоящий модуль без браузера, сети и npm-зависимостей.
class Element {
  constructor(tag = "div") {
    this.tag = tag;
    this.children = [];
    this.listeners = new Map();
    this.attributes = new Map();
    this.value = "";
    this.hidden = false;
    this.disabled = false;
    this._text = "";
  }
  set textContent(value) { this._text = String(value); this.children = []; }
  get textContent() { return this._text + this.children.map(child => child.textContent).join(""); }
  set innerHTML(_) { throw new Error("Поиск не должен использовать innerHTML"); }
  append(...children) {
    for (const child of children) {
      if (child.tag === "fragment") this.append(...child.children);
      else this.children.push(child);
    }
  }
  replaceChildren(...children) { this.children = []; this._text = ""; this.append(...children); }
  setAttribute(name, value) { this.attributes.set(name, value); }
  addEventListener(name, callback) {
    if (!this.listeners.has(name)) this.listeners.set(name, new Set());
    this.listeners.get(name).add(callback);
  }
  removeEventListener(name, callback) { this.listeners.get(name)?.delete(callback); }
  async fire(name) {
    const calls = [...(this.listeners.get(name) || [])].map(callback => callback({ type: name }));
    await Promise.all(calls);
  }
}

const fulltext = Array.from({ length: 120 }, (_, index) => ({
  slug: `p${index}`, url: `/wiki/p${index}.html`, title: `Статья ${String(index).padStart(3, "0")}`,
  excerpt: "Краткая карточка", text: `Полный хвост ${index} ${index % 2 ? "%" : "_"}`,
  published_at: `2026-12-${String(index % 28 + 1).padStart(2, "0")} 10:00:00`,
  revision: 1, hash: "a".repeat(64),
}));
const catalog = fulltext.map(({ text, ...metadata }) => metadata);
const response = items => ({ ok: true, json: async () => items });
function deferred() {
  let resolve, reject;
  const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}

function fixture({ href = "https://example.test/wiki/index.html?keep=1#catalog-title", fetch } = {}) {
  const view = new Element("window");
  const location = { href };
  const history = {
    replaceState(_, __, value) { location.href = new URL(value, location.href).href; },
  };
  const document = {
    defaultView: view,
    createElement: tag => new Element(tag),
    createDocumentFragment: () => new Element("fragment"),
  };
  view.location = location;
  view.history = history;
  const root = new Element();
  root.ownerDocument = document;
  root.dataset = { catalogUrl: "catalog-index.json", searchUrl: "search-index.json" };
  const controls = Object.fromEntries([
    "query", "sort", "reset", "count", "results", "empty", "more", "retry",
  ].map(name => [name, new Element()]));
  root.querySelector = selector => controls[selector.replace("#wiki-", "")];
  controls.sort.value = "title";
  controls.more.hidden = true;
  controls.retry.hidden = true;
  const serverCard = new Element("article");
  serverCard.textContent = "Серверный каталог";
  controls.results.append(serverCard);
  const requests = [];
  const fetcher = (url, options) => {
    requests.push({ url, options });
    return fetch ? fetch(url, options) : Promise.resolve(response(
      url === "catalog-index.json" ? catalog : fulltext));
  };
  return {
    root, ...controls, view, location, requests,
    mount: () => mountWikiSearch({ root, fetch: fetcher }),
  };
}

test("NFKC, буквальные %/_ и каталог без поля text", () => {
  assert.equal(filterArticles([{ title: "Полноширинный ＮＳＴ", text: "текст%_" }], "nst").length, 1);
  assert.equal(filterArticles(fulltext, "%").length, 60);
  assert.equal(filterArticles(fulltext, "_").length, 60);
  assert.equal(filterArticles(fulltext, "%_").length, 0);
  assert.equal(filterArticles(catalog, "undefined").length, 0);
});

test("bootstrap, сортировка и пагинация не загружают полный текст", async () => {
  const f = fixture();
  await f.mount();
  assert.deepEqual(f.requests.map(item => item.url), ["catalog-index.json"]);
  assert.equal(f.results.children.length, 50);
  assert.equal(f.count.textContent, "Найдено: 120");
  const firstCard = f.results.children[0];
  await f.more.fire("click");
  assert.equal(f.results.children.length, 100);
  assert.equal(f.results.children[0], firstCard, "existing cards and links are not replaced");
  await f.more.fire("click");
  assert.equal(f.results.children.length, 120);
  assert.equal(f.more.hidden, true);
  f.sort.value = "updated";
  await f.sort.fire("change");
  assert.equal(f.results.children.length, 50);
  const dates = f.results.children.map(card => card.children[2].children[0].dateTime);
  assert.deepEqual(dates, [...dates].sort().reverse());
  f.query.value = "   ";
  await f.query.fire("input");
  assert.equal(new URL(f.location.href).searchParams.has("q"), false);
  assert.equal(f.requests.length, 1);
});

test("deep link, поиск по телу, reset и кеш обоих индексов", async () => {
  const f = fixture({ href: "https://example.test/wiki/index.html?q=%25&keep=1#catalog-title" });
  await f.mount();
  assert.deepEqual(f.requests.map(item => item.url), ["search-index.json"]);
  assert.equal(f.query.value, "%");
  assert.equal(f.count.textContent, "Найдено: 60");
  assert.equal(f.results.children.length, 50);
  await f.more.fire("click");
  assert.equal(f.results.children.length, 60);
  await f.reset.fire("click");
  assert.equal(f.results.children.length, 50);
  assert.equal(f.count.textContent, "Найдено: 120");
  assert.equal(f.sort.value, "title");
  const url = new URL(f.location.href);
  assert.equal(url.searchParams.has("q"), false);
  assert.equal(url.searchParams.get("keep"), "1");
  assert.equal(url.hash, "#catalog-title");
  f.query.value = "ХВОСТ 119";
  await f.query.fire("input");
  assert.equal(f.count.textContent, "Найдено: 1");
  assert.match(f.results.textContent, /Статья 119/);
  assert.equal(new URL(f.location.href).searchParams.get("q"), "ХВОСТ 119");
  assert.deepEqual(f.requests.map(item => item.url), ["search-index.json", "catalog-index.json"]);
});

test("быстрый ввод делит один запрос и рендерит только последний q", async () => {
  const pending = deferred();
  const f = fixture({ fetch: url => url === "catalog-index.json"
    ? Promise.resolve(response(catalog)) : pending.promise });
  await f.mount();
  f.query.value = "несуществующий текст";
  const first = f.query.fire("input");
  f.query.value = "хвост 119";
  const last = f.query.fire("input");
  assert.equal(f.requests.length, 2);
  pending.resolve(response(fulltext));
  await Promise.all([first, last]);
  assert.equal(f.count.textContent, "Найдено: 1");
  assert.match(f.results.textContent, /Статья 119/);
  assert.equal(f.root.attributes.get("aria-busy"), "false");
});

for (const outcome of ["успех", "ошибка"]) {
  test(`reset не перезаписывается после позднего ответа: ${outcome}`, async () => {
    const pending = deferred();
    const f = fixture({ fetch: url => url === "catalog-index.json"
      ? Promise.resolve(response(catalog)) : pending.promise });
    await f.mount();
    f.query.value = "хвост 119";
    const search = f.query.fire("input");
    await f.reset.fire("click");
    assert.equal(f.count.textContent, "Найдено: 120");
    if (outcome === "успех") pending.resolve(response(fulltext));
    else pending.reject(new Error("сеть недоступна"));
    await search;
    assert.equal(f.count.textContent, "Найдено: 120");
    assert.equal(f.results.children.length, 50);
    assert.equal(f.retry.hidden, true);
    assert.equal(f.root.attributes.get("aria-busy"), "false");
    assert.equal(new URL(f.location.href).searchParams.has("q"), false);
  });
}

const failures = {
  сеть: () => { throw new Error("сеть недоступна"); },
  HTTP: () => ({ ok: false, status: 503 }),
  JSON: () => ({ ok: true, json: async () => { throw new SyntaxError("не JSON"); } }),
  формат: () => response({ articles: [] }),
};
for (const [name, fail] of Object.entries(failures)) {
  test(`ошибка fulltext (${name}) сохраняет каталог; повтор не использует rejected promise`, async () => {
    let searches = 0;
    const f = fixture({ fetch: async url => {
      if (url === "catalog-index.json") return response(catalog);
      return ++searches === 1 ? fail() : response(fulltext);
    } });
    await f.mount();
    const previous = [...f.results.children];
    f.query.value = "хвост 119";
    await f.query.fire("input");
    assert.deepEqual(f.results.children, previous);
    assert.equal(f.retry.hidden, false);
    assert.equal(f.query.disabled, false);
    assert.equal(f.sort.disabled, false);
    assert.equal(f.reset.disabled, false);
    assert.equal(f.root.attributes.get("aria-busy"), "false");
    assert.equal(new URL(f.location.href).searchParams.get("q"), "хвост 119");
    await f.retry.fire("click");
    assert.equal(f.count.textContent, "Найдено: 1");
    assert.equal(f.retry.hidden, true);
    assert.equal(f.requests.length, 3);
    assert.equal(searches, 2);
    await f.reset.fire("click");
    assert.equal(f.count.textContent, "Найдено: 120");
    assert.equal(f.requests.length, 3);
  });
}

test("ошибка каталога сохраняет SSR и допускает повтор без загрузки fulltext", async () => {
  let calls = 0;
  const f = fixture({ fetch: async () => {
    if (++calls === 1) throw new Error("сеть недоступна");
    return response(catalog);
  } });
  await f.mount();
  assert.equal(f.results.textContent, "Серверный каталог");
  assert.equal(f.retry.hidden, false);
  assert.match(f.count.textContent, /Показана версия страницы/);
  await f.retry.fire("click");
  assert.equal(f.count.textContent, "Найдено: 120");
  assert.equal(f.retry.hidden, true);
  assert.deepEqual(f.requests.map(item => item.url), ["catalog-index.json", "catalog-index.json"]);
});

test("ошибка deep link допускает reset и новую попытку поиска", async () => {
  let attempts = 0;
  const f = fixture({ href: "https://example.test/wiki/index.html?q=хвост%20119", fetch: async url => {
    if (url === "catalog-index.json") return response(catalog);
    if (++attempts === 1) throw new Error("сеть недоступна");
    return response(fulltext);
  } });
  await f.mount();
  assert.equal(f.results.textContent, "Серверный каталог");
  assert.equal(f.retry.hidden, false);
  await f.reset.fire("click");
  assert.equal(f.count.textContent, "Найдено: 120");
  assert.equal(f.retry.hidden, true);
  f.query.value = "хвост 119";
  await f.query.fire("input");
  assert.equal(f.count.textContent, "Найдено: 1");
  assert.equal(attempts, 2);
});

test("небезопасные URL отфильтрованы до пагинации, заголовки остаются текстом", async () => {
  const unsafe = Array.from({ length: 60 }, (_, index) => ({
    title: `Опасная ${index}`, url: "javascript:alert(1)", text: "текст",
  }));
  const safe = catalog.map(item => ({ ...item, excerpt: "" }));
  safe[0].title = "<img src=x onerror=alert(1)>";
  const f = fixture({ fetch: async () => response([null, {}, ...unsafe, ...safe]) });
  await f.mount();
  assert.equal(f.count.textContent, "Найдено: 120");
  assert.equal(f.results.children.length, 50);
  assert.match(f.results.textContent, /<img src=x onerror=alert\(1\)>/);
  for (const card of f.results.children) {
    assert.match(card.children[0].children[0].href, /^\/wiki\/p\d+\.html$/);
  }
});

test("popstate восстанавливает q и использует индексы по требованию", async () => {
  const f = fixture();
  await f.mount();
  f.location.href = "https://example.test/wiki/index.html?q=хвост%20119";
  await f.view.fire("popstate");
  assert.equal(f.query.value, "хвост 119");
  assert.equal(f.count.textContent, "Найдено: 1");
  f.location.href = "https://example.test/wiki/index.html";
  await f.view.fire("popstate");
  assert.equal(f.query.value, "");
  assert.equal(f.count.textContent, "Найдено: 120");
  assert.equal(f.requests.length, 2);
});

test("destroy снимает обработчики, отменяет запрос и запрещает поздний рендер", async () => {
  const pending = deferred();
  const f = fixture({ fetch: url => url === "catalog-index.json"
    ? Promise.resolve(response(catalog)) : pending.promise });
  const handle = await f.mount();
  f.query.value = "хвост 119";
  const search = f.query.fire("input");
  const previous = f.results.textContent;
  handle.destroy();
  assert.equal(f.requests[1].options.signal.aborted, true);
  assert.equal(f.view.listeners.get("popstate").size, 0);
  for (const [control, event] of [[f.query, "input"], [f.sort, "change"],
    [f.more, "click"], [f.reset, "click"], [f.retry, "click"]]) {
    assert.equal(control.listeners.get(event).size, 0);
  }
  pending.resolve(response(fulltext));
  await search;
  assert.equal(f.results.textContent, previous);
  await f.query.fire("input");
  assert.equal(f.requests.length, 2);
});
"""


def test_real_client_lazy_loading_and_recovery_in_node(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("node не установлен: клиентские сценарии не выполнены")
    source = (ROOT / "wiki/assets/wiki.js").read_bytes()
    module = tmp_path / "wiki-client.mjs"
    module.write_bytes(source)
    module_url = module.as_uri()
    script = tmp_path / "wiki-lazy-search.test.mjs"
    script.write_text("const { mountWikiSearch, filterArticles } = await import("
                      + json.dumps(module_url) + ");\n" + NODE_TESTS, encoding="utf-8")
    result = subprocess.run([node, "--test", str(script)], cwd=ROOT, capture_output=True,
                            text=True, encoding="utf-8", timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    print(result.stdout)

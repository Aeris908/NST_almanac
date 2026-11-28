const PAGE_SIZE = 50;
const ARTICLE_URL = /^\/wiki\/[a-z0-9]+(?:-[a-z0-9]+)*\.html$/;

function fold(value) {
  return String(value || "").normalize("NFKC").toLocaleLowerCase("ru-RU");
}

export function filterArticles(items, query, sort = "title") {
  const needle = fold(query).trim();
  const found = items.filter((item) => !needle
    || fold(`${item.title} ${item.text}`).includes(needle));
  return found.sort((left, right) => {
    if (sort === "updated") {
      return String(right.published_at || "").localeCompare(String(left.published_at || ""));
    }
    return fold(left.title).localeCompare(fold(right.title), "ru-RU");
  });
}

function resultCard(document, item) {
  const card = document.createElement("article");
  card.className = "wiki-result-card";

  const heading = document.createElement("h3");
  const link = document.createElement("a");
  link.href = item.url;
  link.textContent = item.title;
  heading.append(link);

  const excerpt = document.createElement("p");
  excerpt.className = "wiki-result-excerpt";
  excerpt.textContent = item.excerpt || item.text.slice(0, 220);

  const meta = document.createElement("div");
  meta.className = "wiki-result-meta";
  const published = document.createElement("time");
  published.dateTime = String(item.published_at || "").slice(0, 10);
  published.textContent = published.dateTime;
  const revision = document.createElement("span");
  revision.textContent = `r.${String(item.revision).padStart(3, "0")}`;
  const fingerprint = document.createElement("span");
  fingerprint.className = "wiki-fingerprint";
  fingerprint.title = item.hash;
  fingerprint.textContent = String(item.hash || "").slice(0, 12);
  meta.append(published, revision, fingerprint);
  card.append(heading, excerpt, meta);
  return card;
}

export async function mountWikiSearch(options = {}) {
  const root = options.root;
  if (!root) throw new Error("Не найден блок публичного поиска");
  const document = root.ownerDocument;
  const location = options.location || window.location;
  const history = options.history || window.history;
  const fetcher = options.fetch || globalThis.fetch?.bind(globalThis);
  const input = root.querySelector("#wiki-query");
  const sort = root.querySelector("#wiki-sort");
  const reset = root.querySelector("#wiki-reset");
  const count = root.querySelector("#wiki-count");
  const results = root.querySelector("#wiki-results");
  const empty = root.querySelector("#wiki-empty");
  const more = root.querySelector("#wiki-more");
  if (!fetcher) throw new Error("Браузер не поддерживает загрузку поискового индекса");

  let articles = [];
  let visible = PAGE_SIZE;
  let ready = false;
  let destroyed = false;
  const controller = new AbortController();

  function syncUrl() {
    const url = new URL(location.href);
    const query = input.value.trim();
    if (query) url.searchParams.set("q", query);
    else url.searchParams.delete("q");
    history.replaceState(null, "", `${url.pathname}${url.search}${url.hash}`);
  }

  function render() {
    if (!ready) return;
    const filtered = filterArticles(articles, input.value, sort.value)
      .filter((item) => ARTICLE_URL.test(item.url));
    const shown = filtered.slice(0, visible);
    const fragment = document.createDocumentFragment();
    for (const item of shown) fragment.append(resultCard(document, item));
    results.replaceChildren(fragment);
    count.textContent = `Найдено: ${filtered.length}`;
    empty.hidden = filtered.length !== 0;
    more.hidden = visible >= filtered.length;
    more.textContent = `Показать ещё`;
  }

  function update() {
    if (!ready) return;
    visible = PAGE_SIZE;
    syncUrl();
    render();
  }

  const onInput = () => update();
  const onSort = () => update();
  const onReset = () => {
    input.value = "";
    sort.value = "title";
    update();
  };
  const onMore = () => {
    if (!ready) return;
    visible += PAGE_SIZE;
    render();
  };
  input.addEventListener("input", onInput);
  sort.addEventListener("change", onSort);
  reset.addEventListener("click", onReset);
  more.addEventListener("click", onMore);

  input.value = new URL(location.href).searchParams.get("q") || "";
  root.setAttribute("aria-busy", "true");
  try {
    const response = await fetcher(root.dataset.searchUrl, { signal: controller.signal });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const loaded = await response.json();
    if (!Array.isArray(loaded)) throw new Error("Поисковый индекс должен быть списком");
    if (destroyed) return { destroy() {} };
    articles = loaded;
    ready = true;
    root.setAttribute("aria-busy", "false");
    render();
  } catch (error) {
    if (destroyed || error.name === "AbortError") return { destroy() {} };
    root.setAttribute("aria-busy", "false");
    input.disabled = true;
    sort.disabled = true;
    reset.disabled = true;
    more.disabled = true;
    count.textContent = "Не удалось обновить поиск. Показана версия страницы.";
  }

  return {
    destroy() {
      destroyed = true;
      controller.abort();
      input.removeEventListener("input", onInput);
      sort.removeEventListener("change", onSort);
      reset.removeEventListener("click", onReset);
      more.removeEventListener("click", onMore);
    },
  };
}

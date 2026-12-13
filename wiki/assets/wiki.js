const PAGE_SIZE = 50;
const ARTICLE_URL = /^\/wiki\/[a-z0-9]+(?:-[a-z0-9]+)*\.html$/;

function fold(value) {
  return String(value || "").normalize("NFKC").toLocaleLowerCase("ru-RU");
}

const titleOrder = new Intl.Collator("ru-RU");

function makeFilter() {
  // Index rows are immutable for this mount. Keep per-row keys, not every user query.
  const titles = new WeakMap();
  const texts = new WeakMap();
  const titleOf = (item) => {
    if (!titles.has(item)) titles.set(item, fold(item.title));
    return titles.get(item);
  };
  return (items, query, sort = "title") => {
    const needle = fold(query).trim();
    const found = needle ? items.filter((item) => {
      if (!texts.has(item)) texts.set(item, fold(`${item.title || ""} ${item.text || ""}`));
      return texts.get(item).includes(needle);
    }) : items.slice();
    return found.sort(sort === "updated"
      ? (left, right) => String(right.published_at || "").localeCompare(String(left.published_at || ""))
      : (left, right) => titleOrder.compare(titleOf(left), titleOf(right)));
  };
}

export function filterArticles(items, query, sort = "title") {
  return makeFilter()(items, query, sort);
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
  excerpt.textContent = item.excerpt || String(item.text || "").slice(0, 220);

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
  const view = document.defaultView || globalThis.window;
  const location = options.location || view.location;
  const history = options.history || view.history;
  const fetcher = options.fetch || globalThis.fetch?.bind(globalThis);
  const input = root.querySelector("#wiki-query");
  const sort = root.querySelector("#wiki-sort");
  const reset = root.querySelector("#wiki-reset");
  const count = root.querySelector("#wiki-count");
  const results = root.querySelector("#wiki-results");
  const empty = root.querySelector("#wiki-empty");
  const more = root.querySelector("#wiki-more");
  const retry = root.querySelector("#wiki-retry");
  if (!fetcher) throw new Error("Браузер не поддерживает загрузку поискового индекса");

  const loaded = new Map();
  const pending = new Map();
  const filter = makeFilter();
  let filtered = [];
  let visible = 0;
  let version = 0;
  let destroyed = false;
  const controller = new AbortController();

  function load(kind) {
    if (loaded.has(kind)) return Promise.resolve(loaded.get(kind));
    if (pending.has(kind)) return pending.get(kind);
    const url = kind === "search" ? root.dataset.searchUrl : root.dataset.catalogUrl;
    const request = (async () => {
      const response = await fetcher(url, { signal: controller.signal });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const items = await response.json();
      if (!Array.isArray(items)) throw new Error("Индекс вики должен быть списком");
      const safe = items.filter((item) => item && typeof item.title === "string"
        && typeof item.url === "string" && ARTICLE_URL.test(item.url));
      loaded.set(kind, safe);
      return safe;
    })().finally(() => pending.delete(kind));
    pending.set(kind, request);
    return request;
  }

  function syncUrl() {
    const url = new URL(location.href);
    const query = input.value.trim();
    if (query) url.searchParams.set("q", query);
    else url.searchParams.delete("q");
    history.replaceState(null, "", `${url.pathname}${url.search}${url.hash}`);
  }

  function renderPage(append) {
    const start = append ? visible : 0;
    visible = Math.min(start + PAGE_SIZE, filtered.length);
    const fragment = document.createDocumentFragment();
    let firstLink;
    for (const item of filtered.slice(start, visible)) {
      const card = resultCard(document, item);
      if (append && !firstLink && document.activeElement === more) firstLink = card.querySelector("a");
      fragment.append(card);
    }
    if (append) results.append(fragment);
    else results.replaceChildren(fragment);
    count.textContent = `Найдено: ${filtered.length}`;
    empty.hidden = filtered.length !== 0;
    more.hidden = visible >= filtered.length;
    more.disabled = false;
    more.textContent = "Показать ещё";
    if (firstLink) firstLink.focus();
  }

  async function update({ sync = false } = {}) {
    if (destroyed) return;
    if (sync) syncUrl();
    const current = ++version;
    const query = input.value;
    const sorting = sort.value;
    const kind = query.trim() ? "search" : "catalog";
    retry.hidden = true;
    more.disabled = true;
    root.setAttribute("aria-busy", "true");
    count.textContent = kind === "search" ? "Загрузка полнотекстового поиска…" : "Загрузка каталога…";
    try {
      const articles = await load(kind);
      // Старый запрос не меняет список после нового ввода, сброса или ухода со страницы.
      if (destroyed || current !== version) return;
      filtered = filter(articles, query, sorting);
      renderPage(false);
    } catch (error) {
      if (destroyed || current !== version || error.name === "AbortError") return;
      count.textContent = kind === "search"
        ? "Не удалось загрузить полнотекстовый поиск. Показан предыдущий список."
        : "Не удалось загрузить каталог. Показана версия страницы.";
      retry.hidden = false;
      more.hidden = true;
      empty.hidden = true;
    } finally {
      if (!destroyed && current === version) root.setAttribute("aria-busy", "false");
    }
  }

  const onInput = () => update({ sync: true });
  const onSort = () => update({ sync: true });
  const onReset = () => {
    input.value = "";
    sort.value = "title";
    return update({ sync: true });
  };
  const onMore = () => {
    if (!more.disabled && !more.hidden) renderPage(true);
  };
  const onRetry = () => update();
  const onPopstate = () => {
    input.value = new URL(location.href).searchParams.get("q") || "";
    return update();
  };
  input.addEventListener("input", onInput);
  sort.addEventListener("change", onSort);
  reset.addEventListener("click", onReset);
  more.addEventListener("click", onMore);
  retry.addEventListener("click", onRetry);
  view?.addEventListener("popstate", onPopstate);

  input.value = new URL(location.href).searchParams.get("q") || "";
  await update();

  return {
    destroy() {
      destroyed = true;
      controller.abort();
      input.removeEventListener("input", onInput);
      sort.removeEventListener("change", onSort);
      reset.removeEventListener("click", onReset);
      more.removeEventListener("click", onMore);
      retry.removeEventListener("click", onRetry);
      view?.removeEventListener("popstate", onPopstate);
    },
  };
}

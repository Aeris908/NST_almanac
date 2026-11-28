const listEl = document.querySelector("#list");
const searchEl = document.querySelector("#search");
const countEl = document.querySelector("#count");
const statusEl = document.querySelector("#status");

const articles = [];
let warning = "";

function formatEdited(unix) {
  const value = Number(unix);
  if (!value) return "";
  return new Date(value * 1000).toLocaleDateString("ru-RU", {
    day: "numeric",
    month: "short",
    year: "numeric",
  });
}

function formatViews(views) {
  const value = Number(views) || 0;
  const mod10 = value % 10;
  const mod100 = value % 100;
  let word = "просмотров";
  if (mod10 === 1 && mod100 !== 11) word = "просмотр";
  else if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) word = "просмотра";
  return `${value.toLocaleString("ru-RU")} ${word}`;
}

function setStatus(message) {
  statusEl.hidden = !message;
  statusEl.textContent = message || "";
}

function updateCount(visible) {
  const total = articles.length;
  const shown = visible.toLocaleString("ru-RU");
  countEl.textContent = visible === total
    ? `${shown} статей`
    : `${shown} из ${total.toLocaleString("ru-RU")}`;
}

function sanitizeFragment(html) {
  const doc = new DOMParser().parseFromString(html, "text/html");
  doc.querySelectorAll("script, style, iframe, object, embed, link, meta").forEach((node) => {
    node.remove();
  });

  const fragment = document.createDocumentFragment();
  [...doc.body.childNodes].forEach((node) => {
    fragment.appendChild(document.importNode(node, true));
  });

  fragment.querySelectorAll("*").forEach((el) => {
    [...el.attributes].forEach((attr) => {
      const name = attr.name.toLowerCase();
      const value = attr.value || "";
      if (name.startsWith("on") || name === "srcdoc") el.removeAttribute(attr.name);
      if ((name === "href" || name === "src" || name === "xlink:href") && /^\s*javascript:/i.test(value)) {
        el.removeAttribute(attr.name);
      }
    });
    if (el.tagName === "A" && el.hasAttribute("href")) {
      el.target = "_blank";
      el.rel = "noopener noreferrer";
    }
  });

  return fragment;
}

function createItem(article) {
  const item = document.createElement("li");
  item.className = "item";
  item.dataset.title = `${article.title || ""} ${article.id}`.toLowerCase();

  const button = document.createElement("button");
  button.type = "button";
  button.className = "item-toggle";
  button.setAttribute("aria-expanded", "false");

  const chevron = document.createElement("span");
  chevron.className = "chevron";
  chevron.setAttribute("aria-hidden", "true");

  const title = document.createElement("span");
  title.className = "item-title";
  title.textContent = article.title || "Без названия";

  const meta = document.createElement("span");
  meta.className = "item-meta";
  const bits = [];
  if (article.creator_name) bits.push(article.creator_name);
  const edited = formatEdited(article.edited);
  if (edited) bits.push(edited);
  bits.push(formatViews(article.views));
  meta.textContent = bits.join(" · ");

  const panel = document.createElement("div");
  panel.className = "panel";
  const inner = document.createElement("div");
  inner.className = "panel-inner";
  const body = document.createElement("div");
  body.className = "article";
  inner.append(body);
  panel.append(inner);
  button.append(chevron, title, meta);
  item.append(button, panel);

  button.addEventListener("click", () => {
    toggleItem(item, button, body, article.id);
  });

  return item;
}

async function toggleItem(item, button, body, pageId) {
  const willOpen = !item.classList.contains("open");
  item.classList.toggle("open", willOpen);
  button.setAttribute("aria-expanded", willOpen ? "true" : "false");
  if (!willOpen || body.dataset.loaded === "1" || body.dataset.loading === "1") return;

  body.dataset.loading = "1";
  body.replaceChildren();
  const loading = document.createElement("p");
  loading.className = "state";
  loading.textContent = "Загрузка…";
  body.append(loading);

  try {
    const response = await fetch(`/api/page?page_id=${encodeURIComponent(pageId)}`);
    const data = await response.json();
    if (!response.ok || data.error) {
      throw new Error(data.error || "Не удалось загрузить статью.");
    }

    body.replaceChildren();
    if (data.html && data.html.trim()) {
      const content = document.createElement("div");
      content.className = "article-html";
      content.append(sanitizeFragment(data.html));
      body.append(content);
    } else {
      const empty = document.createElement("p");
      empty.className = "state";
      empty.textContent = "У статьи нет HTML-содержимого.";
      body.append(empty);
    }

    if (data.view_url) {
      const link = document.createElement("a");
      link.className = "source-link";
      link.href = data.view_url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = "Открыть во ВКонтакте";
      body.append(link);
    }

    body.dataset.loaded = "1";
  } catch (error) {
    body.replaceChildren();
    const message = document.createElement("p");
    message.className = "state error";
    message.textContent = error.message || "Не удалось загрузить статью.";
    body.append(message);
  } finally {
    delete body.dataset.loading;
  }
}

function applyFilter() {
  const query = searchEl.value.trim().toLowerCase();
  let visible = 0;
  for (const item of listEl.children) {
    const show = !query || item.dataset.title.includes(query);
    item.hidden = !show;
    if (show) visible += 1;
  }
  updateCount(visible);
  setStatus(visible === 0 && articles.length ? "Ничего не найдено." : warning);
}

async function init() {
  try {
    const response = await fetch("/api/articles");
    if (!response.ok) throw new Error("Не удалось загрузить список статей.");
    const data = await response.json();
    const rows = Array.isArray(data) ? data : data.articles;
    if (!rows) throw new Error("Не удалось загрузить список статей.");
    articles.push(...rows);
    warning = typeof data.warning === "string" ? data.warning : "";
    if (warning) setStatus(warning);
    const fragment = document.createDocumentFragment();
    for (const article of articles) fragment.append(createItem(article));
    listEl.append(fragment);
    updateCount(articles.length);
    searchEl.addEventListener("input", applyFilter);
  } catch (error) {
    setStatus(error.message || "Не удалось загрузить список статей.");
    countEl.textContent = "Список недоступен";
  }
}

init();

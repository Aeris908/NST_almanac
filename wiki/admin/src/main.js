import { Editor } from "@tiptap/core";

import { WikiApi } from "./api.js";
import { wikiExtensions } from "./extensions.js";
import {
  draftFromArticle,
  isDirty,
  previewDocument,
  publicArticleUrl,
  revisionLabel,
  safeContentUrl,
  savePayload,
  statusLabel,
} from "./model.js";

const TOKEN_KEY = "nstEditorToken";
const PAGE_SIZE = 50;
const LOOPBACK = new Set(["127.0.0.1", "localhost", "[::1]"]);

function safeApiBase(value, location, allowRemote = false) {
  const raw = String(value || "").trim();
  if (!raw || raw === ".") return "";
  const parsed = new URL(raw, location.href);
  if (!["http:", "https:"].includes(parsed.protocol) || parsed.username || parsed.password) {
    throw new Error("адрес API должен использовать http или https без логина и пароля");
  }
  if (!allowRemote && parsed.origin !== location.origin && !LOOPBACK.has(parsed.hostname)) {
    throw new Error("адрес API в ссылке может указывать только на этот сайт или локальный сервер");
  }
  return parsed.href.replace(/\/$/, "");
}

export function resolveApiBase(search, meta, location) {
  const requested = new URLSearchParams(search).get("api")?.trim();
  if (requested) return safeApiBase(requested, location);
  if (meta) return safeApiBase(meta, location, true);
  return LOOPBACK.has(location.hostname) ? "http://127.0.0.1:8090" : "";
}

function errorText(error) {
  return error instanceof Error ? error.message : String(error || "неизвестная ошибка");
}

function formatDate(value) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "дата неизвестна";
  return new Intl.DateTimeFormat("ru-RU", {
    day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit",
  }).format(date);
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

export async function mountWikiAdmin(options = {}) {
  const root = options.root || document.getElementById("wiki-app");
  if (!root) throw new Error("на странице нет корня редактора");
  const doc = root.ownerDocument;
  const view = doc.defaultView;
  const location = options.location || view.location;
  const history = options.history || view.history;
  const storage = options.storage || view.sessionStorage;
  const confirm = options.confirm || view.confirm.bind(view);
  const fetchImpl = options.fetch || view.fetch.bind(view);
  const byId = (id) => doc.getElementById(id);
  const abort = new view.AbortController();
  const listen = (node, event, handler) => node.addEventListener(event, handler, { signal: abort.signal });

  let token = "";
  try {
    token = storage.getItem(TOKEN_KEY) || "";
  } catch {
    token = "";
  }
  const api = new WikiApi({ base: resolveApiBase(location.search, doc.querySelector('meta[name="nst-editor-api"]')?.content, location), token, fetch: fetchImpl });
  const state = {
    authenticated: false,
    article: null,
    isNew: false,
    baseline: { title: "", bodyHtml: "<p></p>", note: "" },
    conflict: false,
    list: { total: 0, limit: PAGE_SIZE, offset: 0, articles: [] },
    listRequest: 0,
    articleRequest: 0,
    busyDepth: 0,
    searchTimer: null,
    revisions: [],
    selectedRevision: null,
    mediaKind: "",
    mediaSelection: null,
    destroyed: false,
  };

  const editor = new Editor({
    element: byId("editor-surface"),
    extensions: wikiExtensions(),
    content: "<p></p>",
    editorProps: {
      attributes: { "aria-label": "Текст статьи", spellcheck: "true" },
    },
    onUpdate: syncDraft,
    onSelectionUpdate: updateToolbar,
    onTransaction: updateToolbar,
  });

  function currentDraft() {
    return {
      title: byId("article-title").value,
      bodyHtml: editor.getHTML(),
      note: byId("change-note").value,
    };
  }

  function dirty() {
    return isDirty(currentDraft(), state.baseline);
  }

  function showNotice(message, kind = "info") {
    const notice = byId("notice");
    notice.textContent = message;
    notice.dataset.kind = kind;
    notice.hidden = !message;
  }

  function setBusy(busy) {
    root.setAttribute("aria-busy", String(busy));
    root.inert = busy;
  }

  async function run(label, task, { silent = false } = {}) {
    if (state.destroyed) throw new Error("редактор закрыт");
    if (!silent) showNotice(label);
    state.busyDepth += 1;
    setBusy(true);
    try {
      return await task();
    } finally {
      state.busyDepth -= 1;
      if (!state.destroyed) {
        setBusy(false);
        renderButtons();
      }
    }
  }

  function renderButtons() {
    const existing = Boolean(state.article) && !state.isNew;
    const deleted = Boolean(state.article?.deleted_at);
    const changed = dirty();
    byId("create-button").hidden = !state.isNew;
    byId("save-button").hidden = !existing || deleted;
    byId("publish-button").hidden = !existing || deleted;
    byId("delete-button").hidden = !existing || deleted;
    byId("recover-button").hidden = !existing || !deleted;
    byId("create-button").disabled = !state.authenticated || !changed || state.busyDepth > 0;
    byId("save-button").disabled = !state.authenticated || !changed || state.conflict || deleted || state.busyDepth > 0;
    byId("publish-button").disabled = !state.authenticated || changed || state.conflict || deleted
      || state.article?.status === "published" || state.busyDepth > 0;
    byId("delete-button").disabled = !state.authenticated || state.conflict || state.busyDepth > 0;
    byId("recover-button").disabled = !state.authenticated || state.conflict || state.busyDepth > 0;
    byId("new-article").disabled = !state.authenticated || state.busyDepth > 0;
    byId("history-button").disabled = !existing || state.busyDepth > 0;
    byId("source-button").disabled = !existing || state.busyDepth > 0;
    byId("preview-button").disabled = state.busyDepth > 0;
  }

  function syncDraft() {
    const changed = dirty();
    const dirtyState = byId("dirty-state");
    dirtyState.dataset.dirty = String(changed);
    dirtyState.textContent = changed ? "Есть несохранённые изменения" : "Изменений нет";
    const text = editor.getText().trim();
    const words = text ? text.split(/\s+/u).length : 0;
    byId("document-stats").textContent = `${words} слов · ${text.length} символов`;
    renderButtons();
  }

  function updateToolbar() {
    const heading = [2, 3, 4, 5, 6].find((level) => editor.isActive("heading", { level }));
    byId("heading-select").value = heading ? String(heading) : "paragraph";
    const activeCommands = new Set([
      "bold", "italic", "underline", "strike", "subscript", "superscript", "link",
      "bulletList", "orderedList", "blockquote",
    ]);
    for (const button of doc.querySelectorAll("#toolbar button[data-command]")) {
      const command = button.dataset.command;
      let active = false;
      if (activeCommands.has(command)) active = editor.isActive(command);
      if (command.startsWith("setTextAlign:")) {
        active = editor.isActive("textAlign", { align: command.split(":")[1] });
      }
      if (activeCommands.has(command) || command.startsWith("setTextAlign:")) {
        button.setAttribute("aria-pressed", String(active));
      }
    }
    const color = editor.getAttributes("textStyle").color;
    if (/^#[0-9a-f]{6}$/i.test(color || "")) byId("text-color").value = color;
  }

  function updateArticleUrl(slug) {
    const url = new URL(location.href);
    if (slug) url.searchParams.set("article", slug);
    else url.searchParams.delete("article");
    history.replaceState(history.state, "", `${url.pathname}${url.search}${url.hash}`);
  }

  function showEditor(visible) {
    byId("editor-pane").hidden = !visible;
    byId("empty-state").hidden = visible;
    root.classList.toggle("mobile-editor-open", visible);
    if (visible) byId("editor-pane").scrollTop = 0;
  }

  function renderArticle() {
    const article = state.article;
    const existing = Boolean(article) && !state.isNew;
    const deleted = existing && Boolean(article.deleted_at);
    const status = deleted ? "deleted" : article?.status;
    byId("article-title").value = existing ? article.title : "";
    byId("article-title").readOnly = deleted;
    byId("article-slug").value = existing ? article.slug : "";
    byId("article-slug").readOnly = existing;
    byId("article-slug").placeholder = existing ? "" : "создастся автоматически";
    byId("change-note").value = "";
    byId("change-note").readOnly = deleted;
    byId("document-kind").textContent = existing
      ? (article.source_format === "vk" ? "Перенос VK · рабочий лист" : "Рабочий лист")
      : "Новый черновик";
    byId("article-status").textContent = existing ? statusLabel(status) : "Черновик";
    byId("article-status").dataset.status = existing ? status : "draft";
    byId("article-revision").textContent = existing ? revisionLabel(article.revision) : "r.001";
    byId("revision-caption").textContent = existing ? `обновлено ${formatDate(article.updated_at)}` : "новая статья";
    byId("source-button").textContent = existing && article.source_format === "html" ? "Исходник HTML" : "Исходник VK";
    const publicLink = byId("public-link");
    publicLink.hidden = !existing || deleted || !article.has_published_revision;
    if (!publicLink.hidden) publicLink.href = publicArticleUrl(article);
    byId("conflict").hidden = true;
    editor.setEditable(!deleted, false);
    showEditor(true);
    renderListSelection();
    renderButtons();
  }

  function applyArticle(article) {
    state.article = article;
    state.isNew = false;
    state.conflict = false;
    state.baseline = draftFromArticle(article);
    editor.commands.setContent(article.body_html || "<p></p>", { emitUpdate: false });
    state.baseline.bodyHtml = editor.getHTML();
    renderArticle();
    syncDraft();
    updateArticleUrl(article.slug);
  }

  function renderListSelection() {
    for (const item of doc.querySelectorAll(".article-item")) {
      const selected = state.article?.id === Number(item.dataset.id);
      item.classList.toggle("selected", selected);
      item.querySelector("button")?.setAttribute("aria-current", selected ? "true" : "false");
    }
  }

  function renderList() {
    const list = byId("article-list");
    list.replaceChildren();
    const { total, limit, offset, articles } = state.list;
    for (const article of articles) {
      const item = element("li", "article-item");
      item.dataset.id = String(article.id);
      const button = element("button", "article-button");
      button.type = "button";
      button.dataset.slug = article.slug;
      button.append(element("span", "article-title", article.title));
      const meta = element("span", "article-meta");
      const status = article.deleted_at ? "deleted" : article.status;
      const badge = element("span", "status-badge", statusLabel(status));
      badge.dataset.status = status;
      meta.append(badge, element("span", "", formatDate(article.updated_at)));
      button.append(meta);
      listen(button, "click", () => { void openArticle(article.slug); });
      item.append(button);
      list.append(item);
    }
    if (!articles.length) list.append(element("li", "list-empty", "Статей не найдено."));
    byId("list-summary").textContent = total
      ? `Найдено: ${total} · показано ${articles.length}`
      : "В архиве пока нет статей.";
    const pages = Math.max(1, Math.ceil(total / limit));
    const page = Math.floor(offset / limit) + 1;
    byId("page-label").textContent = `${page} / ${pages}`;
    byId("previous-page").disabled = offset === 0 || state.busyDepth > 0;
    byId("next-page").disabled = offset + limit >= total || state.busyDepth > 0;
    renderListSelection();
  }

  async function loadList({ offset = state.list.offset, silent = false } = {}) {
    const request = ++state.listRequest;
    const answer = await run("Загружаю каталог…", () => api.list({
      q: byId("search-input").value.trim(),
      status: byId("status-filter").value,
      limit: PAGE_SIZE,
      offset,
    }), { silent });
    if (state.destroyed || request !== state.listRequest) return;
    state.list = answer;
    renderList();
    if (!silent) showNotice("");
  }

  function mayDiscardChanges() {
    return !dirty() || confirm("У статьи есть несохранённые изменения. Продолжить и потерять их?");
  }

  async function openArticle(identifier) {
    if (!state.authenticated || state.busyDepth || !mayDiscardChanges()) return;
    const request = ++state.articleRequest;
    try {
      const answer = await run("Открываю статью…", () => api.get(identifier));
      if (state.destroyed || request !== state.articleRequest) return;
      applyArticle(answer.article);
      showNotice("");
    } catch (error) {
      if (!state.destroyed) showNotice(`Не удалось открыть статью: ${errorText(error)}`, "error");
    }
  }

  function startNewArticle() {
    if (!state.authenticated || state.busyDepth || !mayDiscardChanges()) return;
    state.articleRequest += 1;
    state.article = null;
    state.isNew = true;
    state.conflict = false;
    state.baseline = { title: "", bodyHtml: "<p></p>", note: "" };
    editor.commands.setContent("<p></p>", { emitUpdate: false });
    renderArticle();
    syncDraft();
    updateArticleUrl("");
    showNotice("");
    byId("article-title").focus();
  }

  function resetSession(removeStored = true) {
    state.authenticated = false;
    token = "";
    api.token = "";
    if (removeStored) {
      try { storage.removeItem(TOKEN_KEY); } catch { /* storage может быть закрыт политикой браузера */ }
    }
    byId("login-form").hidden = false;
    byId("session-actions").hidden = true;
    byId("editor-token").value = "";
    byId("new-article").disabled = true;
  }

  function renderSession() {
    byId("login-form").hidden = state.authenticated;
    byId("session-actions").hidden = !state.authenticated;
    byId("editor-token").value = "";
    renderButtons();
  }

  async function connect(givenToken, persist) {
    token = givenToken.trim();
    if (!token) throw new Error("введите токен редактора");
    api.token = token;
    await loadList();
    if (state.destroyed) return;
    state.authenticated = true;
    if (persist) {
      try { storage.setItem(TOKEN_KEY, token); } catch { /* вход работает до закрытия вкладки */ }
    }
    renderSession();
    const requested = new URLSearchParams(location.search).get("article");
    if (requested) await openArticle(requested);
  }

  function showConflict(error) {
    if (!/изменилась|ревизи/i.test(errorText(error))) return false;
    state.conflict = true;
    const conflict = byId("conflict");
    conflict.textContent = `${errorText(error)} Сохраните свою правку отдельно, затем откройте статью заново: старая ревизия больше не принимается.`;
    conflict.hidden = false;
    renderButtons();
    return true;
  }

  async function refreshAfterMutation() {
    await loadList({ offset: 0, silent: true }).catch(() => {});
  }

  async function createArticle() {
    if (!state.isNew || state.busyDepth) return;
    const draft = currentDraft();
    const title = draft.title.trim();
    if (!title) {
      showNotice("Введите название статьи", "error");
      byId("article-title").focus();
      return;
    }
    try {
      const answer = await run("Создаю черновик…", () => api.create({
        title,
        slug: byId("article-slug").value.trim() || undefined,
        body_html: draft.bodyHtml,
        note: draft.note,
        source_format: "html",
        legacy_source: "",
        legacy_metadata: {},
      }));
      if (state.destroyed) return;
      applyArticle(answer.article);
      await refreshAfterMutation();
      if (!state.destroyed) showNotice(`Черновик создан · ${revisionLabel(answer.article.revision)}`, "success");
    } catch (error) {
      if (!state.destroyed) showNotice(`Не удалось создать статью: ${errorText(error)}`, "error");
    }
  }

  async function saveArticle() {
    if (!state.article || state.isNew || state.article.deleted_at || state.busyDepth || state.conflict) return;
    try {
      const payload = savePayload(currentDraft(), state.article.revision);
      const answer = await run("Сохраняю черновик…", () => api.save(state.article.slug, payload));
      if (state.destroyed) return;
      applyArticle(answer.article);
      await refreshAfterMutation();
      if (!state.destroyed) showNotice(`Черновик сохранён · ${revisionLabel(answer.article.revision)}`, "success");
    } catch (error) {
      if (state.destroyed) return;
      if (!showConflict(error)) showNotice(`Не удалось сохранить: ${errorText(error)}`, "error");
    }
  }

  async function publishArticle() {
    if (!state.article || state.isNew || state.article.deleted_at || state.busyDepth || state.conflict) return;
    if (dirty()) {
      showNotice("Сначала сохраните изменения", "error");
      return;
    }
    try {
      const answer = await run("Публикую ревизию…", () => api.publish(state.article.slug, state.article.revision));
      if (state.destroyed) return;
      applyArticle(answer.article);
      await refreshAfterMutation();
      if (!state.destroyed) {
        showNotice("Опубликовано в базе. Теперь запустите сборку сайта, чтобы обновить публичную страницу.", "success");
      }
    } catch (error) {
      if (state.destroyed) return;
      if (!showConflict(error)) showNotice(`Не удалось опубликовать: ${errorText(error)}`, "error");
    }
  }

  async function deleteArticle() {
    if (!state.article || state.isNew || state.article.deleted_at || state.busyDepth || state.conflict) return;
    if (!confirm("Удалить статью в корзину? Исходник и историю сохраним — они останутся доступными после восстановления. Несохранённые изменения будут потеряны.")) return;
    const { slug, revision } = state.article;
    try {
      const answer = await run("Переношу статью в корзину…", () => api.delete(slug, revision));
      if (state.destroyed) return;
      applyArticle(answer.article);
      await refreshAfterMutation();
      if (!state.destroyed) showNotice("Статья перенесена в корзину", "success");
    } catch (error) {
      if (state.destroyed) return;
      if (!showConflict(error)) showNotice(`Не удалось удалить статью: ${errorText(error)}`, "error");
    }
  }

  async function recoverArticle() {
    if (!state.article || state.isNew || !state.article.deleted_at || state.busyDepth || state.conflict) return;
    const { slug, revision } = state.article;
    try {
      const answer = await run("Восстанавливаю статью…", () => api.recover(slug, revision));
      if (state.destroyed) return;
      applyArticle(answer.article);
      await refreshAfterMutation();
      if (!state.destroyed) showNotice("Статья восстановлена из корзины", "success");
    } catch (error) {
      if (state.destroyed) return;
      if (!showConflict(error)) showNotice(`Не удалось восстановить статью: ${errorText(error)}`, "error");
    }
  }

  function logout() {
    if (state.busyDepth || !mayDiscardChanges()) return;
    state.articleRequest += 1;
    state.listRequest += 1;
    resetSession();
    state.article = null;
    state.isNew = false;
    state.list = { total: 0, limit: PAGE_SIZE, offset: 0, articles: [] };
    editor.commands.setContent("<p></p>", { emitUpdate: false });
    renderList();
    showEditor(false);
    updateArticleUrl("");
    renderButtons();
    showNotice("Вы вышли из редактора");
  }

  function openMedia(kind) {
    if (state.busyDepth) return;
    state.mediaKind = kind;
    state.mediaSelection = { from: editor.state.selection.from, to: editor.state.selection.to };
    const titles = { link: "Ссылка", image: "Изображение по ссылке", video: "Видео по ссылке" };
    const hints = {
      link: "Разрешены адреса http/https и внутренние ссылки /wiki/…",
      image: "Изображение останется на внешнем ресурсе; загрузка файлов не выполняется.",
      video: "Используйте ссылку embed для YouTube, VK, Vimeo или Rutube.",
    };
    byId("media-title").textContent = titles[kind];
    byId("media-hint").textContent = hints[kind];
    byId("media-url").value = "";
    byId("image-alt").value = "";
    byId("image-alt-field").hidden = kind !== "image";
    byId("image-alt").hidden = kind !== "image";
    byId("media-error").hidden = true;
    if (kind === "link") {
      const href = editor.getAttributes("link").href;
      const selected = editor.state.doc.textBetween(state.mediaSelection.from, state.mediaSelection.to, " ");
      byId("media-url").value = href || (safeContentUrl(selected, { internal: true }) ? selected : "");
    }
    byId("media-dialog").showModal();
    byId("media-url").focus();
  }

  function insertMedia(event) {
    event.preventDefault();
    const raw = byId("media-url").value.trim();
    const kind = state.mediaKind;
    const safe = safeContentUrl(raw, { internal: kind === "link", embed: kind === "video" });
    if (!safe) {
      const message = kind === "video"
        ? "Нужна разрешённая embed-ссылка YouTube, VK, Vimeo или Rutube"
        : "Нужен адрес http/https или внутренняя ссылка /wiki/…";
      byId("media-error").textContent = message;
      byId("media-error").hidden = false;
      return;
    }
    const { from, to } = state.mediaSelection;
    let inserted = false;
    if (kind === "link") {
      const chain = editor.chain().focus().setTextSelection({ from, to });
      inserted = from === to
        ? chain.insertContent({ type: "text", text: safe, marks: [{ type: "link", attrs: { href: safe } }] }).run()
        : chain.setLink({ href: safe }).run();
    } else if (kind === "image") {
      inserted = editor.chain().focus().insertContent({
        type: "image", attrs: { src: safe, alt: byId("image-alt").value.trim() },
      }).run();
    } else {
      inserted = editor.chain().focus().insertContent({
        type: "wikiVideo", attrs: { src: safe, title: "Видео" },
      }).run();
    }
    if (!inserted) {
      byId("media-error").textContent = "Не удалось вставить элемент в эту позицию";
      byId("media-error").hidden = false;
      return;
    }
    byId("media-dialog").close();
    syncDraft();
  }

  function preview(bodyHtml, title, frame) {
    frame.srcdoc = previewDocument(title || "Без названия", bodyHtml);
  }

  function showPreview() {
    preview(editor.getHTML(), byId("article-title").value.trim(), byId("preview-frame"));
    byId("preview-dialog").showModal();
  }

  function renderRevisions() {
    const list = byId("revision-list");
    list.replaceChildren();
    for (const revision of state.revisions) {
      const item = element("li");
      const button = element("button", "revision-button");
      button.type = "button";
      button.dataset.revision = String(revision.revision);
      button.append(element("strong", "", revisionLabel(revision.revision)));
      button.append(element("span", "", revision.title));
      button.append(element("span", "", `${formatDate(revision.created_at)} · ${revision.editor_name || "редактор неизвестен"}`));
      if (revision.note) button.append(element("span", "", revision.note));
      listen(button, "click", () => selectRevision(revision));
      item.append(button);
      list.append(item);
    }
  }

  function selectRevision(revision) {
    state.selectedRevision = revision;
    for (const button of doc.querySelectorAll(".revision-button")) {
      button.setAttribute("aria-current", String(Number(button.dataset.revision) === revision.revision));
    }
    const current = Number(buttonRevision()) === state.article.revision;
    const deleted = Boolean(state.article.deleted_at);
    byId("restore-button").disabled = current || deleted;
    byId("history-hint").textContent = deleted
      ? "Статья в корзине. Сначала восстановите её, чтобы создать ревизию."
      : current
        ? "Это текущая ревизия. Выберите более раннюю версию."
        : `Будет создана новая ревизия на основе ${revisionLabel(revision.revision)}.`;
    preview(revision.body_html, revision.title, byId("history-preview"));
  }

  function buttonRevision() {
    return doc.querySelector('.revision-button[aria-current="true"]')?.dataset.revision;
  }

  async function showHistory() {
    if (!state.article || state.isNew || state.busyDepth) return;
    state.revisions = [];
    state.selectedRevision = null;
    byId("restore-button").disabled = true;
    byId("restore-button").hidden = Boolean(state.article.deleted_at);
    byId("history-hint").textContent = "Выберите ревизию для просмотра.";
    byId("history-preview").srcdoc = previewDocument(state.article.title, "");
    try {
      const answer = await run("Загружаю историю…", () => api.revisions(state.article.slug));
      if (state.destroyed) return;
      state.revisions = answer.revisions;
      renderRevisions();
      byId("history-dialog").showModal();
    } catch (error) {
      if (!state.destroyed) showNotice(`Не удалось загрузить историю: ${errorText(error)}`, "error");
    }
  }

  async function restoreRevision() {
    if (!state.selectedRevision || !state.article || state.article.deleted_at || state.busyDepth) return;
    const selected = state.selectedRevision;
    const warning = dirty()
      ? " Несохранённые изменения текущего листа будут потеряны."
      : " Текущая сохранённая версия останется в истории.";
    if (!confirm(`Восстановить ${revisionLabel(selected.revision)}?${warning}`)) return;
    try {
      const answer = await run("Восстанавливаю ревизию…", () => api.restore(
        state.article.slug, selected.revision, state.article.revision,
      ));
      if (state.destroyed) return;
      applyArticle(answer.article);
      byId("history-dialog").close();
      await refreshAfterMutation();
      if (!state.destroyed) showNotice(`Восстановлено в новую ревизию · ${revisionLabel(answer.article.revision)}`, "success");
    } catch (error) {
      if (state.destroyed) return;
      if (!showConflict(error)) showNotice(`Не удалось восстановить: ${errorText(error)}`, "error");
    }
  }

  function showSource() {
    if (!state.article || state.isNew) return;
    byId("legacy-source").value = state.article.legacy_source || "";
    byId("legacy-metadata").textContent = JSON.stringify(state.article.legacy_metadata || {}, null, 2);
    byId("source-dialog").showModal();
  }

  async function copySource() {
    try {
      await view.navigator.clipboard.writeText(byId("legacy-source").value);
      showNotice("Исходник скопирован", "success");
    } catch {
      showNotice("Браузер не дал скопировать исходник. Выделите текст в поле и скопируйте вручную.", "error");
    }
  }

  function executeToolbarCommand(command) {
    editor.chain().focus();
    if (command === "undo") editor.commands.undo();
    else if (command === "redo") editor.commands.redo();
    else if (command === "unsetColor") editor.commands.unsetColor();
    else if (command === "clear") editor.chain().focus().unsetAllMarks().clearNodes().run();
    else if (command.startsWith("setTextAlign:")) {
      editor.commands.setTextAlign(command.split(":")[1]);
    } else if (["bold", "italic", "underline", "strike", "subscript", "superscript", "bulletList", "orderedList", "blockquote", "horizontalRule", "insertHider", "insertTable", "addRowAfter", "addColumnAfter", "deleteRow", "deleteColumn", "deleteTable"].includes(command)) {
      editor.commands[command]();
    }
    syncDraft();
  }

  listen(byId("login-form"), "submit", async (event) => {
    event.preventDefault();
    if (state.busyDepth) return;
    const given = byId("editor-token").value.trim();
    if (!given) {
      showNotice("Введите токен редактора", "error");
      return;
    }
    try {
      await connect(given, true);
    } catch (error) {
      if (state.destroyed) return;
      resetSession();
      renderSession();
      showNotice(`Не удалось войти: ${errorText(error)}`, "error");
    }
  });
  listen(byId("logout-button"), "click", logout);
  listen(byId("new-article"), "click", startNewArticle);
  listen(byId("create-button"), "click", () => { void createArticle(); });
  listen(byId("save-button"), "click", () => { void saveArticle(); });
  listen(byId("publish-button"), "click", () => { void publishArticle(); });
  listen(byId("delete-button"), "click", () => { void deleteArticle(); });
  listen(byId("recover-button"), "click", () => { void recoverArticle(); });
  listen(byId("preview-button"), "click", showPreview);
  listen(byId("history-button"), "click", () => { void showHistory(); });
  listen(byId("restore-button"), "click", () => { void restoreRevision(); });
  listen(byId("source-button"), "click", showSource);
  listen(byId("copy-source"), "click", () => { void copySource(); });
  listen(byId("back-to-list"), "click", () => {
    root.classList.remove("mobile-editor-open");
    doc.querySelector(".article-item.selected button")?.focus();
  });
  listen(byId("search-input"), "input", () => {
    state.list.offset = 0;
    view.clearTimeout(state.searchTimer);
    state.searchTimer = view.setTimeout(() => {
      if (state.authenticated && !state.destroyed) void loadList({ offset: 0 }).catch((error) => {
        if (!state.destroyed) showNotice(`Не удалось обновить список: ${errorText(error)}`, "error");
      });
    }, 250);
  });
  listen(byId("status-filter"), "change", () => {
    state.list.offset = 0;
    if (state.authenticated) void loadList({ offset: 0 }).catch((error) => {
      if (!state.destroyed) showNotice(`Не удалось обновить список: ${errorText(error)}`, "error");
    });
  });
  listen(byId("previous-page"), "click", () => {
    if (state.list.offset > 0) void loadList({ offset: Math.max(0, state.list.offset - PAGE_SIZE) }).catch((error) => {
      if (!state.destroyed) showNotice(`Не удалось обновить список: ${errorText(error)}`, "error");
    });
  });
  listen(byId("next-page"), "click", () => {
    if (state.list.offset + PAGE_SIZE < state.list.total) void loadList({ offset: state.list.offset + PAGE_SIZE }).catch((error) => {
      if (!state.destroyed) showNotice(`Не удалось обновить список: ${errorText(error)}`, "error");
    });
  });
  for (const field of ["article-title", "article-slug", "change-note"]) listen(byId(field), "input", syncDraft);
  listen(byId("heading-select"), "change", (event) => {
    const value = event.target.value;
    if (value === "paragraph") editor.commands.setParagraph();
    else editor.commands.setHeading({ level: Number(value) });
    editor.commands.focus();
  });
  listen(byId("text-color"), "input", (event) => {
    editor.chain().focus().setColor(event.target.value).run();
    syncDraft();
  });
  for (const button of doc.querySelectorAll("#toolbar button[data-command]")) {
    listen(button, "click", () => {
      const command = button.dataset.command;
      if (["link", "image", "video"].includes(command)) openMedia(command);
      else executeToolbarCommand(command);
    });
  }
  listen(byId("media-form"), "submit", insertMedia);
  for (const button of doc.querySelectorAll("[data-close]")) {
    listen(button, "click", () => byId(button.dataset.close).close());
  }
  listen(view, "beforeunload", (event) => {
    if (!dirty()) return;
    event.preventDefault();
    event.returnValue = "";
  });

  renderList();
  renderSession();
  showEditor(false);
  syncDraft();

  if (token) {
    try {
      await connect(token, false);
    } catch (error) {
      if (!state.destroyed) {
        resetSession(false);
        renderSession();
        showNotice(`Сохранённая сессия недействительна: ${errorText(error)}`, "error");
      }
    }
  }

  return {
    editor,
    destroy() {
      if (state.destroyed) return;
      state.destroyed = true;
      state.listRequest += 1;
      state.articleRequest += 1;
      view.clearTimeout(state.searchTimer);
      abort.abort();
      editor.destroy();
    },
  };
}

if (typeof document !== "undefined" && document.getElementById("wiki-app")) {
  mountWikiAdmin().catch((error) => {
    const notice = document.getElementById("notice");
    if (notice) {
      notice.textContent = `Редактор не запустился: ${errorText(error)}`;
      notice.dataset.kind = "error";
      notice.hidden = false;
    }
  });
}

export function draftFromArticle(article) {
  return {
    title: article.title || "",
    bodyHtml: article.body_html || "",
    note: "",
  };
}

export function isDirty(draft, baseline) {
  return draft.title !== baseline.title
    || draft.bodyHtml !== baseline.bodyHtml
    || draft.note !== baseline.note;
}

export function savePayload(draft, expect) {
  if (!Number.isInteger(expect) || expect < 1) {
    throw new Error("Нет номера текущей ревизии — откройте статью заново");
  }
  const title = String(draft.title || "").trim();
  if (!title) throw new Error("Введите название статьи");
  return {
    title,
    body_html: String(draft.bodyHtml || ""),
    note: String(draft.note || "").trim(),
    expect,
  };
}

export function safeContentUrl(value, { internal = false, embed = false } = {}) {
  if (typeof value !== "string") return "";
  const raw = value.trim();
  if (!raw || /[\s\u0000-\u001f]/.test(raw) || raw.includes("\\")) return "";
  if (internal && raw.startsWith("/wiki/")) return raw;

  let parsed;
  try {
    parsed = new URL(raw);
  } catch {
    return "";
  }
  if (!["http:", "https:"].includes(parsed.protocol) || !parsed.hostname) return "";
  if (parsed.username || parsed.password) return "";
  if (!embed) return raw;

  const host = parsed.hostname.toLowerCase().replace(/\.$/, "");
  const path = parsed.pathname.toLowerCase();
  const youtube = ["youtube.com", "www.youtube.com", "youtube-nocookie.com", "www.youtube-nocookie.com"];
  if (youtube.includes(host)) return path.startsWith("/embed/") ? raw : "";
  if (["player.vk.com", "vk.com", "vk.ru"].includes(host)) {
    return path === "/video_ext.php" ? raw : "";
  }
  if (host === "player.vimeo.com") return path.startsWith("/video/") ? raw : "";
  if (host === "rutube.ru") return path.startsWith("/play/embed/") ? raw : "";
  return "";
}

export function publicArticleUrl(article) {
  return `/wiki/${encodeURIComponent(article.slug)}.html`;
}

export function statusLabel(status) {
  return ({ draft: "Черновик", published: "Опубликовано", deleted: "В корзине" })[status] || "Неизвестно";
}

export function revisionLabel(revision) {
  return `r.${String(revision).padStart(3, "0")}`;
}

function escapeHtml(value) {
  return String(value).replace(/[&<>"']/g, (character) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[character]);
}

export function previewDocument(title, bodyHtml) {
  return `<!doctype html>
<html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'none'; img-src http: https:; frame-src https:; style-src 'unsafe-inline'; font-src 'none'">
<title>${escapeHtml(title)}</title>
<style>
:root{color-scheme:dark}body{margin:0;padding:28px;background:#f4f7fb;color:#152033;font:16px/1.65 Arial,sans-serif}body>header{margin:-28px -28px 24px;padding:20px 28px;background:#0d1e32;color:#fff;border-bottom:4px solid #ffcb05}h1{margin:0;font-size:24px}h2,h3,h4{color:#0d1e32}a{color:#075985}img,video,iframe{max-width:100%}img{height:auto}table{border-collapse:collapse;max-width:100%}th,td{border:1px solid #9aaabd;padding:6px 9px}blockquote{margin-left:0;padding-left:16px;border-left:4px solid #38bdf8}.hider{border:1px solid #c3cfdd;border-radius:8px;padding:12px;margin:16px 0}.hider summary{cursor:pointer;font-weight:700}.wiki-video{width:100%;aspect-ratio:16/9;border:0}.wiki-caption{color:#53657c;font-size:14px}@media(max-width:600px){body{padding:18px}body>header{margin:-18px -18px 18px;padding:16px 18px}}
</style></head><body><header><h1>${escapeHtml(title)}</h1></header><main>${String(bodyHtml || "")}</main></body></html>`;
}

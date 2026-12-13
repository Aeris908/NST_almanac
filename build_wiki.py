"""Собирает публичную вики из последних опубликованных ревизий."""

import argparse
import hashlib
import html
import json
import re
import sys
import tempfile
import unicodedata
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape

from db import edit, wiki_render
from db.wiki import TRANSLIT
from portal.file_publish import replace_files
from portal.templates import render

ROOT = Path(__file__).resolve().parent
DB_PATH = edit.DB_PATH
OUTPUT_DIR = ROOT / "wiki"
SITE_URL = "https://almanac.nekketsu.site"
SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
HEADING = re.compile(r"<h([2-6])(\s[^>]*)?>(.*?)</h\1>", re.S)
MANIFEST_NAME = ".nst-wiki-manifest.json"
MANAGED_FILE = re.compile(r"(?:index|[a-z0-9]+(?:-[a-z0-9]+)*)\.html|(?:catalog|search)-index\.json|sitemap\.xml")
MONTHS = ("января", "февраля", "марта", "апреля", "мая", "июня",
          "июля", "августа", "сентября", "октября", "ноября", "декабря")


def _article_data(db_path):
    con = edit.connect(db_path)
    try:
        slugs = [row[0] for row in con.execute("select slug from wiki_articles")]
        rows = con.execute(
            "select a.id, a.slug, r.revision, r.title, r.body_html, r.published_at "
            "from wiki_articles a "
            "join wiki_revisions r on r.article_id = a.id "
            "and r.revision = (select max(latest.revision) from wiki_revisions latest "
            "where latest.article_id = a.id and latest.published_at is not null) "
            "where r.published_at is not null and a.deleted_at is null order by a.slug"
        ).fetchall()
        return slugs, [dict(row) for row in rows]
    finally:
        con.close()


def _heading_slug(value):
    folded = "".join(TRANSLIT.get(char, char) for char in html.unescape(value).casefold())
    normalized = unicodedata.normalize("NFKD", folded)
    return re.sub(r"[^a-z0-9]+", "-", normalized).strip("-")


def _anchor_body(clean):
    """Add links to headings in HTML already sanitized by wiki_render."""
    used = set()
    headings = []

    def add_heading(match):
        level = int(match[1])
        attributes = match[2] or ""
        inner = match[3]
        base = _heading_slug(wiki_render.html_to_text(inner)) or "section"
        candidate = base
        suffix = 2
        while candidate in used:
            candidate = f"{base}-{suffix}"
            suffix += 1
        used.add(candidate)
        headings.append((level, candidate, wiki_render.html_to_text(inner)))
        return f'<h{level}{attributes} id="{candidate}">{inner}</h{level}>'

    anchored = HEADING.sub(add_heading, clean)
    if headings:
        items = "".join(
            f'<li class="wiki-toc-level-{level}"><a href="#{anchor}">'
            f'{html.escape(title, quote=False)}</a></li>'
            for level, anchor, title in headings
        )
        toc = (f'<aside class="wiki-toc" aria-labelledby="wiki-toc-title">'
               f'<p class="wiki-eyebrow">Навигация</p><h2 id="wiki-toc-title">На этой странице</h2>'
               f'<ol class="wiki-toc-list">{items}</ol></aside>')
    else:
        toc = ""
    return anchored, toc


def _excerpt(text, limit=220):
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text
    shortened = text[:limit].rsplit(" ", 1)[0].rstrip(" ,;:.—-")
    return shortened + "…"


def _content_hash(title, body_html):
    payload = json.dumps([title, body_html], ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _display_date(value):
    try:
        date = datetime.strptime(value[:10], "%Y-%m-%d")
    except (TypeError, ValueError):
        return str(value or "")
    return f"{date.day} {MONTHS[date.month - 1]} {date.year}"


def _revision(value):
    return f"r.{int(value):03d}"


def _prepare(db_path):
    slugs, raw_articles = _article_data(db_path)
    seen = set()
    for slug in slugs:
        if not isinstance(slug, str) or not SLUG.fullmatch(slug) or slug == "index":
            raise ValueError(f"небезопасный или зарезервированный slug статьи: {slug!r}")
        if slug in seen:
            raise ValueError(f"slug статьи повторяется: {slug}")
        seen.add(slug)
    articles = []
    for raw in raw_articles:
        slug = raw["slug"]
        title = raw["title"]
        if not isinstance(title, str):
            raise ValueError(f"название статьи {slug} должно быть текстом")
        rendered = wiki_render.render_html(raw["body_html"])
        body_html, toc = _anchor_body(rendered.body_html)
        digest = _content_hash(title, rendered.body_html)
        excerpt = _excerpt(rendered.body_text)
        articles.append({
            "id": raw["id"], "slug": slug, "title": title,
            "body_html": body_html, "text": rendered.body_text,
            "excerpt": excerpt, "published_at": raw["published_at"],
            "published_date": raw["published_at"][:10],
            "display_date": _display_date(raw["published_at"]),
            "revision": raw["revision"], "hash": digest, "toc": toc,
        })
    return sorted(articles, key=lambda item: (item["title"].casefold(), item["slug"]))


def _result_card(article):
    return (
        '<article class="wiki-result-card">'
        f'<h3><a href="/wiki/{article["slug"]}.html">{html.escape(article["title"], quote=False)}</a></h3>'
        f'<p class="wiki-result-excerpt">{html.escape(article["excerpt"], quote=False)}</p>'
        '<div class="wiki-result-meta">'
        f'<time datetime="{article["published_date"]}">{article["display_date"]}</time>'
        f'<span>{_revision(article["revision"])}</span>'
        f'<span class="wiki-fingerprint" title="{article["hash"]}">{article["hash"][:12]}</span>'
        '</div></article>'
    )


def _initial_catalog(articles):
    # The first screen needs cards, not hundreds of hidden excerpts. All other
    # published articles remain reachable with no script or a failed fetch.
    first, rest = articles[:50], articles[50:]
    blocks = [_result_card(article) for article in first]
    if rest:
        links = "".join(
            f'<li><a href="/wiki/{article["slug"]}.html">{html.escape(article["title"], quote=False)}</a></li>'
            for article in rest
        )
        blocks.append(f'<details class="wiki-archive-links"><summary>Остальные статьи ({len(rest)})</summary>'
                      f'<ul>{links}</ul></details>')
    return "\n".join(blocks)


def _index_page(articles):
    return render("wiki_index.html", {
        "CATALOG_CANONICAL": f"{SITE_URL}/wiki/index.html",
        "ARTICLE_COUNT": len(articles),
        "EMPTY_COUNT": sum(not article["text"] for article in articles),
        "LATEST_DATE": max(articles, key=lambda item: item["published_at"])["display_date"]
        if articles else "—",
        "ARTICLE_LIST": _initial_catalog(articles),
    })


def _article_page(article):
    title = html.escape(article["title"], quote=True)
    description = html.escape(article["excerpt"], quote=True)
    url = f"{SITE_URL}/wiki/{article['slug']}.html"
    body = article["body_html"] or '<p class="wiki-empty-note">В этой статье пока нет текста.</p>'
    return render("wiki_article.html", {
        "TITLE": title,
        "DESCRIPTION": description,
        "CANONICAL": url,
        "CONTENT_HASH": article["hash"],
        "SHORT_HASH": article["hash"][:12],
        "PUBLISHED_DATE": article["published_date"],
        "DISPLAY_DATE": article["display_date"],
        "REVISION": _revision(article["revision"]),
        "BODY": body,
        "TOC": article["toc"],
    })


def _catalog_items(articles):
    """Метаданные карточек без полного текста статей."""
    return [{
        "slug": article["slug"], "title": article["title"],
        "url": f"/wiki/{article['slug']}.html", "excerpt": article["excerpt"],
        "published_at": article["published_at"],
        "revision": article["revision"], "hash": article["hash"],
    } for article in articles]


def _catalog_index(articles):
    return json.dumps(_catalog_items(articles), ensure_ascii=False,
                      sort_keys=True, separators=(",", ":")) + "\n"


def _search_index(articles):
    """Прежний полнотекстовый формат загружается только при поиске."""
    items = [{**item, "text": article["text"]}
             for item, article in zip(_catalog_items(articles), articles)]
    return json.dumps(items, ensure_ascii=False, sort_keys=True, indent=2) + "\n"


def _sitemap(articles):
    urls = [(f"{SITE_URL}/wiki/index.html", None)]
    urls.extend((f"{SITE_URL}/wiki/{article['slug']}.html", article["published_date"])
                for article in articles)
    rows = []
    for url, lastmod in urls:
        row = f"  <url><loc>{xml_escape(url)}</loc>"
        if lastmod:
            row += f"<lastmod>{lastmod}</lastmod>"
        rows.append(row + "</url>")
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
            + "\n".join(rows) + "\n</urlset>\n")


def _owned_files(output_dir):
    manifest = output_dir / MANIFEST_NAME
    if not manifest.exists():
        return set()
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ValueError(f"не читается манифест вики {manifest}: {error}") from None
    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("files"), list):
        raise ValueError(f"некорректный манифест вики {manifest}")
    names = data["files"]
    if any(not isinstance(name, str) or not MANAGED_FILE.fullmatch(name) for name in names):
        raise ValueError(f"манифест вики {manifest} содержит небезопасные имена файлов")
    return set(names)


def _check_output(output_dir, files):
    if output_dir.exists() and not output_dir.is_dir():
        raise ValueError(f"каталог вики не является папкой: {output_dir}")
    owned = _owned_files(output_dir)
    if output_dir.is_dir():
        unowned = {path.name for path in output_dir.iterdir()
                   if path.suffix == ".html" and path.name not in owned}
        unowned.update(name for name in files if (output_dir / name).exists() and name not in owned)
        if unowned:
            raise ValueError("каталог вики: как минимум один файл не принадлежит генератору: "
                             + ", ".join(sorted(unowned)))
        for name in owned:
            path = output_dir / name
            if path.exists() and not path.is_file():
                raise ValueError(f"по пути файла вики находится папка: {path}")
    return owned


def _write_output(output_dir, files):
    output_dir = Path(output_dir).resolve()
    root = ROOT.resolve()
    if output_dir == root or output_dir in root.parents:
        raise ValueError(f"каталог вики не может быть корнем проекта или его родителем: {output_dir}")
    owned = _check_output(output_dir, files)
    output_dir.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=f".{output_dir.name}-", dir=output_dir.parent) as temporary:
        staged = Path(temporary)
        for name, content in files.items():
            with (staged / name).open("w", encoding="utf-8", newline="\n") as handle:
                handle.write(content)
        replace_files(staged, output_dir, files, owned, MANIFEST_NAME)


def main(db_path=DB_PATH, output_dir=OUTPUT_DIR):
    articles = _prepare(db_path)
    pages = {"index.html": _index_page(articles)}
    pages.update({f"{article['slug']}.html": _article_page(article) for article in articles})
    files = {
        **pages,
        "catalog-index.json": _catalog_index(articles),
        "search-index.json": _search_index(articles),
        "sitemap.xml": _sitemap(articles),
    }
    _write_output(output_dir, files)
    return {"articles": len(articles), "empty": sum(not article["text"] for article in articles)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Собрать публичный раздел вики NST")
    parser.add_argument("--db", default=str(DB_PATH), help="путь к SQLite-базе")
    parser.add_argument("--output", default=str(OUTPUT_DIR), help="каталог готовой вики")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    result = main(args.db, args.output)
    print(f"Вики: {result['articles']} статей, {result['empty']} пустых → {args.output}")

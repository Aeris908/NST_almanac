"""Публичная вики: только опубликованные снимки, безопасные страницы и статический deploy."""

import hashlib
import json
from pathlib import Path

import pytest

import build_all
from db import edit, wiki
from portal import file_publish
from portal.templates import load_template

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def build_wiki():
    import build_wiki
    return build_wiki


def published(slug, title, body_html="", db_path=None):
    article = wiki.create({
        "slug": slug,
        "title": title,
        "body_html": body_html,
        "legacy_source": "СЕКРЕТНЫЙ ИСХОДНИК VK",
        "legacy_metadata": {"history": [{"editor": "СЕКРЕТНЫЙ РЕДАКТОР"}]},
    }, "СЕКРЕТНЫЙ РЕДАКТОР", db_path=db_path)["article"]
    return wiki.publish(article["id"], "СЕКРЕТНЫЙ РЕДАКТОР", expect=1, db_path=db_path)["article"]


def test_public_build_uses_last_published_revision_and_keeps_empty_articles(build_wiki, db_path, tmp_path):
    public = published("public", "Публичная статья", "<h2>Раздел</h2><p>Публичный <strong>текст</strong></p>", db_path)
    edited = published("edited", "Опубликованное название", "<p>Стабильная публичная версия</p>", db_path)
    wiki.save(edited["id"], {
        "title": "Черновик-название",
        "body_html": "<p>СЕКРЕТ НЕОПУБЛИКОВАННОЙ ПРАВКИ</p>",
    }, "СЕКРЕТНЫЙ РЕДАКТОР", expect=1, db_path=db_path)
    published("empty", "Пустая статья", "", db_path)
    draft = wiki.create({
        "slug": "draft-only",
        "title": "Только черновик",
        "body_html": "<p>СЕКРЕТ ЧЕРНОВИКА</p>",
        "legacy_source": "СЕКРЕТНЫЙ ИСХОДНИК VK",
    }, "СЕКРЕТНЫЙ РЕДАКТОР", db_path=db_path)["article"]

    output = tmp_path / "wiki"
    output.mkdir()
    (output / "admin" / "src").mkdir(parents=True)
    (output / "admin" / "src" / "main.js").write_text("keep", encoding="utf-8")
    build_wiki.main(db_path=db_path, output_dir=output)

    assert {path.name for path in output.glob("*.html")} == {
        "index.html", "public.html", "edited.html", "empty.html",
    }
    assert (output / "admin" / "src" / "main.js").read_text(encoding="utf-8") == "keep"
    index = (output / "index.html").read_text(encoding="utf-8")
    article = (output / "public.html").read_text(encoding="utf-8")
    edited_page = (output / "edited.html").read_text(encoding="utf-8")
    empty_page = (output / "empty.html").read_text(encoding="utf-8")
    catalog = json.loads((output / "catalog-index.json").read_text(encoding="utf-8"))
    search = json.loads((output / "search-index.json").read_text(encoding="utf-8"))

    assert "Публичная статья" in index and "Пустая статья" in index
    assert 'import { mountWikiSearch } from "./assets/wiki.js";' in index
    assert 'mountWikiSearch({ root: document.getElementById("wiki-search") });' in index
    assert 'data-catalog-url="catalog-index.json"' in index
    assert 'data-search-url="search-index.json"' in index
    assert 'id="wiki-retry"' in index
    assert "Только черновик" not in index
    assert all(item["slug"] != draft["slug"] for item in search)
    assert "Публичный <strong>текст</strong>" in article
    assert 'id="razdel"' in article and 'href="#razdel"' in article
    assert "Стабильная публичная версия" in edited_page
    assert "Опубликованное название" in edited_page
    assert "Черновик-название" not in edited_page
    assert "СЕКРЕТ" not in index + article + edited_page + empty_page + json.dumps(
        [catalog, search], ensure_ascii=False)
    assert "В этой статье пока нет текста." in empty_page
    assert len(search) == 3
    assert all(set(item) == {"slug", "title", "url", "excerpt", "text", "published_at", "revision", "hash"}
               for item in search)
    assert all(item["url"] == f"/wiki/{item['slug']}.html" for item in search)
    assert catalog == [{key: value for key, value in item.items() if key != "text"} for item in search]
    manifest = json.loads((output / build_wiki.MANIFEST_NAME).read_text(encoding="utf-8"))
    assert {"catalog-index.json", "search-index.json"} <= set(manifest["files"])


def test_public_build_removes_only_previously_generated_stale_pages(build_wiki, db_path, tmp_path):
    removed = published("removed", "Удалённая после сборки", db_path=db_path)
    published("kept", "Оставшаяся статья", db_path=db_path)
    output = tmp_path / "wiki"
    build_wiki.main(db_path=db_path, output_dir=output)
    assert (output / "removed.html").exists()
    manifest = json.loads((output / ".nst-wiki-manifest.json").read_text(encoding="utf-8"))
    assert "removed.html" in manifest["files"]

    con = edit.connect(db_path)
    try:
        con.execute("delete from wiki_articles where id = ?", (removed["id"],))
        con.commit()
    finally:
        con.close()
    build_wiki.main(db_path=db_path, output_dir=output)

    assert not (output / "removed.html").exists()
    assert (output / "kept.html").exists()
    manifest = json.loads((output / ".nst-wiki-manifest.json").read_text(encoding="utf-8"))
    assert "removed.html" not in manifest["files"]


def test_soft_deleted_article_disappears_from_public_output_and_recover_returns_it(
    build_wiki, db_path, tmp_path
):
    removed = published("trashed", "Статья в корзине", "<p>Скрытый текст</p>", db_path)
    published("kept-public", "Оставшаяся публичная статья", db_path=db_path)
    output = tmp_path / "wiki"
    build_wiki.main(db_path=db_path, output_dir=output)
    assert (output / "trashed.html").exists()

    wiki.delete(removed["id"], "Лоровед", expect=1, db_path=db_path)
    build_wiki.main(db_path=db_path, output_dir=output)

    assert not (output / "trashed.html").exists()
    index = (output / "index.html").read_text(encoding="utf-8")
    search = (output / "search-index.json").read_text(encoding="utf-8")
    catalog = (output / "catalog-index.json").read_text(encoding="utf-8")
    sitemap = (output / "sitemap.xml").read_text(encoding="utf-8")
    manifest = json.loads((output / ".nst-wiki-manifest.json").read_text(encoding="utf-8"))
    assert "Статья в корзине" not in index + catalog + search + sitemap
    assert "trashed.html" not in manifest["files"]
    assert (output / "kept-public.html").exists()

    wiki.recover(removed["id"], "Лоровед", expect=1, db_path=db_path)
    build_wiki.main(db_path=db_path, output_dir=output)
    assert (output / "trashed.html").exists()
    assert "Статья в корзине" in (output / "search-index.json").read_text(encoding="utf-8")
    assert "Статья в корзине" in (output / "catalog-index.json").read_text(encoding="utf-8")
    assert "trashed.html" in (output / "sitemap.xml").read_text(encoding="utf-8")


def test_article_page_has_canonical_metadata_content_hash_and_safe_title(build_wiki, db_path, tmp_path):
    title = 'A <script> & "кавычка"'
    article = published("escaping", title, "<p>Безопасный текст</p><script>alert(1)</script>", db_path)
    output = tmp_path / "wiki"
    build_wiki.main(db_path=db_path, output_dir=output)
    page = (output / "escaping.html").read_text(encoding="utf-8")
    clean_body = wiki.get(article["slug"], db_path=db_path)["article"]["body_html"]
    expected_hash = hashlib.sha256(json.dumps(
        [title, clean_body], ensure_ascii=False, separators=(",", ":"),
    ).encode("utf-8")).hexdigest()

    assert "<script>alert(1)</script>" not in page
    assert "A &lt;script&gt; &amp; &quot;кавычка&quot;" in page
    assert '<link rel="canonical" href="https://almanac.nekketsu.site/wiki/escaping.html">' in page
    assert '<meta property="og:url" content="https://almanac.nekketsu.site/wiki/escaping.html">' in page
    assert '<meta name="description" content="Безопасный текст">' in page
    assert f'<meta name="nst-content-hash" content="{expected_hash}">' in page
    assert f'data-content-hash="{expected_hash}"' in page
    assert expected_hash[:12] in page
    assert 'name="robots" content="index, follow"' in page


def test_search_index_and_sitemap_are_deterministic_and_literal(build_wiki, db_path, tmp_path):
    published("percent", "100%_guide", "<p>Текст с % и _</p>", db_path)
    output = tmp_path / "wiki"
    build_wiki.main(db_path=db_path, output_dir=output)
    first = (output / "search-index.json").read_bytes()
    first_catalog = (output / "catalog-index.json").read_bytes()
    build_wiki.main(db_path=db_path, output_dir=output)
    assert (output / "search-index.json").read_bytes() == first
    assert (output / "catalog-index.json").read_bytes() == first_catalog

    search = json.loads(first)
    assert "100%_guide" in search[0]["title"]
    assert "%" in search[0]["text"] and "_" in search[0]["text"]
    sitemap = (output / "sitemap.xml").read_text(encoding="utf-8")
    assert "https://almanac.nekketsu.site/wiki/" in sitemap
    assert "https://almanac.nekketsu.site/wiki/percent.html" in sitemap
    assert "draft-only" not in sitemap


def test_unsafe_or_reserved_slug_stops_before_replacing_pages(build_wiki, db_path, tmp_path):
    article = published("safe", "Безопасная", db_path=db_path)
    output = tmp_path / "wiki"
    output.mkdir()
    existing = output / "index.html"
    existing.write_text("keep", encoding="utf-8")
    con = edit.connect(db_path)
    try:
        con.execute("update wiki_articles set slug = ? where id = ?", ("../escape", article["id"]))
        con.commit()
        with pytest.raises(ValueError, match="slug"):
            build_wiki.main(db_path=db_path, output_dir=output)
        assert existing.read_text(encoding="utf-8") == "keep"
        con.execute("update wiki_articles set slug = ? where id = ?", ("index", article["id"]))
        con.commit()
        with pytest.raises(ValueError, match="index"):
            build_wiki.main(db_path=db_path, output_dir=output)
        assert existing.read_text(encoding="utf-8") == "keep"
    finally:
        con.close()


def test_styled_headings_keep_their_anchor_and_toc(build_wiki, db_path, tmp_path):
    published("styled", "Стили", '<h2 style="text-align: center">Styled <em>heading</em></h2>', db_path)
    output = tmp_path / "wiki"
    build_wiki.main(db_path=db_path, output_dir=output)
    page = (output / "styled.html").read_text(encoding="utf-8")
    assert '<h2 style="text-align: center" id="styled-heading">Styled <em>heading</em></h2>' in page
    assert 'href="#styled-heading"' in page


def test_template_markers_inside_content_are_not_substituted_again(build_wiki, db_path, tmp_path):
    published("marker", "@@BODY@@ <script>", "<p>Настоящий текст</p>", db_path)
    output = tmp_path / "wiki"
    build_wiki.main(db_path=db_path, output_dir=output)
    page = (output / "marker.html").read_text(encoding="utf-8")
    assert "<h1>@@BODY@@ &lt;script&gt;</h1>" in page
    assert '<meta property="og:title" content="@@BODY@@ &lt;script&gt;">' in page
    assert "<h1><p>" not in page


def test_latest_publication_date_uses_the_newest_revision(build_wiki, db_path, tmp_path, monkeypatch):
    monkeypatch.setattr(edit, "_now", lambda: "2026-01-02 10:00:00")
    published("aaa-old", "A — старая", db_path=db_path)
    monkeypatch.setattr(edit, "_now", lambda: "2026-03-04 10:00:00")
    published("zzz-new", "Z — новая", db_path=db_path)
    output = tmp_path / "wiki"
    build_wiki.main(db_path=db_path, output_dir=output)
    index = (output / "index.html").read_text(encoding="utf-8")
    assert "<dt>Последняя публикация</dt><dd>4 марта 2026</dd>" in index


def test_draft_slug_is_validated_before_public_files_change(build_wiki, db_path, tmp_path):
    draft = wiki.create({"slug": "draft", "title": "Черновик"}, "tester", db_path=db_path)["article"]
    output = tmp_path / "wiki"
    output.mkdir()
    existing = output / "index.html"
    existing.write_text("keep", encoding="utf-8")
    con = edit.connect(db_path)
    try:
        con.execute("update wiki_articles set slug = '../draft' where id = ?", (draft["id"],))
        con.commit()
        with pytest.raises(ValueError, match="slug"):
            build_wiki.main(db_path=db_path, output_dir=output)
        assert existing.read_text(encoding="utf-8") == "keep"
    finally:
        con.close()


def test_public_build_refuses_project_root_as_output(build_wiki, db_path, tmp_path, monkeypatch):
    published("safe", "Безопасная", db_path=db_path)
    site = tmp_path / "site"
    site.mkdir()
    foreign = site / "foreign.html"
    foreign.write_text("keep", encoding="utf-8")
    monkeypatch.setattr(build_wiki, "ROOT", site)
    with pytest.raises(ValueError, match="каталог"):
        build_wiki.main(db_path=db_path, output_dir=site)
    assert foreign.read_text(encoding="utf-8") == "keep"


def test_public_build_refuses_html_it_does_not_own(build_wiki, db_path, tmp_path):
    published("safe", "Безопасная", db_path=db_path)
    output = tmp_path / "wiki"
    output.mkdir()
    foreign = output / "foreign.html"
    foreign.write_text("keep", encoding="utf-8")
    with pytest.raises(ValueError, match="не принадлежит"):
        build_wiki.main(db_path=db_path, output_dir=output)
    assert foreign.read_text(encoding="utf-8") == "keep"
    assert not (output / "index.html").exists()


def test_deploy_copies_public_wiki_and_only_compiled_admin_files(tmp_path, monkeypatch):
    root = tmp_path / "site"
    public = root / "wiki"
    (public / "assets").mkdir(parents=True)
    (public / "index.html").write_text("index", encoding="utf-8")
    (public / "article.html").write_text("article", encoding="utf-8")
    (public / "search-index.json").write_text("[]", encoding="utf-8")
    (public / "catalog-index.json").write_text("[]", encoding="utf-8")
    (public / "sitemap.xml").write_text("<urlset/>", encoding="utf-8")
    (public / "assets" / "wiki.js").write_text("export {}", encoding="utf-8")
    (public / "assets" / "wiki.css").write_text("body{}", encoding="utf-8")
    (public / ".nst-wiki-manifest.json").write_text(json.dumps({
        "version": 1,
        "files": ["index.html", "article.html", "catalog-index.json", "search-index.json", "sitemap.xml"],
    }), encoding="utf-8")
    admin = public / "admin"
    for name in ("assets", "src", "test", "node_modules"):
        (admin / name).mkdir(parents=True)
    (admin / "index.html").write_text("admin", encoding="utf-8")
    (admin / "assets" / "admin.js").write_text("export {}", encoding="utf-8")
    (admin / "src" / "main.js").write_text("source", encoding="utf-8")
    (admin / "test" / "app.test.js").write_text("test", encoding="utf-8")
    (admin / "node_modules" / "ignored.js").write_text("dependency", encoding="utf-8")
    (admin / "package.json").write_text("{}", encoding="utf-8")
    (admin / "vite.config.js").write_text("source", encoding="utf-8")
    monkeypatch.setattr(build_all, "ROOT", root)
    monkeypatch.setattr(build_all, "DEPLOY_DIR", root / "deploy")
    stale = build_all.DEPLOY_DIR / "wiki" / "stale.html"
    stale.parent.mkdir(parents=True)
    stale.write_text("stale", encoding="utf-8")
    (stale.parent / "assets").mkdir()
    (stale.parent / "assets" / "old.js").write_text("stale asset", encoding="utf-8")
    (stale.parent / ".nst-wiki-manifest.json").write_text(json.dumps({
        "version": 1, "files": ["stale.html", "assets/old.js"],
    }), encoding="utf-8")
    admin_target = stale.parent / "admin"
    (admin_target / "assets").mkdir(parents=True)
    (admin_target / "assets" / "old.js").write_text("old", encoding="utf-8")
    (admin_target / ".nst-wiki-admin-manifest.json").write_text(json.dumps({
        "version": 1, "files": ["assets/old.js"],
    }), encoding="utf-8")

    build_all.copy_to_deploy()

    target = build_all.DEPLOY_DIR / "wiki"
    for name in ("index.html", "article.html", "catalog-index.json", "search-index.json", "sitemap.xml"):
        assert (target / name).exists()
    assert (target / "assets" / "wiki.js").exists()
    assert (target / "assets" / "wiki.css").exists()
    assert (target / "admin" / "index.html").exists()
    assert (target / "admin" / "assets" / "admin.js").exists()
    for name in ("src", "test", "node_modules", "package.json", "vite.config.js"):
        assert not (target / "admin" / name).exists()
    assert not stale.exists()
    assert not (target / "assets" / "old.js").exists()
    assert (target / ".nst-wiki-manifest.json").exists()
    assert (target / "admin" / ".nst-wiki-admin-manifest.json").exists()
    public_manifest = json.loads((target / ".nst-wiki-manifest.json").read_text(encoding="utf-8"))
    assert set(public_manifest["files"]) == {
        "index.html", "article.html", "catalog-index.json", "search-index.json", "sitemap.xml",
        "assets/wiki.js", "assets/wiki.css",
    }


def test_deploy_refuses_unowned_or_extra_public_assets(tmp_path, monkeypatch):
    root = tmp_path / "site"
    public = root / "wiki"
    (public / "assets").mkdir(parents=True)
    (public / "index.html").write_text("index", encoding="utf-8")
    (public / "assets" / "wiki.js").write_text("export {}", encoding="utf-8")
    (public / "assets" / "wiki.css").write_text("body{}", encoding="utf-8")
    (public / ".nst-wiki-manifest.json").write_text(json.dumps({
        "version": 1, "files": ["index.html"],
    }), encoding="utf-8")
    monkeypatch.setattr(build_all, "ROOT", root)
    monkeypatch.setattr(build_all, "DEPLOY_DIR", root / "deploy")
    target = build_all.DEPLOY_DIR / "wiki"
    (target / "assets").mkdir(parents=True)
    foreign = target / "assets" / "foreign.js"
    foreign.write_text("keep", encoding="utf-8")

    with pytest.raises(ValueError, match="не принадлежат"):
        build_all.copy_to_deploy()
    assert foreign.read_text(encoding="utf-8") == "keep"
    assert not (target / "index.html").exists()

    foreign.unlink()
    extra = public / "assets" / "extra.js"
    extra.write_text("do not publish", encoding="utf-8")
    with pytest.raises(ValueError, match="assets"):
        build_all.copy_to_deploy()
    assert not (target / "index.html").exists()


def _tree_bytes(directory):
    return {path.relative_to(directory).as_posix(): path.read_bytes()
            for path in directory.rglob("*") if path.is_file()}


def _symlink(link, target, *, directory=False):
    try:
        link.symlink_to(target, target_is_directory=directory)
    except OSError as error:
        pytest.skip(f"создание symlink недоступно: {error}")


def _deploy_sources(tmp_path, monkeypatch):
    root = tmp_path / "site"
    public = root / "wiki"
    (public / "assets").mkdir(parents=True)
    (public / "index.html").write_text("new index", encoding="utf-8")
    (public / "article.html").write_text("new article", encoding="utf-8")
    (public / "assets" / "wiki.js").write_text("new js", encoding="utf-8")
    (public / "assets" / "wiki.css").write_text("new css", encoding="utf-8")
    (public / build_all.WIKI_MANIFEST).write_text(json.dumps({
        "version": 1, "files": ["index.html", "article.html"],
    }), encoding="utf-8")
    admin = public / "admin"
    (admin / "assets").mkdir(parents=True)
    (admin / "index.html").write_text("new admin", encoding="utf-8")
    (admin / "assets" / "admin.js").write_text("new admin js", encoding="utf-8")
    monkeypatch.setattr(build_all, "ROOT", root)
    monkeypatch.setattr(build_all, "DEPLOY_DIR", root / "deploy")
    return root, public, admin


def _old_deploy_targets(root):
    public = root / "deploy" / "wiki"
    public.mkdir(parents=True)
    (public / "index.html").write_text("old index", encoding="utf-8")
    (public / build_all.WIKI_MANIFEST).write_text(json.dumps({
        "version": 1, "files": ["index.html"],
    }), encoding="utf-8")
    admin = public / "admin"
    admin.mkdir()
    (admin / "index.html").write_text("old admin", encoding="utf-8")
    (admin / "assets").mkdir()
    (admin / "assets" / "admin.js").write_text("old admin js", encoding="utf-8")
    (admin / build_all.ADMIN_MANIFEST).write_text(json.dumps({
        "version": 1, "files": ["index.html", "assets/admin.js"],
    }), encoding="utf-8")
    return public, admin


@pytest.mark.parametrize("kind", ["public-html", "public-asset", "admin-html", "admin-asset"])
def test_deploy_refuses_symlink_source_files(tmp_path, monkeypatch, kind):
    root, public, admin = _deploy_sources(tmp_path, monkeypatch)
    public_target, admin_target = _old_deploy_targets(root)
    outside = tmp_path / "outside.js"
    outside.write_text("SECRET OUTSIDE", encoding="utf-8")
    if kind == "public-html":
        source, target, copy = public / "index.html", public_target, build_all._copy_public_wiki
    elif kind == "public-asset":
        source, target, copy = public / "assets" / "wiki.js", public_target, build_all._copy_public_wiki
    elif kind == "admin-html":
        source, target, copy = admin / "index.html", admin_target, build_all._copy_admin
    else:
        source, target, copy = admin / "assets" / "admin.js", admin_target, build_all._copy_admin
    source.unlink()
    _symlink(source, outside)
    before = _tree_bytes(target)

    with pytest.raises(ValueError, match="ссыл"):
        copy(public if kind.startswith("public") else admin, target)

    assert _tree_bytes(target) == before


@pytest.mark.parametrize("kind", ["public-root", "admin-assets"])
def test_deploy_refuses_symlink_source_directories(tmp_path, monkeypatch, kind):
    root, public, admin = _deploy_sources(tmp_path, monkeypatch)
    public_target, admin_target = _old_deploy_targets(root)
    if kind == "public-root":
        real = tmp_path / "real-wiki"
        public.rename(real)
        _symlink(public, real, directory=True)
        target, copy = public_target, build_all._copy_public_wiki
    else:
        real = tmp_path / "real-admin-assets"
        (admin / "assets").rename(real)
        _symlink(admin / "assets", real, directory=True)
        target, copy = admin_target, build_all._copy_admin
    before = _tree_bytes(target)

    with pytest.raises(ValueError, match="ссыл"):
        copy(public if kind == "public-root" else admin, target)

    assert _tree_bytes(target) == before


def _mock_link(monkeypatch, path, kind):
    original = getattr(Path, f"is_{kind}")

    def is_link(self):
        return self == path or original(self)

    monkeypatch.setattr(Path, f"is_{kind}", is_link)


@pytest.mark.parametrize("kind", [
    "symlink-root", "symlink-file", "symlink-parent",
    "junction-root", "junction-file", "junction-parent",
])
def test_stage_sources_refuses_source_links_without_privilege(tmp_path, monkeypatch, kind):
    root = tmp_path / "source"
    (root / "assets").mkdir(parents=True)
    (root / "index.html").write_text("index", encoding="utf-8")
    (root / "assets" / "wiki.js").write_text("script", encoding="utf-8")
    target = tmp_path / "target"
    link_kind, position = kind.split("-", 1)
    marked = root if position == "root" else root / "index.html" if position == "file" else root / "assets"
    _mock_link(monkeypatch, marked, link_kind)
    sources = {"index.html": root / "index.html", "assets/wiki.js": root / "assets" / "wiki.js"}

    with pytest.raises(ValueError, match="ссыл"):
        with file_publish.stage_sources(target, sources, root):
            pass

    assert not target.exists()


@pytest.mark.parametrize("kind", ["source-parent", "target-parent"])
def test_publish_link_checks_work_without_junction_support(tmp_path, monkeypatch, kind):
    root = tmp_path / "root"
    target = tmp_path / "target"
    staged = tmp_path / "staged"
    (root / "assets").mkdir(parents=True)
    target.mkdir()
    staged.mkdir()
    (root / "assets" / "new.js").write_text("content", encoding="utf-8")
    (staged / "assets").mkdir()
    (staged / "assets" / "new.js").write_text("content", encoding="utf-8")
    marked = root / "assets" if kind == "source-parent" else target / "assets"
    _mock_link(monkeypatch, marked, "symlink")
    monkeypatch.delattr(Path, "is_junction", raising=False)

    with pytest.raises(ValueError, match="ссыл"):
        if kind == "source-parent":
            with file_publish.stage_sources(
                target, {"assets/new.js": root / "assets" / "new.js"}, root
            ):
                pass
        else:
            file_publish.replace_files(staged, target, {"assets/new.js"}, set(), ".manifest.json")


@pytest.mark.parametrize("kind", ["junction-root", "junction-parent"])
def test_publish_refuses_target_junctions_without_privilege(tmp_path, monkeypatch, kind):
    staged = tmp_path / "staged"
    target = tmp_path / "target"
    staged.mkdir()
    target.mkdir()
    if kind == "junction-parent":
        (staged / "assets").mkdir()
        (target / "assets").mkdir()
        (staged / "assets" / "new.js").write_text("new", encoding="utf-8")
        files = {"assets/new.js"}
        _mock_link(monkeypatch, target / "assets", "junction")
    else:
        (staged / "index.html").write_text("new", encoding="utf-8")
        files = {"index.html"}
        _mock_link(monkeypatch, target, "junction")

    with pytest.raises(ValueError, match="ссыл"):
        file_publish.replace_files(staged, target, files, set(), ".manifest.json")


def test_public_wiki_deploy_rolls_back_when_second_replace_fails(tmp_path, monkeypatch):
    root = tmp_path / "site"
    public = root / "wiki"
    (public / "assets").mkdir(parents=True)
    (public / "index.html").write_text("new index", encoding="utf-8")
    (public / "article.html").write_text("new article", encoding="utf-8")
    (public / "assets" / "wiki.js").write_text("new js", encoding="utf-8")
    (public / "assets" / "wiki.css").write_text("new css", encoding="utf-8")
    (public / ".nst-wiki-manifest.json").write_text(json.dumps({
        "version": 1, "files": ["index.html", "article.html"],
    }), encoding="utf-8")
    monkeypatch.setattr(build_all, "ROOT", root)
    monkeypatch.setattr(build_all, "DEPLOY_DIR", root / "deploy")
    target = build_all.DEPLOY_DIR / "wiki"
    target.mkdir(parents=True)
    (target / "index.html").write_text("old index", encoding="utf-8")
    (target / "stale.html").write_text("old stale", encoding="utf-8")
    (target / ".nst-wiki-manifest.json").write_text(json.dumps({
        "version": 1, "files": ["index.html", "stale.html"],
    }), encoding="utf-8")
    before = _tree_bytes(target)
    original_replace = Path.replace
    calls = 0

    def fail_second(path, destination):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("injected replace failure")
        return original_replace(path, destination)

    monkeypatch.setattr(Path, "replace", fail_second)
    with pytest.raises(OSError, match="injected"):
        build_all._copy_public_wiki(public, target)

    assert calls == 2
    assert _tree_bytes(target) == before


@pytest.mark.parametrize("failure", ["second", "stale", "manifest"])
def test_publish_rollback_does_not_retry_the_failed_mutation(tmp_path, monkeypatch, failure):
    staged = tmp_path / "staged"
    target = tmp_path / "target"
    staged.mkdir()
    target.mkdir()
    for name in ("a.html", "b.html"):
        (staged / name).write_text(f"new {name}", encoding="utf-8")
        (target / name).write_text(f"old {name}", encoding="utf-8")
    (target / "stale.html").write_text("old stale", encoding="utf-8")
    manifest = ".manifest.json"
    (target / manifest).write_text("old manifest", encoding="utf-8")
    before = _tree_bytes(target)
    original_replace = Path.replace
    original_unlink = Path.unlink
    blocked = target / ("b.html" if failure == "second" else
                        "stale.html" if failure == "stale" else manifest)

    def fail_replace(path, destination):
        if Path(destination) == blocked:
            raise OSError("injected persistent replace failure")
        return original_replace(path, destination)

    def fail_unlink(path, *args, **kwargs):
        if Path(path) == blocked:
            raise OSError("injected persistent unlink failure")
        return original_unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "replace", fail_replace)
    monkeypatch.setattr(Path, "unlink", fail_unlink)
    message = ("injected persistent replace failure" if failure != "stale" else
               "injected persistent unlink failure")
    with pytest.raises(OSError, match=message):
        file_publish.replace_files(staged, target, {"a.html", "b.html"}, {"stale.html"}, manifest)

    assert _tree_bytes(target) == before


def test_publish_rollback_removes_directory_created_before_failed_replace(tmp_path, monkeypatch):
    staged = tmp_path / "staged"
    target = tmp_path / "target"
    (staged / "assets").mkdir(parents=True)
    target.mkdir()
    source = staged / "assets" / "new.js"
    source.write_text("new", encoding="utf-8")
    original_replace = Path.replace

    def fail_first(path, destination):
        if Path(destination) == target / "assets" / "new.js":
            raise OSError("injected replace failure")
        return original_replace(path, destination)

    monkeypatch.setattr(Path, "replace", fail_first)
    with pytest.raises(OSError, match="injected"):
        file_publish.replace_files(staged, target, {"assets/new.js"}, set(), ".manifest.json")

    assert _tree_bytes(target) == {}
    assert not (target / "assets").exists()


def test_publish_rollback_continues_after_one_restore_fails(tmp_path, monkeypatch):
    staged = tmp_path / "staged"
    target = tmp_path / "target"
    staged.mkdir()
    target.mkdir()
    for name in ("a.html", "b.html", "c.html"):
        (staged / name).write_text(f"new {name}", encoding="utf-8")
        (target / name).write_text(f"old {name}", encoding="utf-8")
    original_replace = Path.replace
    original_copy2 = file_publish.shutil.copy2
    failed = False

    def fail_c(path, destination):
        nonlocal failed
        if Path(destination) == target / "c.html":
            failed = True
            raise OSError("injected publication failure")
        return original_replace(path, destination)

    def fail_restore_b(source, destination, *args, **kwargs):
        if failed and Path(destination) == target / "b.html":
            raise OSError("injected restore failure")
        return original_copy2(source, destination, *args, **kwargs)

    monkeypatch.setattr(Path, "replace", fail_c)
    monkeypatch.setattr(file_publish.shutil, "copy2", fail_restore_b)
    with pytest.raises(RuntimeError, match="откат завершился ошибкой.*b.html"):
        file_publish.replace_files(staged, target, {"a.html", "b.html", "c.html"}, set(), ".manifest.json")

    assert (target / "a.html").read_text(encoding="utf-8") == "old a.html"
    assert (not (target / "b.html").exists()
            or (target / "b.html").read_text(encoding="utf-8") == "new b.html")
    assert (target / "c.html").read_text(encoding="utf-8") == "old c.html"
    assert not (target / ".manifest.json").exists()


@pytest.mark.parametrize("failure", ["second", "manifest"])
def test_public_wiki_build_rolls_back_the_whole_managed_tree(
    build_wiki, tmp_path, monkeypatch, failure
):
    output = tmp_path / "wiki"
    (output / "admin").mkdir(parents=True)
    (output / "index.html").write_text("old index", encoding="utf-8")
    (output / "stale.html").write_text("old stale", encoding="utf-8")
    (output / "admin" / "keep.js").write_text("keep", encoding="utf-8")
    (output / build_wiki.MANIFEST_NAME).write_text(json.dumps({
        "version": 1, "files": ["index.html", "stale.html"],
    }), encoding="utf-8")
    before = _tree_bytes(output)
    original_replace = Path.replace
    calls = 0

    def fail_replace(path, destination):
        nonlocal calls
        calls += 1
        if failure == "manifest" and Path(destination).name == build_wiki.MANIFEST_NAME:
            raise OSError("injected manifest failure")
        if failure == "second" and calls == 2:
            raise OSError("injected replace failure")
        return original_replace(path, destination)

    monkeypatch.setattr(Path, "replace", fail_replace)
    with pytest.raises(OSError, match="injected"):
        build_wiki._write_output(output, {"index.html": "new index", "new.html": "new page"})

    assert _tree_bytes(output) == before
    assert not (output / "new.html").exists()
    assert (output / "stale.html").exists()


def test_deploy_refuses_to_delete_unowned_public_html(tmp_path, monkeypatch):
    root = tmp_path / "site"
    public = root / "wiki"
    public.mkdir(parents=True)
    (public / "index.html").write_text("index", encoding="utf-8")
    (public / ".nst-wiki-manifest.json").write_text(json.dumps({
        "version": 1, "files": ["index.html"],
    }), encoding="utf-8")
    (public / "assets").mkdir()
    (public / "assets" / "wiki.js").write_text("export {}", encoding="utf-8")
    (public / "assets" / "wiki.css").write_text("body{}", encoding="utf-8")
    monkeypatch.setattr(build_all, "ROOT", root)
    monkeypatch.setattr(build_all, "DEPLOY_DIR", root / "deploy")
    target = build_all.DEPLOY_DIR / "wiki"
    target.mkdir(parents=True)
    foreign = target / "foreign.html"
    foreign.write_text("keep", encoding="utf-8")

    with pytest.raises(ValueError, match="не принадлежат"):
        build_all.copy_to_deploy()
    assert foreign.read_text(encoding="utf-8") == "keep"
    assert not (target / "index.html").exists()


def test_deploy_refuses_to_replace_unowned_admin_files(tmp_path, monkeypatch):
    root = tmp_path / "site"
    public = root / "wiki"
    public.mkdir(parents=True)
    (public / "index.html").write_text("index", encoding="utf-8")
    (public / ".nst-wiki-manifest.json").write_text(json.dumps({
        "version": 1, "files": ["index.html"],
    }), encoding="utf-8")
    (public / "assets").mkdir()
    (public / "assets" / "wiki.js").write_text("export {}", encoding="utf-8")
    (public / "assets" / "wiki.css").write_text("body{}", encoding="utf-8")
    admin = public / "admin"
    (admin / "assets").mkdir(parents=True)
    (admin / "index.html").write_text("admin", encoding="utf-8")
    (admin / "assets" / "admin.js").write_text("new", encoding="utf-8")
    monkeypatch.setattr(build_all, "ROOT", root)
    monkeypatch.setattr(build_all, "DEPLOY_DIR", root / "deploy")
    target = build_all.DEPLOY_DIR / "wiki" / "admin"
    target.mkdir(parents=True)
    foreign = target / "manual.html"
    foreign.write_text("keep", encoding="utf-8")

    with pytest.raises(ValueError, match="не принадлежат"):
        build_all.copy_to_deploy()
    assert foreign.read_text(encoding="utf-8") == "keep"
    assert not (target / "index.html").exists()


def test_full_build_generates_wiki_after_the_other_pages(monkeypatch):
    calls = []
    monkeypatch.setattr(build_all.subprocess, "run", lambda cmd, **kwargs: calls.append(Path(cmd[1]).name))
    build_all.build_pages(from_store=True)
    assert "build_wiki.py" in calls
    assert calls.index("build_wiki.py") > calls.index("build_queue_page.py")


def test_every_portal_template_links_to_the_public_wiki():
    for name in ("landing_page.html", "soccer_page.html", "quotes_page.html",
                 "players_page.html", "queue_page.html"):
        assert 'href="wiki/index.html"' in load_template(name), name


def test_editor_cannot_reserve_the_public_index_slug(db_path):
    with pytest.raises(edit.EditError, match="index"):
        wiki.create({"slug": "index", "title": "Индекс"}, "tester", db_path=db_path)


def test_catalog_canonical_matches_its_sitemap_origin():
    from build_wiki import SITE_URL, _index_page
    index = _index_page([])
    url = f"{SITE_URL}/wiki/index.html"
    assert f'<link rel="canonical" href="{url}">' in index
    assert f'<meta property="og:url" content="{url}">' in index

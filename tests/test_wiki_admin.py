import json
from pathlib import Path

import build_all

ROOT = Path(__file__).resolve().parent.parent
ADMIN = ROOT / "wiki" / "admin"


def test_admin_entry_is_a_static_module_page():
    page = ADMIN / "index.html"
    assert page.exists(), "нет статической страницы wiki/admin/index.html"
    text = page.read_text(encoding="utf-8")
    assert '<html lang="ru">' in text
    assert 'name="nst-editor-api"' in text
    assert 'id="wiki-app"' in text
    assert 'type="module"' in text
    assert "./assets/" in text
    assert 'href="../../index.html"' in text


def test_admin_bundle_is_checked_in_and_has_no_runtime_cdn():
    scripts = list((ADMIN / "assets").glob("*.js"))
    styles = list((ADMIN / "assets").glob("*.css"))
    assert len(scripts) == 1 and scripts[0].stat().st_size > 10_000
    assert len(styles) == 1 and styles[0].stat().st_size > 1_000
    html = (ADMIN / "index.html").read_text(encoding="utf-8")
    assert scripts[0].name in html and styles[0].name in html
    assert "cdn." not in html and "unpkg.com" not in html


def test_admin_package_declares_the_local_editor_build():
    package = json.loads((ADMIN / "package.json").read_text(encoding="utf-8"))
    assert package["scripts"]["build"] == "vite build"
    assert package["scripts"]["test"] == "node --test test/*.test.js"
    assert package["dependencies"]["@tiptap/core"] == "3.35.0"
    assert package["dependencies"]["@tiptap/extension-table"] == "3.35.0"


def test_deploy_copies_only_the_admin_page_and_compiled_assets(tmp_path, monkeypatch):
    root = tmp_path / "site"
    admin = root / "wiki" / "admin"
    public = root / "wiki"
    public.mkdir(parents=True)
    (public / "index.html").write_text("<p>public</p>", encoding="utf-8")
    (public / ".nst-wiki-manifest.json").write_text(json.dumps({
        "version": 1, "files": ["index.html"],
    }), encoding="utf-8")
    (public / "assets").mkdir()
    (public / "assets" / "wiki.js").write_text("export {}", encoding="utf-8")
    (public / "assets" / "wiki.css").write_text("body{}", encoding="utf-8")
    (admin / "assets").mkdir(parents=True)
    (admin / "src").mkdir()
    (admin / "node_modules").mkdir()
    (admin / "index.html").write_text("<p>admin</p>", encoding="utf-8")
    (admin / "assets" / "wiki.js").write_text("export {}", encoding="utf-8")
    (admin / "assets" / "wiki.css").write_text("body{}", encoding="utf-8")
    (admin / "src" / "main.js").write_text("source", encoding="utf-8")
    (admin / "node_modules" / "ignored.js").write_text("dependency", encoding="utf-8")
    monkeypatch.setattr(build_all, "ROOT", root)
    monkeypatch.setattr(build_all, "DEPLOY_DIR", root / "deploy")
    stale = build_all.DEPLOY_DIR / "wiki" / "admin"
    (stale / "assets").mkdir(parents=True)
    (stale / "assets" / "old.js").write_text("stale", encoding="utf-8")
    (stale / ".nst-wiki-admin-manifest.json").write_text(json.dumps({
        "version": 1, "files": ["assets/old.js"],
    }), encoding="utf-8")

    build_all.copy_to_deploy()

    target = build_all.DEPLOY_DIR / "wiki" / "admin"
    assert (target / "index.html").read_text(encoding="utf-8") == "<p>admin</p>"
    assert (target / "assets" / "wiki.js").exists()
    assert (target / "assets" / "wiki.css").exists()
    assert not (target / "assets" / "old.js").exists()
    assert not (target / "src").exists()
    assert not (target / "node_modules").exists()

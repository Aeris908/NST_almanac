"""Подключение настоящего футбольного роутера к шаблону и релизному бандлу."""

import ast
from html.parser import HTMLParser
from pathlib import Path

from portal.templates import json_for_script, render

ROOT = Path(__file__).resolve().parents[1]


class Scripts(HTMLParser):
    """Собрать внешние скрипты в порядке исполнения страницы."""

    def __init__(self):
        super().__init__()
        self.sources = []

    def handle_starttag(self, tag, attrs):
        if tag == "script" and dict(attrs).get("src"):
            self.sources.append(dict(attrs))


def test_soccer_router_is_loaded_before_page_and_in_release():
    """Синтетический HTML использует модуль, который попадёт в ASSETS без запуска сборки."""
    page = render("soccer_page.html", {
        "EDITOR_API": ".", "MATCHES": 0, "GOALS": 0, "PLAYERS": 0,
        "SEASON_YEARS": "Годы не указаны", "DOSSIER_LINKS": "[]",
    }).replace("__DATA_PLACEHOLDER__", json_for_script({"profiles": [], "seasons": []}))
    scripts = Scripts()
    scripts.feed(page)
    names = [script["src"] for script in scripts.sources]
    assert names.count("soccer-router.js") == 1
    assert names.index("soccer-router.js") < names.index("soccer.js")
    assert "editor.js" not in names
    assert page.index('src="soccer.js"') < page.index("script.src = 'editor.js'")
    for script in scripts.sources:
        if script["src"] in {"soccer-router.js", "soccer.js"}:
            assert "async" not in script and "defer" not in script

    tree = ast.parse((ROOT / "build_all.py").read_text(encoding="utf-8"))
    assets = next(
        ast.literal_eval(node.value) for node in tree.body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "ASSETS" for target in node.targets)
    )
    assert assets.count("soccer-router.js") == 1
    assert assets.index("soccer-router.js") < assets.index("soccer.js")

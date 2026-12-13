"""Static HTML templates rendered by the build scripts.

Templates live in the repository-level ``templates/`` directory and use
``@@NAME@@`` markers for the values injected at build time.
"""

import json
import re
from pathlib import Path

TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"
TOKEN_PATTERN = re.compile(r"@@([A-Z0-9_]+)@@")


def json_for_script(value):
    """JSON для вставки внутрь <script>.

    Экранирует <, >, & и разделители строк U+2028/U+2029, чтобы строка из данных
    (например, цитата с ``</script>``) не разорвала script-элемент при HTML-парсинге.
    """
    return (
        json.dumps(value, ensure_ascii=False)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


# Только метаданные оформления страниц, а не поля БД. Генераторы данных не знают о шапке.
_READER_PAGES = {
    "landing_page.html": ("Альманах", "span"),
    "soccer_page.html": ("Футбол Goal 3", "h1"),
    "acme_compact.html": ("Баскетбол", "span"),
    "quotes_page.html": ("Золотой цитатник", "h1"),
    "players_page.html": ("Каталог игроков", "h1"),
    "player_page.html": ("Досье игрока", "span"),
    "wiki_article.html": ("Вики", "span"),
    "wiki_index.html": ("Вики", "span"),
    "search_page.html": ("Архив", "span"),
    "timeline_page.html": ("Хронология", "span"),
}


def reader_nav(name, *, nested=False):
    """Один компонент для корневых и вложенных страниц; редактор сохраняет прежний URL."""
    label, tag = _READER_PAGES[name]
    root = "../" if nested or name in {"player_page.html", "wiki_article.html", "wiki_index.html"} else ""
    editors = {
        "soccer_page.html": 'id="editorEntry" href="soccer.html?edit=1" aria-label="Редактор матчей"',
        "acme_compact.html": 'href="acme-editor.html" aria-label="Редактор ACME"',
    }
    values = {"ROOT": root, "BRAND": f"<{tag}>{label}</{tag}>",
              "EDITOR": editors.get(name, f'href="{root}wiki/admin/index.html" aria-label="Редактор вики"')}
    for key, page in (("PLAYERS", "players_page.html"), ("HISTORY", "timeline_page.html"),
                      ("SEARCH", "search_page.html")):
        values[key + "_CURRENT"] = ' aria-current="page"' if page == name else ""
    partial = (TEMPLATES_DIR / "reader_nav.html").read_text(encoding="utf-8")
    return TOKEN_PATTERN.sub(lambda match: values[match[1]], partial)


def load_template(name):
    """Прочитать шаблон и подставить общую шапку до токенов конкретной страницы."""
    text = (TEMPLATES_DIR / name).read_text(encoding="utf-8")
    return text.replace("@@READER_NAV@@", reader_nav(name)) if "@@READER_NAV@@" in text else text


def group_thousands(number):
    """``2504`` to the ``2 504`` spelling the templates print."""
    return f"{number:,}".replace(",", " ")


def render(name, values):
    """Substitute ``@@TOKEN@@`` markers; refuse to ship a page with an unfilled marker."""
    missing = []

    def substitute(match):
        key = match.group(1)
        if key not in values:
            missing.append(key)
            return match.group(0)
        return str(values[key])

    rendered = TOKEN_PATTERN.sub(substitute, load_template(name))
    if missing:
        raise KeyError(f"{name}: маркеры без значений: {', '.join(sorted(set(missing)))}")
    return rendered

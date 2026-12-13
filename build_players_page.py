# build_players_page.py
"""Build the NST player catalog page (players.html) — общая витрина боевых карточек."""
from html import escape
import re
import sys
from pathlib import Path

from db import store
from portal.players_dataset import build_players_dataset
from portal.templates import json_for_script, render
from portal.lazy_data import catalog_summary

sys.stdout.reconfigure(encoding="utf-8")
OUTPUT_PATH = Path("players.html")


def build_html(dataset):
    """Шаблон каталога с встроенными данными; render бросит KeyError на лишний маркер."""
    links = []
    for row in dataset.get("players", []):
        href = row.get("page_url") or ""
        if re.fullmatch(r"player/(?:[A-Za-z0-9_-]|%[0-9A-Fa-f]{2})+\.html", href):
            links.append(f'<li><a href="{escape(href, quote=True)}">{escape(str(row["nick"]))}</a></li>')
    return render("players_page.html", {
        "STATIC_PLAYER_LINKS": "".join(links),
        "PLAYERS_JSON": json_for_script(catalog_summary(dataset)),
    })


def main(db_path=store.DB_PATH):
    dataset = build_players_dataset(db_path)
    html = build_html(dataset)
    OUTPUT_PATH.write_text(html, encoding="utf-8")
    stats = dataset["stats"]
    print(f"Players page written to {OUTPUT_PATH.resolve()} ({len(html) / 1024:.1f} KB) | "
          f"игроков {stats['total_players']}, дисциплин {stats['disciplines_count']}")


if __name__ == "__main__":
    main()

"""Build the landing hub page (index.html) with the headline numbers from the soccer build."""

from html import escape
from urllib.parse import quote

import json
import sys
from pathlib import Path

from db import store
from db.acme import acme_from_db
from portal.acme_stats import build_statistics
from portal.site_payload import headline_tokens
from portal.templates import group_thousands, render

sys.stdout.reconfigure(encoding="utf-8")

HEADLINE_STATS_PATH = Path("data/headline_stats.json")
ACME_PATH = Path("data/acme_basketball.json")
ACME_REPORT_PATH = Path("data/acme_basketball_report.json")
OUTPUT_PATH = Path("index.html")


def leaderboard(rows):
    """Пять мест из общего рейтинга с прямой ссылкой на профиль."""
    links = []
    for row in rows[:5]:
        nick = row["player"]
        score = f'{row["active_elo"]:.1f}'.replace(".", ",")
        links.append(
            f'<li><a href="soccer.html#/player/{quote(nick, safe="")}">'
            f'<b>{int(row["rating_rank"]):02}</b><span>{escape(nick)}</span>'
            f'<strong>{score}</strong></a></li>'
        )
    return "".join(links) or "<li>Рейтинг пока не опубликован</li>"


def build_html(headline, acme_stats=None):
    stats = acme_stats or build_statistics({})
    summary = stats["summary"]
    values = headline_tokens(headline)
    values.update({
        "LEADERS": leaderboard(headline.get("leaders", [])),
        "ACME_MATCHES": group_thousands(summary["matches"]),
        "ACME_TOURNAMENTS": str(summary["tournaments"]),
        "ACME_SEASONS": str(summary["seasons"]),
        "ACME_PLAYERS": group_thousands(len(stats["leaders"])),
    })
    return render("landing_page.html", values)


def load_acme_statistics(db_path=store.DB_PATH):
    """Шапка портала читает тот же срез БД, что и подробный архив ACME."""
    metadata = {}
    if ACME_PATH.exists():
        metadata = json.loads(ACME_PATH.read_text(encoding="utf-8"))
    if ACME_REPORT_PATH.exists():
        metadata["report"] = json.loads(ACME_REPORT_PATH.read_text(encoding="utf-8"))
    return build_statistics(acme_from_db(db_path, metadata=metadata))


def main(db_path=store.DB_PATH):
    if not HEADLINE_STATS_PATH.exists():
        sys.exit(
            f"{HEADLINE_STATS_PATH} не найден — соберите сначала футбольный портал: "
            f"python build_nekketsu_portal_v2.py"
        )
    headline = json.loads(HEADLINE_STATS_PATH.read_text(encoding="utf-8"))
    acme_stats = load_acme_statistics(db_path)
    html_content = build_html(headline, acme_stats)

    OUTPUT_PATH.write_text(html_content, encoding="utf-8")
    print(f"Landing hub written to {OUTPUT_PATH.resolve()} ({len(html_content) / 1024:.1f} KB)")


if __name__ == "__main__":
    main()

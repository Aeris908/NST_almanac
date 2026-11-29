"""Build the ACME basketball protocol archive from its normalised carrier."""

import json
import sys
from html import escape
from pathlib import Path

from portal.acme_archive import build_archive, effective_scores
from portal.acme_stats import build_statistics
from portal.templates import group_thousands, json_for_script, render
from portal.ux_data import player_aliases

sys.stdout.reconfigure(encoding="utf-8")

CARRIER_PATH = Path("data/acme_basketball.json")
REPORT_PATH = Path("data/acme_basketball_report.json")
OUTPUT_PATH = Path("acme-basketball.html")


def build_html(carrier):
    stats = build_statistics(carrier)
    archive = build_archive(carrier)
    payload = {**stats, "archive": archive,
               "matches": [game for game in carrier.get("matches", []) if not game.get("review")]}
    featured = stats.get("featured") or {}
    sides = featured.get("sides") or [[], []]
    scores = effective_scores(featured) if featured else (0, 0)
    return render("acme_basketball_page.html", {
        "ACME_JSON": json_for_script(payload),
        "ACME_MATCHES": group_thousands(stats["summary"]["matches"]),
        "ACME_TOURNAMENTS": str(stats["summary"]["tournaments"]),
        "ACME_SEASONS": str(stats["summary"]["seasons"]),
        "ACME_PLAYERS": group_thousands(len(archive["players"])),
        "FEATURED_LEFT": escape(" + ".join(sides[0]) or "—"),
        "FEATURED_RIGHT": escape(" + ".join(sides[1]) or "—"),
        "FEATURED_SCORE_LEFT": escape(str(scores[0])),
        "FEATURED_SCORE_RIGHT": escape(str(scores[1])),
        "FEATURED_TOURNAMENT": escape(featured.get("tournament") or "ACME"),
        "FEATURED_STAGE": escape(featured.get("stage") or "Протокол матча"),
    })


def main():
    if not CARRIER_PATH.exists():
        sys.exit(f"{CARRIER_PATH} не найден — сначала запустите collectors/sync_acme_basketball.py")
    carrier = json.loads(CARRIER_PATH.read_text(encoding="utf-8"))
    if REPORT_PATH.exists():
        carrier["report"] = json.loads(REPORT_PATH.read_text(encoding="utf-8"))
    carrier["player_aliases"] = player_aliases()
    html = build_html(carrier)
    OUTPUT_PATH.write_text(html, encoding="utf-8")
    stats = build_statistics(carrier)["summary"]
    print(f"ACME archive written to {OUTPUT_PATH.resolve()} ({len(html) / 1024:.1f} KB) | "
          f"матчей {stats['matches']}, турниров {stats['tournaments']}")


if __name__ == "__main__":
    main()

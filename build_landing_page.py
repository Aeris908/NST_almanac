"""Build the landing hub page (index.html) with the headline numbers from the soccer build."""

import json
import sys
from pathlib import Path

from portal.acme_stats import build_statistics
from portal.site_payload import headline_tokens
from portal.templates import group_thousands, render

sys.stdout.reconfigure(encoding="utf-8")

HEADLINE_STATS_PATH = Path("data/headline_stats.json")
ACME_PATH = Path("data/acme_basketball.json")
ACME_REPORT_PATH = Path("data/acme_basketball_report.json")
OUTPUT_PATH = Path("index.html")


def build_html(headline, acme_stats=None):
    stats = acme_stats or build_statistics({})
    summary = stats["summary"]
    values = headline_tokens(headline)
    values.update({
        "ACME_MATCHES": group_thousands(summary["matches"]),
        "ACME_TOURNAMENTS": str(summary["tournaments"]),
        "ACME_SEASONS": str(summary["seasons"]),
        "ACME_PLAYERS": group_thousands(len(stats["leaders"])),
    })
    return render("landing_page.html", values)


def main():
    if not HEADLINE_STATS_PATH.exists():
        sys.exit(
            f"{HEADLINE_STATS_PATH} не найден — соберите сначала футбольный портал: "
            f"python build_nekketsu_portal_v2.py"
        )
    headline = json.loads(HEADLINE_STATS_PATH.read_text(encoding="utf-8"))
    acme_stats = None
    if ACME_PATH.exists():
        carrier = json.loads(ACME_PATH.read_text(encoding="utf-8"))
        if ACME_REPORT_PATH.exists():
            carrier["report"] = json.loads(ACME_REPORT_PATH.read_text(encoding="utf-8"))
        acme_stats = build_statistics(carrier)
    html_content = build_html(headline, acme_stats)

    OUTPUT_PATH.write_text(html_content, encoding="utf-8")
    print(f"Landing hub written to {OUTPUT_PATH.resolve()} ({len(html_content) / 1024:.1f} KB)")


if __name__ == "__main__":
    main()

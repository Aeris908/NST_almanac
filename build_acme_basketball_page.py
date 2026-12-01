"""Build the ACME basketball protocol archive from its normalised carrier."""

import argparse
import json
import sys
from html import escape
from pathlib import Path

from db import acme_editor
from portal.acme_archive import build_archive, effective_scores
from portal.acme_stats import build_statistics
from portal.templates import group_thousands, json_for_script, render
from portal.ux_data import player_aliases

sys.stdout.reconfigure(encoding="utf-8")

CARRIER_PATH = Path("data/acme_basketball.json")
REPORT_PATH = Path("data/acme_basketball_report.json")
RESEARCH_PATH = Path("data/acme_tournament_research.json")
OUTPUT_PATH = Path("acme-basketball.html")


def build_html(carrier, *, research=None, editor_db=None):
    edits = acme_editor.Editor(editor_db, carrier).publication() if editor_db else {}
    match_edits = edits.get('match', {})
    if match_edits:
        def corrected(game):
            edit = match_edits.get(game['ref'], {})
            if 'scores' not in edit and 'note' not in edit:
                return game
            result = dict(game)
            if 'scores' in edit:
                result['scores'] = edit['scores']
            if 'note' in edit:
                # The original note is evidence used by overtime and series parsing.
                result['editor_note'] = edit['note']
            return result
        carrier = {**carrier, 'matches': [corrected(game) for game in carrier['matches']]}
    stats = build_statistics(carrier)
    archive = build_archive(carrier)
    for row in archive['tournaments']:
        edit = edits.get('tournament', {}).get(acme_editor.digest([row['name'], row['season'], row['kind']]), {})
        if 'title' in edit:
            row['description'] = row['description'].replace(f"«{row['name']}»", f"«{edit['title']}»", 1)
            row['name'] = edit['title']
        if 'note' in edit:
            row['editor_note'] = edit['note']
    links = edits.get('nickname', {})
    for row in archive['players']:
        link = links.get(row['player'])
        if link:
            row.update(canonical_player=link['nick'], catalog_slug=link['slug'],
                       identity_status='подтверждено редактором ACME', aliases=[])
    research = research or {}
    annotations = {row["id"]: research[row["id"]] for row in archive["tournaments"] if row["id"] in research}
    payload = {**stats, "archive": archive, "research": annotations,
               "matches": [game for game in carrier.get("matches", []) if not game.get("review")]}
    if links:
        payload['catalog_links'] = links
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
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--aliases", type=Path, help="Use an explicit player alias JSON export instead of SQLite")
    parser.add_argument('--with-acme-edits', action='store_true', help='Read audited edits from the configured ACME editor database')
    args = parser.parse_args()
    if not CARRIER_PATH.exists():
        sys.exit(f"{CARRIER_PATH} не найден — сначала запустите collectors/sync_acme_basketball.py")
    carrier = json.loads(CARRIER_PATH.read_text(encoding="utf-8"))
    if REPORT_PATH.exists():
        carrier["report"] = json.loads(REPORT_PATH.read_text(encoding="utf-8"))
    carrier["player_aliases"] = (json.loads(args.aliases.read_text(encoding="utf-8"))
                                 if args.aliases else player_aliases())
    research = json.loads(RESEARCH_PATH.read_text(encoding="utf-8"))
    if research.get("schema_version") != 1 or research.get("discipline") != "basketball":
        sys.exit(f"Неподдерживаемый формат: {RESEARCH_PATH}")
    html = build_html(carrier, research=research["tournaments"],
                      editor_db=acme_editor.database() if args.with_acme_edits else None)
    OUTPUT_PATH.write_text(html, encoding="utf-8")
    stats = build_statistics(carrier)["summary"]
    print(f"ACME archive written to {OUTPUT_PATH.resolve()} ({len(html) / 1024:.1f} KB) | "
          f"матчей {stats['matches']}, турниров {stats['tournaments']}")


if __name__ == "__main__":
    main()

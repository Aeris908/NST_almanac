"""Сборка ACME-архива из актуальной БД; JSON хранит только архивные метаданные."""

import argparse
import json
import sys
from html import escape
from pathlib import Path

from db import store, acme_editor
from db.acme import acme_from_db
from portal.acme_archive import build_archive, effective_scores
from portal.acme_chunks import acme_summary
from portal.acme_stats import build_statistics
from portal.player_pages import player_alias_urls
from portal.templates import group_thousands, json_for_script, render

sys.stdout.reconfigure(encoding="utf-8")

CARRIER_PATH = Path("data/acme_basketball.json")
REPORT_PATH = Path("data/acme_basketball_report.json")
OUTPUT_PATH = Path("acme-basketball.html")


def load_data(db_path=None, metadata=None):
    """Снимок для страницы/чанков; отсутствие JSON не заменяет БД и не скрывает её ошибки."""
    if metadata is None:
        metadata = json.loads(CARRIER_PATH.read_text(encoding="utf-8")) if CARRIER_PATH.exists() else {}
        if REPORT_PATH.exists():
            metadata["report"] = json.loads(REPORT_PATH.read_text(encoding="utf-8"))
    return acme_from_db(db_path or store.DB_PATH, metadata)


def build_html(carrier=None, *, db_path=None, chunk_dir=None, research=None, editor_db=None, profile_urls=None):
    """Отрисовать снимок читателя; без снимка прочитать БД.

    При явном db_path переданный carrier — только метаданные, не источник счёта.
    Без chunk_dir возвращается самодостаточный HTML без записи файлов. Если
    каталог site-data передан явно, подробности записываются туда по хешу.
    Чистый режим build_html(готовый_снимок) оставлен для тестов и сборки чанков.
    """
    if carrier is None or db_path is not None:
        carrier = load_data(db_path, carrier)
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
    for row in archive['players']:
        # Только полный, однозначный индекс постоянных страниц. Совпадения в свободном тексте не годятся.
        targets = {profile_urls[key] for name in (row["player"], row.get("canonical_player"))
                   if name and profile_urls and (key := name.strip().casefold()) in profile_urls}
        if len(targets) == 1 and None not in targets:
            row["archive_profile"] = targets.pop()
    research = research or {}
    annotations = {row["id"]: research[row["id"]] for row in archive["tournaments"] if row["id"] in research}
    payload = {**stats, "archive": archive, "research": annotations, "parity": carrier.get("parity"),
               "matches": [game for game in carrier.get("matches", []) if not game.get("review")]}
    if links:
        payload["catalog_links"] = links
    featured = stats.get("featured") or {}
    sides = featured.get("sides") or [[], []]
    scores = effective_scores(featured) if featured else (0, 0)
    public_payload = acme_summary(payload, chunk_dir) if chunk_dir is not None else payload
    return render("acme_compact.html" if chunk_dir is not None else "acme_basketball_page.html", {
        "ACME_JSON": json_for_script(public_payload),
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


def main(db_path=None, *, editor_db=None):
    carrier = load_data(db_path)
    research = json.loads(Path("data/acme_tournament_research.json").read_text(encoding="utf-8"))
    if research.get("schema_version") != 1 or research.get("discipline") != "basketball":
        raise ValueError("Неподдерживаемый формат исследования ACME")
    profiles = player_alias_urls(db_path or store.DB_PATH)
    options = dict(research=research["tournaments"], editor_db=editor_db, profile_urls=profiles)
    html = build_html(carrier, chunk_dir=OUTPUT_PATH.parent / "site-data", **options)
    OUTPUT_PATH.with_name("acme-full.html").write_text(build_html(carrier, **options), encoding="utf-8")
    OUTPUT_PATH.with_name("acme-editor.html").write_bytes(Path("templates/acme_editor.html").read_bytes())
    OUTPUT_PATH.write_text(html, encoding="utf-8")
    stats = build_statistics(carrier)["summary"]
    for row in carrier["parity"]["score_discrepancies"]:
        print(f"ACME parity {row['source']} / {row['source_ref']}: "
              f"БД {row['database_scores']} ({row['database_outcomes']}), "
              f"источник {row['source_effective_scores']} — {row['source_note']!r}. "
              "Автоматически не исправлено.", file=sys.stderr)
    print(f"ACME-архив записан в {OUTPUT_PATH.resolve()} ({len(html) / 1024:.1f} КБ) | "
          f"матчей {stats['matches']}, турниров {stats['tournaments']}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Сборка ACME-архива из SQLite/Postgres")
    parser.add_argument("--db", default=None, help="путь SQLite или DSN Postgres")
    parser.add_argument("--with-acme-edits", action="store_true", help="Применить проверенные правки ACME")
    args = parser.parse_args()
    main(args.db, editor_db=acme_editor.database() if args.with_acme_edits else None)

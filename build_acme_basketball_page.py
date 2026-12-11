"""Сборка ACME-архива из актуальной БД; JSON хранит только архивные метаданные."""

import argparse
import json
import sys
from html import escape
from pathlib import Path

from db import store
from db.acme import acme_from_db
from portal.acme_archive import build_archive, effective_scores
from portal.acme_chunks import acme_summary
from portal.acme_stats import build_statistics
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


def build_html(carrier=None, *, db_path=None, chunk_dir=None):
    """Отрисовать снимок читателя; без снимка прочитать БД.

    При явном db_path переданный carrier — только метаданные, не источник счёта.
    Без chunk_dir возвращается самодостаточный HTML без записи файлов. Если
    каталог site-data передан явно, подробности записываются туда по хешу.
    Чистый режим build_html(готовый_снимок) оставлен для тестов и сборки чанков.
    """
    if carrier is None or db_path is not None:
        carrier = load_data(db_path, carrier)
    stats = build_statistics(carrier)
    archive = build_archive(carrier)
    payload = {**stats, "archive": archive, "parity": carrier.get("parity"),
               "matches": [game for game in carrier.get("matches", []) if not game.get("review")]}
    featured = stats.get("featured") or {}
    sides = featured.get("sides") or [[], []]
    scores = effective_scores(featured) if featured else (0, 0)
    public_payload = acme_summary(payload, chunk_dir) if chunk_dir is not None else payload
    return render("acme_basketball_page.html", {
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


def main(db_path=None):
    carrier = load_data(db_path)
    html = build_html(carrier, chunk_dir=OUTPUT_PATH.parent / "site-data")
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
    main(parser.parse_args().db)

"""Собрать только проверяемые страницы в новый временный каталог, без build_all/deploy."""

import json
import shutil
import sys
from html import escape
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))

from fixture_db import build_fixture, close_connections
from run_offline import install_sandbox


def profile_score_cases(payload, summary):
    """Найти реальные строки fixture; не дописывать счета или матчи ради браузера."""
    cases = {"unknown": [], "known_zero": []}
    profiles = {row["player"]: row for row in summary["profiles"]}
    for profile in payload["profiles"]:
        for index, match in enumerate(profile.get("match_history", [])):
            unknown = (match.get("score_kind") == "unknown"
                       or match.get("score_for") is None or match.get("score_against") is None)
            known_zero = (not unknown and match.get("score_for") == 0
                          and match.get("score_against") == 0 and not match.get("is_series")
                          and not match.get("is_technical")
                          and match.get("score_kind") not in {"series", "penalties"})
            if unknown or known_zero:
                cases["unknown" if unknown else "known_zero"].append({
                    "player": profile["player"], "history_index": index, "match": match,
                    "history_count": len(profile["match_history"]),
                    "lazy_url": profiles[profile["player"]]["lazy_url"],
                })
    selected = {}
    for kind, rows in cases.items():
        if not rows:
            raise AssertionError(f"В новом carrier-fixture отсутствует настоящий случай {kind}")
        selected[kind] = min(rows, key=lambda row: (row["history_count"], row["player"], row["history_index"]))
    return selected


def prepare(directory):
    """HTML и чанки происходят из тех же генераторов, что публичные страницы."""
    install_sandbox()
    directory = Path(directory).resolve()
    if not directory.is_relative_to(ROOT / "scratch"):
        raise ValueError("Браузерная сборка разрешена только внутри scratch/")
    if directory.exists():
        raise ValueError("Браузерной сборке нужен новый каталог")
    directory.mkdir(parents=True)
    db_path = build_fixture(directory / "fixture.db")
    from db import store

    store.DB_PATH = db_path
    import build_acme_basketball_page as acme
    from portal.build_soccer import DATA_PLACEHOLDER, compose_payload, reader_tokens
    from portal.lazy_data import soccer_summary
    from portal.site_payload import headline_tokens
    from portal.templates import json_for_script, render

    with close_connections():
        payload = compose_payload(db_path)
    summary = soccer_summary(payload, directory / "site-data")
    html = render("soccer_page.html", {
        **headline_tokens(payload["headline"]), **reader_tokens(payload, db_path), "EDITOR_API": escape(".", quote=True),
    }).replace(DATA_PLACEHOLDER, json_for_script(summary))
    (directory / "soccer.html").write_text(html, encoding="utf-8")

    # Штатная точка входа использует читатель БД и пишет ленивые данные рядом с OUTPUT_PATH.
    with patch.object(acme, "OUTPUT_PATH", directory / "acme-basketball.html"), close_connections():
        acme.main(db_path)

    import build_quotes_page as quotes
    with patch.object(quotes, "OUTPUT_PATH", directory / "quotes.html"):
        quotes.main()

    # Аддитивные страницы строятся готовыми генераторами из того же fixture.
    from build_player_pages import build_pages
    from build_search_page import build_page as build_search
    from build_timeline_page import build_page as build_timeline

    with close_connections():
        players = build_pages(db_path, output_dir=directory / "player")
        search = build_search(directory, db_path=db_path)
        timeline = build_timeline(db_path, directory / "timeline.html")
    import build_players_page as catalog

    with patch.object(catalog, "OUTPUT_PATH", directory / "players.html"), close_connections():
        catalog.main(db_path)
    # Очередь строится из того же изолированного carrier-снимка, без настоящего API.
    import build_queue_page as queue
    with patch.object(queue, "OUTPUT_PATH", directory / "queue.html"), close_connections():
        queue.main(db_path)
    (directory / "browser-fixture.json").write_text(json.dumps({
        "player_pages": players["page_urls"], "search_counts": search["counts"],
        "timeline_stats": timeline["stats"], "profile_score_cases": profile_score_cases(payload, summary),
    }, ensure_ascii=False), encoding="utf-8")
    print(f"Стенд: страниц игроков {players['pages']}; поиск {search['counts']}; "
          f"событий {timeline['stats']['events']}", flush=True)

    for pattern in ("*.css", "*.js", "favicon.svg"):
        for source in ROOT.glob(pattern):
            shutil.copy2(source, directory / source.name)
    for name in ("avatars", "images"):
        if (ROOT / name).is_dir():
            shutil.copytree(ROOT / name, directory / name)
    audio = directory / "audio"
    audio.mkdir()
    for name in ("playlist-manifest.js", "playlist.json"):
        if (ROOT / "audio" / name).is_file():
            shutil.copy2(ROOT / "audio" / name, audio / name)
    return directory

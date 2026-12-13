"""Явные входы release-тестов: код и носители без локальных дампов и бэкапов."""

import hashlib
from pathlib import Path

# Перечень выбран по git ls-files --cached --others --exclude-standard.
# Не зависит от обхода data/ в проверяемом release и работает также без .git.
BUILD_INPUTS = tuple("""
acme-basketball.css acme-basketball.js acme-compact.js acme-compact.css templates/acme_compact.html
templates/acme_editor.html acme-editor.css acme-editor.js archive-shell.css tournament-views.js tournament-views.css
db/acme_editor.py db/acme_events.py data/acme_basketball_snapshot_aliases.json data/acme_tournament_research.json all_group_topics.json all_vk_seasons_matches.json
portal-nav.css audio-player.css audio-player.js audit_elo.py avatars.js
build_acme_basketball_page.py build_all.py build_archive_pages.py build_final_analytics.py
build_landing_page.py build_master_table.py build_nekketsu_portal_v2.py build_player_pages.py
build_players_page.py build_queue_page.py build_quotes_page.py build_search_page.py
build_timeline_page.py build_wiki.py
data/acme_basketball.json data/acme_basketball_report.json data/analytics_master_table.json
data/challonge_penalty4.json data/club_goal4_report.json
data/early_team_sources/forum-27.json data/early_team_sources/forum-85.json
data/gsheet_club_goal4/1489881286.csv data/gsheet_club_goal4/1594898980.csv
data/gsheet_club_goal4/1766610579.csv data/gsheet_club_goal4/414538934.csv
data/gsheet_season1/1579784569.csv data/gsheet_season1/31265171.csv data/gsheet_season1/573947369.csv
data/gsheet_season6/1344056972.csv data/gsheet_team5/0.csv data/gsheet_team5/1220911366.csv
data/gsheet_youth/102454828.csv data/gsheet_youth/1526661752.csv data/gsheet_youth/92507861.csv
data/penalty_report.json data/season1_topic_notes.json data/sportcup_decisions.json
data/sportcup_games.json data/team_recovered_matches.json data/team_recovery_report.json
data/team_recovery_review.json data/vk_live_matches.json data/vk_live_topics.json
data/vk_recheck_2026-11-03.json data/youth2_group_report.json
db/acme.py db/api.py db/build_db.py db/catalog.py db/close_cup_pairs.py db/close_early_mirrors.py
db/close_shootout_wiki_dups.py db/close_sportcup_pairs.py db/content_fingerprint.py
db/demo_disciplines.py db/docs.py db/edit.py db/elo_review_queue.py db/fields.py
db/flag_twins_for_review.py db/import_acme_basketball.py db/import_live.py db/import_stores.py
db/lore_review_queue.py db/pg.py db/pool.py db/publish.py db/rating_history.py db/review.py
db/review_queue.py db/review_state.py db/schema.sql db/serve.py db/store.py db/sync.py
db/transactions.py db/validate.py db/verify_db.py db/wiki.py db/wiki_import.py db/wiki_render.py
early_seasons_matches.json editor.css editor.js favicon.svg nst_quotes.json
package-lock.json package.json player-pages.css player_avatars.json players.css players.js
portal/__init__.py portal/acme_archive.py portal/acme_chunks.py portal/acme_stats.py
portal/avatars.py portal/build_guard.py portal/build_soccer.py portal/club_sources.py
portal/comment_origin.py portal/cup_tables.py portal/dataset.py portal/elo.py portal/env_file.py
portal/file_publish.py portal/lazy_data.py portal/league_analytics.py portal/live_sources.py
portal/master_table.py portal/master_tables.py portal/match_catalog.py portal/name_tables.py
portal/names.py portal/penalty_sources.py portal/player_pages.py portal/player_profiles.py
portal/player_records.py portal/players_dataset.py portal/quote_tables.py portal/quotes.py
portal/release.py portal/roster_tables.py portal/season_links.py portal/season_pages.py portal/site_payload.py
portal/site_search.py portal/statistics_rules.py portal/templates.py portal/timeline.py
portal/ux_data.py portal/vk_sources.py portal/youth_sources.py
prepare_site_data.py queue.css queue.js report-helper.js scan_audio.py search.css search.js
site-data.js soccer-router.js soccer.css soccer.js
special_tournaments/blitz10.csv special_tournaments/blitz9.csv special_tournaments/club_matches.csv
special_tournaments/club_premier.csv special_tournaments/club_youth.csv
special_tournaments/goal4_solo_rating.csv special_tournaments/penalty2_results.jpg
special_tournaments/penalty3.csv special_tournaments/solo_2021.csv
special_tournaments/youth2_playoff.csv special_tournaments/youth2_table.csv
special_tournaments_data.json team_tournaments_data.json
templates/acme_basketball_page.html templates/landing_page.html templates/player_page.html
templates/players_page.html templates/queue_page.html templates/quotes_page.html
templates/search_page.html templates/soccer_page.html templates/timeline_page.html
templates/reader_nav.html templates/wiki_article.html templates/wiki_index.html timeline.css tournament_chronicles_data.py
vercel.json vk_match_sources_lookup.json vk_soccer_comments_cache.json wall_tournaments_posts.json
wiki/admin/assets/index-CXZali32.js wiki/admin/assets/index-CwkmmwmB.css wiki/admin/index.html
wiki/assets/wiki.css wiki/assets/wiki.js wiki_inspected.json wiki_pages_meta.json
wiki_seasons_matches.json
""".split())  # noqa: SIM905 — группы входов читаются как перечень путей.


def input_inventory(root):
    """Проверить весь перечень до чтения; опись содержит только выбранные входы."""
    root = Path(root).absolute()
    assert len(BUILD_INPUTS) == len(set(BUILD_INPUTS))
    for name in BUILD_INPUTS:
        path = root / name
        for current in (root, *reversed(path.relative_to(root).parents), path):
            current = current if current.is_absolute() else root / current
            if current.is_symlink() or current.is_junction():
                raise ValueError(f"вход release-теста является ссылкой: {name}")
        if not path.is_file():
            raise ValueError(f"нет обязательного входа release-теста: {name}")
    return {name: {"size": (root / name).stat().st_size,
                   "sha256": hashlib.sha256((root / name).read_bytes()).hexdigest()}
            for name in sorted(BUILD_INPUTS)}


def materialize_source(root, target):
    """Создать самодостаточную копию; база добавляется отдельно из source_db fixture."""
    root, target = Path(root), Path(target)
    manifest = input_inventory(root)
    target.mkdir(parents=True, exist_ok=False)
    for name, expected in manifest.items():
        data = (root / name).read_bytes()
        if len(data) != expected["size"] or hashlib.sha256(data).hexdigest() != expected["sha256"]:
            raise ValueError(f"вход изменился во время копирования: {name}")
        destination = target / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(data)
    return manifest

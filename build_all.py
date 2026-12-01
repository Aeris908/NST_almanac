"""Build every page of the NST Almanac and assemble the deployable bundle in deploy/.

Run with ``python build_all.py`` (or double-click build.bat on Windows).
Add ``--from-store`` to publish the store as it stands: the three steps that regenerate
``data/nst.db`` are skipped, so manual edits survive the build.
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from db import store
from portal.env_file import secret
from portal.file_publish import replace_files, stage_sources

ROOT = Path(__file__).resolve().parent
DEPLOY_DIR = ROOT / "deploy"

BUILDERS = (
    ("Scanning audio library and refreshing manifests", "scan_audio.py"),
    ("Syncing the rating pool into the match database", "db/build_db.py"),
    ("Importing season, special and team matches into the database", "db/import_stores.py"),
    ("Loading live VK results (data/vk_live_matches.json) into the database", "db/import_live.py"),
    ("Importing ACME basketball matches and standings", "db/import_acme_basketball.py"),
    ("Refreshing lore review of rating dates", "db/elo_review_queue.py"),
    ("Validating the match database", "db/validate.py"),
    ("Rebuilding the master table (nekketsu_master_table.json)", "build_master_table.py"),
    ("Building soccer portal (soccer.html)", "build_nekketsu_portal_v2.py"),
    ("Building quotes almanac (quotes.html)", "build_quotes_page.py"),
    ("Building landing hub (index.html)", "build_landing_page.py"),
    ("Building player catalog (players.html)", "build_players_page.py"),
    ("Building ACME basketball archive (acme-basketball.html)", "build_acme_basketball_page.py"),
    ("Building lore review queue (queue.html)", "build_queue_page.py"),
    ("Building public wiki (wiki/index.html)", "build_wiki.py"),
)
# Шаги, которые пересоздают срез. Их немного, и они всегда идут первыми: пропуск означает
# «читать базу такой, какая она есть», а не «собрать её заново из носителей».
STORE_STEPS = ("db/build_db.py", "db/import_stores.py", "db/import_live.py", "db/import_acme_basketball.py")

PAGES = ("index.html", "soccer.html", "quotes.html", "players.html", "acme-basketball.html", "acme-editor.html", "queue.html")
ASSETS = ("favicon.svg", "audio-player.js", "audio-player.css", "archive-shell.css", "soccer.css", "soccer.js", "editor.js", "editor.css",
          "players.js", "players.css", "acme-basketball.js", "acme-basketball.css", "tournament-views.js", "tournament-views.css",
          "queue.js", "queue.css", "acme-editor.js", "acme-editor.css", "site-data.js", "report-helper.js")
WIKI_MANIFEST = ".nst-wiki-manifest.json"
ADMIN_MANIFEST = ".nst-wiki-admin-manifest.json"
WIKI_ASSETS = ("assets/wiki.js", "assets/wiki.css")
WIKI_FILE = re.compile(
    r"(?:index|[a-z0-9]+(?:-[a-z0-9]+)*)\.html|search-index\.json|sitemap\.xml|assets/[A-Za-z0-9._-]+")
ADMIN_FILE = re.compile(r"index\.html|assets/[A-Za-z0-9._-]+")


def _manifest(directory, name, pattern):
    path = directory / name
    if not path.exists():
        return set()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ValueError(f"не читается манифест {path}: {error}") from None
    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("files"), list):
        raise ValueError(f"некорректный манифест {path}")
    files = data["files"]
    if any(not isinstance(item, str) or not pattern.fullmatch(item) for item in files):
        raise ValueError(f"манифест {path} содержит небезопасные имена файлов")
    return set(files)


def _check_public_owned(directory, owned):
    foreign = {path.name for path in directory.iterdir()
               if path.is_file() and path.name != WIKI_MANIFEST
               and path.name not in owned and WIKI_FILE.fullmatch(path.name)}
    assets = directory / "assets"
    if assets.exists() or assets.is_symlink():
        if not assets.is_dir() or assets.is_symlink():
            raise ValueError(f"каталог {assets}: assets не является папкой")
        for path in assets.iterdir():
            name = path.relative_to(directory).as_posix()
            if name not in owned:
                foreign.add(name)
    if foreign:
        raise ValueError(f"каталог {directory}: файлы не принадлежат генератору: "
                         + ", ".join(sorted(foreign)))


def _copy_public_wiki(public, target):
    manifest_files = _manifest(public, WIKI_MANIFEST, WIKI_FILE)
    if not manifest_files:
        raise ValueError(f"нет манифеста публичной вики {public / WIKI_MANIFEST}")
    assets = public / "assets"
    if not assets.is_dir() or assets.is_symlink():
        raise ValueError(f"публичная вики: нет каталога assets {assets}")
    available_assets = {path.relative_to(public).as_posix() for path in assets.iterdir()}
    extra_assets = available_assets - set(WIKI_ASSETS)
    if extra_assets:
        raise ValueError("публичная вики: лишние файлы assets: " + ", ".join(sorted(extra_assets)))
    source_files = manifest_files | set(WIKI_ASSETS)
    missing = [name for name in source_files if not (public / name).is_file()]
    if missing:
        raise ValueError("публичная вики: в манифесте есть отсутствующие файлы: " + ", ".join(sorted(missing)))
    unowned = {path.name for path in public.iterdir()
               if path.is_file() and path.name != WIKI_MANIFEST
               and path.name not in manifest_files and WIKI_FILE.fullmatch(path.name)}
    if unowned:
        raise ValueError(f"каталог {public}: файлы не принадлежат генератору: "
                         + ", ".join(sorted(unowned)))
    if target.exists():
        if not target.is_dir():
            raise ValueError(f"каталог вики не является папкой: {target}")
        owned = _manifest(target, WIKI_MANIFEST, WIKI_FILE)
        _check_public_owned(target, owned)
    else:
        owned = set()
    sources = {name: public / name for name in source_files}
    with stage_sources(target, sources, public) as staged:
        replace_files(staged, target, source_files, owned, WIKI_MANIFEST)


def _copy_admin(admin, target):
    sources = {}
    if (admin / "index.html").is_file():
        sources["index.html"] = admin / "index.html"
    if (admin / "assets").is_dir():
        sources.update({f"assets/{path.name}": path for path in (admin / "assets").iterdir() if path.is_file()})
    if target.exists():
        if not target.is_dir():
            raise ValueError(f"каталог admin не является папкой: {target}")
        owned = _manifest(target, ADMIN_MANIFEST, ADMIN_FILE)
        foreign = {path.relative_to(target).as_posix() for path in target.rglob("*")
                   if path.is_file() and path.name != ADMIN_MANIFEST
                   and path.relative_to(target).as_posix() not in owned}
        if foreign:
            raise ValueError(f"каталог {target}: файлы не принадлежат генератору: "
                             + ", ".join(sorted(foreign)))
    else:
        owned = set()
    with stage_sources(target, sources, admin.parent) as staged:
        replace_files(staged, target, set(sources), owned, ADMIN_MANIFEST)


def build_pages(from_store=False, with_acme_edits=False):
    for title, script in BUILDERS:
        if from_store and script in STORE_STEPS:
            continue
        if script == 'db/elo_review_queue.py' and not from_store and os.environ.get('VERCEL') == '1' and (secret('NST_POSTGRES_URL') or secret('DATABASE_URL')):
            print("\n--> Reading the current editor database from Postgres")
            # Схема подготовлена импортом; pull читает сервер одним согласованным срезом.
            # Ошибка чтения останавливает публикацию, чтобы не выкатить устаревший архив.
            subprocess.run([sys.executable, str(ROOT / 'db/sync.py'), 'pull'], cwd=ROOT, check=True)
        print(f"\n--> {title} ({script})")
        args = ["--with-acme-edits"] if with_acme_edits and script == "build_acme_basketball_page.py" else []
        subprocess.run([sys.executable, str(ROOT / script), *args], cwd=ROOT, check=True)


def copy_to_deploy():
    DEPLOY_DIR.mkdir(exist_ok=True)
    for name in (*PAGES, *ASSETS):
        source = ROOT / name
        if source.exists():
            target = DEPLOY_DIR / name
            for attempt in range(5):
                try:
                    shutil.copy2(source, target)
                    break
                except OSError:
                    if attempt == 4:
                        raise
                    import time
                    time.sleep(0.4)
    if (ROOT / "audio").exists():
        shutil.copytree(ROOT / "audio", DEPLOY_DIR / "audio", dirs_exist_ok=True)
    if (ROOT / 'site-data').exists():
        shutil.copytree(ROOT / 'site-data', DEPLOY_DIR / 'site-data', dirs_exist_ok=True)
    public = ROOT / 'wiki'
    if public.exists():
        target = DEPLOY_DIR / 'wiki'
        _copy_public_wiki(public, target)
        admin = public / 'admin'
        if admin.exists():
            _copy_admin(admin, target / 'admin')


def main():
    parser = argparse.ArgumentParser(
        description="Собрать страницы альманаха и уложить готовый бандл в deploy/.")
    parser.add_argument("--from-store", action="store_true",
                        help="не перегенерировать data/nst.db: собрать сайт из того среза, "
                             "который уже лежит в базе")
    parser.add_argument('--with-acme-edits', action='store_true', help='Publish audited ACME edits from the configured editor database')
    args = parser.parse_args()
    if args.with_acme_edits and not args.from_store:
        parser.error('--with-acme-edits requires --from-store')
    if args.from_store and not store.DB_PATH.exists():
        sys.exit("базы data/nst.db нет: --from-store читает готовый срез, а не создаёт его — "
                 "сначала обычный прогон python build_all.py")
    sys.stdout.reconfigure(encoding="utf-8")
    print("=== BUILDING FULL NEKKETSU ALMANAC SUITE ==="
          + (" (from the existing store)" if args.from_store else ""))
    build_pages(from_store=args.from_store, with_acme_edits=args.with_acme_edits)
    print("\n--> Copying the finished bundle to deploy/")
    copy_to_deploy()
    print(f"\n=== deploy/ is ready for hosting: {DEPLOY_DIR}")
    for name in (*PAGES, *ASSETS):
        print(f"  - deploy/{name}")
    print("  - deploy/audio/playlist.json + playlist-manifest.js (auto-generated)")
    print("  - deploy/audio/<discipline>/ (drop your own .mp3 files here)")
    print("  - deploy/wiki/index.html + articles, search index and sitemap")
    print("  - deploy/wiki/admin/index.html + compiled assets")


if __name__ == "__main__":
    main()

"""Подготовить цельный релиз на копии входов и SQLite, затем переключить deploy/.

``--from-store --offline --prepare-only`` оставляет проверенный кандидат, не меняя
исходную базу, сгенерированные файлы в корне и текущий deploy/.
"""

import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from db import store
from portal import release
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
    ("Сборка поиска, страниц игроков и хронологии", "build_archive_pages.py"),
)
# Шаги, которые пересоздают срез. Их немного, и они всегда идут первыми: пропуск означает
# «читать базу такой, какая она есть», а не «собрать её заново из носителей».
STORE_STEPS = ("db/build_db.py", "db/import_stores.py", "db/import_live.py", "db/import_acme_basketball.py")

PAGES = ("index.html", "acme-full.html", "acme-editor.html", "soccer.html", "quotes.html", "players.html", "acme-basketball.html", "queue.html",
         "search.html", "timeline.html")
ASSETS = ("acme-compact.css", "acme-compact.js", "acme-editor.js", "acme-editor.css",
          "portal-nav.css", "archive-shell.css", "tournament-views.js", "tournament-views.css", "favicon.svg", "avatars.js", "audio-player.js", "audio-player.css", "soccer.css", "soccer-router.js", "soccer.js", "editor.js", "editor.css",
          "players.js", "players.css", "acme-basketball.js", "acme-basketball.css", "queue.js", "queue.css", "site-data.js", "report-helper.js",
          "search.js", "search.css", "player-pages.css", "timeline.css")
BUNDLE_DIRECTORIES = ("audio", "site-data", "player")
# Дополнительные generated JSON здесь (или в PAGES), чтобы не взять stale-файл из ROOT.
# Поиск теперь пишет site-data/search-<sha256>.json; прежний корневой индекс не вход.
GENERATED_FILES = ("nekketsu_master_table.json", "search-index.json", ".nst-search-manifest.json")
WIKI_MANIFEST = ".nst-wiki-manifest.json"
ADMIN_MANIFEST = ".nst-wiki-admin-manifest.json"
WIKI_ASSETS = ("assets/wiki.js", "assets/wiki.css")
WIKI_FILE = re.compile(
    r"(?:index|[a-z0-9]+(?:-[a-z0-9]+)*)\.html|(?:catalog|search)-index\.json|sitemap\.xml|assets/[A-Za-z0-9._-]+")
ADMIN_FILE = re.compile(r"index\.html|assets/[A-Za-z0-9._-]+")


def _manifest(directory, name, pattern):
    path = release.checked_path(directory / name)
    if not path.exists():
        return set()
    try:
        data = release.load_manifest_json(path)
    except (OSError, ValueError) as error:
        raise ValueError(f"не читается манифест {path}: {error}") from None
    if (not isinstance(data, dict) or type(data.get("version")) is not int
            or data['version'] != 1 or not isinstance(data.get("files"), list)):
        raise ValueError(f"некорректный манифест {path}")
    files = data["files"]
    if any(not isinstance(item, str) or not pattern.fullmatch(item) for item in files):
        raise ValueError(f"манифест {path} содержит небезопасные имена файлов")
    for item in files:
        release.safe_name(item)
    if len({item.casefold() for item in files}) != len(files):
        raise ValueError(f"манифест {path} содержит повторяющиеся имена файлов")
    return set(files)


def _check_public_owned(directory, owned):
    release.files_in(directory)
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
    public, target = release.checked_path(public), release.checked_path(target)
    manifest_files = _manifest(public, WIKI_MANIFEST, WIKI_FILE)
    if not manifest_files:
        raise ValueError(f"нет манифеста публичной вики {public / WIKI_MANIFEST}")
    assets = release.checked_path(public / "assets")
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
    admin, target = release.checked_path(admin), release.checked_path(target)
    sources = {}
    if (admin / "index.html").is_file():
        sources["index.html"] = admin / "index.html"
    assets = release.checked_path(admin / 'assets')
    if assets.is_dir():
        sources.update({f"assets/{path.name}": path for path in (admin / "assets").iterdir() if path.is_file()})
    if target.exists():
        if not target.is_dir():
            raise ValueError(f"каталог admin не является папкой: {target}")
        release.files_in(target)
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


def build_pages(from_store=False, *, root=None, environment=None, offline=False, postgres_url=None):
    """Запустить шаги в выбранном workspace; обычный вызов сохранён для тестов порядка."""
    root = Path(root) if root is not None else ROOT
    environment_values = os.environ if environment is None else environment
    for title, script in BUILDERS:
        if from_store and script in STORE_STEPS:
            continue
        hosted_pull = (script == 'db/elo_review_queue.py' and not from_store and not offline
                       and environment_values.get('VERCEL') == '1')
        if hosted_pull:
            url = postgres_url if postgres_url is not None else (secret('NST_POSTGRES_URL') or secret('DATABASE_URL'))
        else:
            url = None
        if url:
            print("\n--> Чтение согласованного среза редактора из Postgres в workspace")
            # Схема подготовлена импортом; pull читает сервер одним согласованным срезом.
            # Ошибка чтения останавливает публикацию, чтобы не выкатить устаревший архив.
            options = {} if environment is None else {"env": {**environment, "NST_POSTGRES_URL": url}}
            subprocess.run([sys.executable, str(root / 'db/sync.py'), 'pull'], cwd=root, check=True, **options)
        print(f"\n--> {title} ({script})")
        options = {} if environment is None else {"env": environment}
        subprocess.run([sys.executable, str(root / script)], cwd=root, check=True, **options)


def _check_previous_wiki(public, target):
    """Сохранять прежний контракт отказа при чужих файлах в managed-каталогах."""
    if not public.exists() or not target.exists():
        return
    release.checked_path(target)
    _check_public_owned(target, _manifest(target, WIKI_MANIFEST, WIKI_FILE))
    admin = target / 'admin'
    if (public / 'admin').exists() and admin.exists():
        release.checked_path(admin)
        owned = _manifest(admin, ADMIN_MANIFEST, ADMIN_FILE)
        foreign = {path.relative_to(admin).as_posix() for path in admin.rglob('*')
                   if path.is_file() and path.name != ADMIN_MANIFEST
                   and path.relative_to(admin).as_posix() not in owned}
        if foreign:
            raise ValueError(f"каталог {admin}: файлы не принадлежат генератору: "
                             + ", ".join(sorted(foreign)))


def _assemble_bundle(root, directory, *, strict=False):
    """Копировать только публичные результаты, всегда в новый пустой каталог."""
    for name in (*PAGES, *ASSETS):
        release.safe_name(name)
        source = release.checked_path(root / name)
        if not source.is_file():
            if strict:
                raise ValueError(f"не подготовлен обязательный файл релиза: {name}")
            continue
        target = directory / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
    for name in BUNDLE_DIRECTORIES:
        release.safe_name(name)
        source = release.checked_path(root / name)
        if source.exists():
            # Предварительная проверка предотвращает copytree-follow по ссылкам.
            release.files_in(source)
            shutil.copytree(source, directory / name, copy_function=shutil.copy2)
        elif strict:
            raise ValueError(f"не подготовлен обязательный каталог релиза: {name}")
    public = root / 'wiki'
    if public.exists():
        target = directory / 'wiki'
        _copy_public_wiki(public, target)
        admin = public / 'admin'
        if admin.exists():
            _copy_admin(admin, target / 'admin')
    if strict:
        for name in ('audio/playlist.json', 'audio/playlist-manifest.js', 'wiki/index.html',
                     'wiki/admin/index.html'):
            if not (directory / name).is_file():
                raise ValueError(f"не подготовлен обязательный файл релиза: {name}")
        release.check_chunk_references(directory)


def copy_to_deploy(*, root=None, target=None, metadata=None, publish=True, strict=False, allow_legacy=True):
    """Полный staging + SHA-256, затем замена каталога; прежний релиз не удаляется."""
    root = release.checked_path(ROOT if root is None else root)
    target = release.checked_path(DEPLOY_DIR if target is None else target)
    _check_release_target(root, target)
    _check_previous_wiki(root / 'wiki', target / 'wiki')
    with release.stage_directory(target) as staged:
        _assemble_bundle(root, staged, strict=strict)
        release.write_manifest(staged, metadata or {"code": None, "data": None})
        if publish:
            return release.publish_bundle(staged, target, allow_legacy=allow_legacy)
        return release.keep_prepared(staged, target)


def _check_release_target(root, target):
    """Нельзя заменить каталог исходников, даже при ошибке в --output."""
    root, target = release.checked_path(root), release.checked_path(target)
    if target == root or target in root.parents:
        raise ValueError("каталог релиза не может заменять корень проекта или его родителя")
    try:
        relative = target.relative_to(root)
    except ValueError:
        return
    protected = {*release.SOURCE_DIRECTORIES, *BUNDLE_DIRECTORIES,
                 'wiki', 'api', 'tests', 'docs', 'archive', '.git'}
    if relative.parts[0].casefold() in {name.casefold() for name in protected} or relative.as_posix().casefold() == 'scratch':
        raise ValueError("каталог релиза не может заменять входы сборки или scratch/")


def build_release(*, from_store=False, offline=False, prepare_only=False, database=None, target=None,
                  allow_legacy=False):
    """Единственная верхнеуровневая сборка: генераторы никогда не получают исходный ROOT."""
    database = release.checked_path(store.DB_PATH if database is None else database)
    target = Path(DEPLOY_DIR if target is None else target)
    _check_release_target(ROOT, target)
    if release.checked_path(target) in release.checked_path(database).parents:
        raise ValueError("каталог релиза не может содержать исходную базу")
    if from_store and not database.is_file():
        raise ValueError("--from-store читает готовую базу SQLite; исходная база не найдена")
    # Секрет читается лишь для явно включённого hosted pull, не попадает в workspace/manifest.
    postgres_url = ""
    if not from_store and not offline and os.environ.get('VERCEL') == '1':
        postgres_url = secret('NST_POSTGRES_URL') or secret('DATABASE_URL')
    generated = {*PAGES, *GENERATED_FILES}
    with release.build_workspace(ROOT, database, generated=generated, assets=ASSETS,
                                 from_store=from_store) as workspace:
        code = release.code_identity(ROOT, workspace)
        snapshot = workspace / 'data/nst.db'
        source_data = release.database_fingerprint(snapshot) if snapshot.exists() else None
        environment = release.build_environment(workspace, offline=offline, source_database=database)
        build_pages(from_store=from_store, root=workspace, environment=environment,
                    offline=offline, postgres_url=postgres_url)
        metadata = {"code": code, "data": release.database_fingerprint(snapshot),
                    "source_data": source_data, "from_store": from_store}
        return copy_to_deploy(root=workspace, target=target, metadata=metadata,
                              publish=not prepare_only, strict=True, allow_legacy=allow_legacy)


def main():
    parser = argparse.ArgumentParser(
        description="Собрать страницы альманаха и уложить готовый бандл в deploy/.")
    parser.add_argument("--from-store", action="store_true",
                        help="собрать сайт на защищённом snapshot готовой базы, без импорта носителей")
    parser.add_argument("--offline", action="store_true", help="запретить сеть и чтение секретов генераторами")
    parser.add_argument("--prepare-only", action="store_true", help="оставить готовый кандидат без переключения deploy/")
    parser.add_argument("--db", type=Path, default=store.DB_PATH, help="исходный SQLite-срез для snapshot")
    parser.add_argument("--output", type=Path, default=DEPLOY_DIR, help="активный каталог релиза (по умолчанию deploy/)")
    parser.add_argument("--allow-legacy-deploy", action="store_true",
                        help="явный первый переход со старого deploy без манифеста, с полной копией для отката")
    switching = parser.add_mutually_exclusive_group()
    switching.add_argument("--rollback", type=Path, help="вернуть сохранённый .deploy-previous-* целиком")
    switching.add_argument("--promote", type=Path, help="переключить подготовленный .deploy-ready-* без сборки")
    args = parser.parse_args()
    if args.from_store and not args.db.is_file():
        sys.exit("базы data/nst.db нет: --from-store читает готовый срез, а не создаёт его — "
                 "сначала обычный прогон python build_all.py")
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding="utf-8")
    if args.rollback or args.promote:
        if args.from_store or args.prepare_only or args.offline:
            parser.error("--rollback/--promote не совмещаются с режимами сборки")
        _check_release_target(ROOT, args.output)
        if args.rollback:
            result = release.rollback_release(args.rollback, args.output)
        else:
            result = release.promote_release(args.promote, args.output, allow_legacy=args.allow_legacy_deploy)
    else:
        print("=== Подготовка цельного релиза NST Almanac на защищённой копии ===")
        result = build_release(from_store=args.from_store, offline=args.offline,
                               prepare_only=args.prepare_only, database=args.db, target=args.output,
                               allow_legacy=args.allow_legacy_deploy)
    print(f"\n=== {'Кандидат подготовлен' if args.prepare_only else 'Релиз переключён'}: {result.directory}")
    if (result.directory / release.MANIFEST_NAME).exists():
        print(f"Манифест: {result.directory / release.MANIFEST_NAME}")
    elif args.rollback:
        print(f"Восстановлен legacy-релиз; контрольная опись: {args.rollback}.receipt.json")
    if result.previous:
        print(f"Прежний релиз сохранён: {result.previous}")
        print(f'Откат: python build_all.py --output "{args.output}" --rollback "{result.previous}"')
    for warning in result.warnings:
        print(f"Предупреждение: {warning}")


if __name__ == "__main__":
    main()

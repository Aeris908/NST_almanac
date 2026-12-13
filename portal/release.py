"""Изолированная подготовка релиза и переключение целых каталогов с откатом."""

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath, PureWindowsPath

from db import store

MANIFEST_NAME = ".nst-release-manifest.json"
SOURCE_DIRECTORIES = ("db", "portal", "templates", "data", "special_tournaments", "audio")
SOURCE_EXTENSIONS = {".py", ".json", ".csv", ".js", ".css", ".svg"}
IGNORED_DIRECTORIES = {"__pycache__", "node_modules", ".git", ".pytest_cache"}
PRIVATE_ENV = {"VK_API_TOKEN", "NST_POSTGRES_URL", "DATABASE_URL", "NST_DB_PATH",
               "NST_EDITOR_TOKEN", "NST_PG_TEST_URL", "NST_RUN_LIVE_TESTS", "PYTHONPATH",
               "PGPASSWORD", "PGPASSFILE", "PGSERVICEFILE", "NST_TEST_DB", "NST_TEST_BOOTSTRAP"}


@dataclass(frozen=True)
class ReleaseResult:
    """Готовый каталог и сохранённый предыдущий релиз, если он существовал."""

    directory: Path
    previous: Path | None = None
    warnings: tuple[str, ...] = ()


def _is_link(path):
    junction = getattr(path, "is_junction", None)
    if path.is_symlink() or (junction is not None and junction()):
        return True
    try:
        attributes = path.lstat().st_file_attributes
    except (AttributeError, FileNotFoundError, NotADirectoryError):
        return False
    # Fallback для Python без is_junction; запрещены все Windows reparse points.
    return bool(attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def safe_name(name):
    """Однозначный переносимый относительный путь, включая ограничения NTFS/ADS."""
    if (not isinstance(name, str) or not name or '\\' in name or ':' in name
            or PureWindowsPath(name).drive or PurePosixPath(name).is_absolute()
            or PurePosixPath(name).as_posix() != name):
        raise ValueError(f"небезопасное имя файла релиза: {name!r}")
    for part in name.split('/'):
        base = part.split('.')[0].casefold()
        reserved = {'con', 'prn', 'aux', 'nul', *(f'com{i}' for i in range(1, 10)),
                    *(f'lpt{i}' for i in range(1, 10))}
        if (part in {'', '.', '..'} or part.endswith(('.', ' ')) or base in reserved
                or any(ord(char) < 32 or char in '<>"|?*' for char in part)):
            raise ValueError(f"небезопасное имя файла релиза: {name!r}")
    return name


def checked_path(path):
    """Не разрешать symlink/junction ни в самом пути, ни в его родителях."""
    # Win32 abspath может убрать конечные точку/пробел ещё до проверки имени.
    path = Path(path)
    for part in path.parts:
        if part not in {path.anchor, ".", ".."}:
            safe_name(part)
    path = Path(os.path.abspath(path))
    for current in (*reversed(path.parents), path):
        if _is_link(current):
            raise ValueError(f"путь релиза является ссылкой: {current}")
        if current.name not in {'', current.anchor}:
            safe_name(current.name)
    return path


def files_in(directory):
    """Обойти только обычные файлы, не следуя ссылкам и junction."""
    directory = checked_path(directory)
    if not directory.is_dir():
        raise ValueError(f"нет каталога релиза: {directory}")
    result = {}
    names = set()

    def visit(current):
        for path in sorted(current.iterdir()):
            name = safe_name(path.relative_to(directory).as_posix())
            if name.casefold() in names:
                raise ValueError(f"регистр имён файлов релиза неоднозначен: {name}")
            names.add(name.casefold())
            if _is_link(path):
                raise ValueError(f"файл релиза является ссылкой: {path}")
            if path.is_dir():
                visit(path)
            elif path.is_file():
                result[path.relative_to(directory).as_posix()] = path
            else:
                raise ValueError(f"необычный файл релиза: {path}")

    visit(directory)
    return result


def sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _json_digest(value):
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def file_inventory(directory, *, include_manifest=False):
    return {name: {"sha256": sha256_file(path), "size": path.stat().st_size}
            for name, path in files_in(directory).items() if include_manifest or name != MANIFEST_NAME}


def snapshot_database(source, target):
    """SQLite backup API сохраняет согласованный срез, включая committed WAL."""
    source = checked_path(source)
    target = checked_path(target)
    if source == target or source in target.parents:
        raise ValueError("snapshot должен находиться отдельно от исходной базы")
    if not source.is_file():
        raise ValueError(f"нет базы для snapshot: {source}")
    if target.exists():
        raise ValueError(f"snapshot уже существует: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    reader = store.connect_sqlite_readonly(source)
    try:
        writer = store.connect(target)
        try:
            reader.backup(writer)
            if writer.execute("pragma integrity_check").fetchone()[0] != "ok":
                raise ValueError("повреждён snapshot SQLite")
        finally:
            writer.close()
    finally:
        reader.close()


def database_fingerprint(path):
    """Читать канонический смысловой отпечаток без возможности записи в SQLite."""
    path = checked_path(path)
    connection = store.connect_sqlite_readonly(path)
    try:
        connection.execute("pragma query_only=on")
        connection.execute("begin")
        try:
            from db.content_fingerprint import database_fingerprint as fingerprint
        except ModuleNotFoundError as error:
            if error.name != "db.content_fingerprint":
                raise
            # Совместимость с релизами до общего SQLite/Postgres fingerprint.
            tables = {}
            for (table,) in connection.execute(
                "select name from sqlite_master where type='table' and name not like 'sqlite_%' order by name"
            ):
                quoted = '"' + table.replace('"', '""') + '"'
                cursor = connection.execute(f"select * from {quoted}")
                rows = sorted(json.dumps(list(row), ensure_ascii=False, default=lambda value: {
                    "bytes": value.hex()}) for row in cursor)
                tables[table] = {"rows": len(rows), "sha256": _json_digest({
                    "columns": [column[0] for column in cursor.description], "rows": rows})}
            return {"algorithm": "sqlite-logical-v1", "sha256": _json_digest(tables), "tables": tables}
        return fingerprint(connection)
    finally:
        connection.close()


def _copy_tree(source, target, *, ignored_files=()):
    """Копия входов без ссылок, секретов, баз и кэшей; никаких hardlink."""
    source = checked_path(source)
    if not source.is_dir():
        raise ValueError(f"нет каталога входов сборки: {source}")
    target.mkdir(parents=True, exist_ok=True)
    for path in sorted(source.iterdir()):
        if (path.name in IGNORED_DIRECTORIES or path.name in ignored_files or path.name.startswith(".env")
                or ".db" in path.suffixes or path.name.endswith(("-wal", "-shm", "-journal"))):
            continue
        safe_name(path.name)
        if _is_link(path):
            raise ValueError(f"вход сборки является ссылкой: {path}")
        if path.is_dir():
            _copy_tree(path, target / path.name, ignored_files=ignored_files)
        elif path.is_file():
            shutil.copy2(path, target / path.name)
        else:
            raise ValueError(f"необычный вход сборки: {path}")


@contextmanager
def build_workspace(root, database, *, generated=(), assets=(), from_store=False):
    """Все пути __file__/cwd генераторов указывают в частную копию внутри scratch/."""
    root = checked_path(root)
    scratch = checked_path(root / "scratch")
    scratch.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="nst-release-", dir=scratch) as temporary:
        workspace = Path(temporary)
        for source in sorted(root.iterdir()):
            if (source.name in generated or source.name.startswith(".env")
                    or source.suffix not in SOURCE_EXTENSIONS):
                continue
            if _is_link(source):
                raise ValueError(f"вход сборки является ссылкой: {source}")
            if source.is_file():
                safe_name(source.name)
                shutil.copy2(source, workspace / source.name)
        for name in assets:
            safe_name(name)
            source = checked_path(root / name)
            if source.is_file() and not (workspace / name).exists():
                (workspace / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, workspace / name)
        for name in SOURCE_DIRECTORIES:
            if (root / name).exists() or _is_link(root / name):
                ignored = {'playlist.json', 'playlist-manifest.js'} if name == 'audio' else set()
                if name == 'data':
                    ignored.add('headline_stats.json')
                _copy_tree(root / name, workspace / name, ignored_files=ignored)
        # Публичные страницы генерируются заново; берём только production assets вики.
        for name in ("wiki/assets", "wiki/admin/assets"):
            if (root / name).exists() or _is_link(root / name):
                _copy_tree(root / name, workspace / name)
        admin_index = root / "wiki/admin/index.html"
        if admin_index.exists() or _is_link(admin_index):
            checked_path(admin_index)
            (workspace / "wiki/admin").mkdir(parents=True, exist_ok=True)
            shutil.copy2(admin_index, workspace / "wiki/admin/index.html")
        # Не потерять музыку, которую раньше положили прямо в deploy/audio.
        if (root / "deploy/audio").exists() or _is_link(root / "deploy/audio"):
            _copy_tree(root / "deploy/audio", workspace / "deploy/audio",
                       ignored_files={'playlist.json', 'playlist-manifest.js'})
        database = Path(database)
        if database.exists():
            snapshot_database(database, workspace / "data/nst.db")
        elif from_store:
            raise ValueError("--from-store требует существующий срез SQLite")
        yield workspace


def build_environment(workspace, *, offline=False, source_database=None):
    """Не передавать генераторам секреты, внешние DB_PATH/PYTHONPATH и живой VK."""
    environment = {key: value for key, value in os.environ.items()
                   if key not in PRIVATE_ENV and not key.startswith("NST_EDITOR_")
                   and not key.upper().endswith(('_TOKEN', '_SECRET', '_PASSWORD', '_API_KEY',
                                                '_ACCESS_KEY', '_SECRET_KEY'))}
    environment["NST_EDITOR_API"] = os.environ.get("NST_EDITOR_API", "")
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    environment["NST_RUN_LIVE_TESTS"] = "0"
    decisions = environment.get("SPORTCUP_DECISIONS")
    if decisions:
        safe_name(decisions)
        path = Path(decisions)
        if path.is_absolute() or ".." in path.parts:
            raise ValueError("SPORTCUP_DECISIONS для защищённой сборки должен быть относительным входом")
        environment["SPORTCUP_DECISIONS"] = str(Path(workspace) / path)
    guard = Path(workspace) / ".nst-build-guard"
    guard.mkdir()
    shutil.copy2(Path(__file__).with_name('build_guard.py'), guard / '_nst_build_guard.py')
    (guard / 'sitecustomize.py').write_text(
        'from _nst_build_guard import install\n'
        f'install({str(workspace)!r}, {str(source_database) if source_database is not None else None!r}, '
        f'offline={offline!r})\n', encoding='utf-8')
    environment['PYTHONPATH'] = os.pathsep.join((str(guard), str(workspace)))
    temporary = Path(workspace) / '.nst-tmp'
    temporary.mkdir()
    for key in ('TEMP', 'TMP', 'TMPDIR'):
        environment[key] = str(temporary)
    return environment


def code_identity(root, workspace):
    """Версия Git плюс хеш фактически скопированных исходников при dirty-дереве."""
    inventory = file_inventory(workspace)
    code = {name: value for name, value in inventory.items()
            if not name.startswith(("data/", "audio/", "deploy/"))}
    result = {"commit": None, "dirty": None, "sha256": _json_digest(code)}
    if (Path(root) / ".git").exists():
        checked_path(Path(root) / '.git')
        options = {"cwd": root, "capture_output": True, "text": True}
        result["commit"] = subprocess.run(
            ["git", "--no-optional-locks", "rev-parse", "HEAD"], check=True, **options).stdout.strip()
        result["dirty"] = bool(subprocess.run(
            ["git", "--no-optional-locks", "status", "--porcelain"], check=True, **options).stdout.strip())
    result["inputs_sha256"] = _json_digest(inventory)
    return result


def write_manifest(directory, metadata):
    """Манифест записывается последним; собственный хеш в него не входит."""
    manifest = {**metadata, "version": 1, "files": file_inventory(directory)}
    (Path(directory) / MANIFEST_NAME).write_text(
        json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    return manifest


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"повтор ключа манифеста: {key}")
        result[key] = value
    return result


def load_manifest_json(path):
    """Строгий JSON манифеста: повтор ключа не означает «последний победил»."""
    return json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=_unique_object)


def _matches_inventory(saved, actual):
    return (isinstance(saved, dict) and all(
        isinstance(entry, dict) and set(entry) == {'sha256', 'size'}
        and isinstance(entry['sha256'], str) and type(entry['size']) is int
        for entry in saved.values()) and saved == actual)


def check_chunk_references(directory):
    """Не публиковать успешный HTML/JSON, ссылающийся на пропавший lazy-чанк."""
    files = files_in(directory)
    year_file = re.compile(r'timeline-(?:[0-9]{4}|undated)-([0-9a-f]{20})\.html')
    year_href = re.compile(r'(?:^|\s)href=["\'](site-data/timeline-(?:[0-9]{4}|undated)(?:-[0-9a-f]{20})?\.html)(?:#[^"\']*)?["\']', re.I)
    for name, path in files.items():
        if name.startswith('site-data/'):
            digest = path.stem if re.fullmatch(r'[0-9a-f]{20,64}\.json', path.name) else None
            year = year_file.fullmatch(path.name)
            if year:
                digest = year.group(1)
            if digest and not sha256_file(path).startswith(digest):
                raise ValueError(f"имя content-addressed чанка не совпадает с SHA-256: {name}")
        if path.suffix not in {'.html', '.json', '.js'}:
            continue
        content = path.read_text(encoding='utf-8')
        references = re.findall(r'site-data/[A-Za-z0-9_./-]+\.json', content)
        if name == 'timeline.html':
            references.extend(year_href.findall(content))
        for url in references:
            safe_name(url)
            if url not in files:
                raise ValueError(f"в {name} не подготовлен обязательный чанк: {url}")


def verify_bundle(directory):
    directory = checked_path(directory)
    files = files_in(directory)
    try:
        manifest = load_manifest_json(files[MANIFEST_NAME])
    except (KeyError, OSError, ValueError) as error:
        raise ValueError(f"нет корректного манифеста релиза {directory}: {error}") from None
    if (not isinstance(manifest, dict) or type(manifest.get("version")) is not int or manifest['version'] != 1
            or not _matches_inventory(manifest.get('files'), file_inventory(directory))):
        raise ValueError(f"состав или SHA-256 релиза не совпадает с манифестом: {directory}")
    return manifest


@contextmanager
def stage_directory(target):
    target = checked_path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    # Соседний каталог гарантирует тот же том и rename вместо межтомного копирования.
    staged = Path(tempfile.mkdtemp(prefix=f".{target.name}-stage-", dir=target.parent))
    try:
        yield staged
    finally:
        # При аварийном автооткате журнал и оба комплекта остаются для оператора.
        lock = target.with_name(f'.{target.name}.publish-lock')
        try:
            retained = load_manifest_json(checked_path(lock)).get('prepared') == staged.name
        except (OSError, ValueError, AttributeError):
            retained = False
        if staged.exists() and not retained:
            checked_path(staged)
            shutil.rmtree(staged)


def _saved_name(target, kind):
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    saved = checked_path(target.with_name(f".{target.name}-{kind}-{stamp}-{uuid.uuid4().hex[:10]}"))
    if saved.exists():
        raise ValueError(f"путь сохранённого релиза уже занят: {saved}")
    return saved


def keep_prepared(staged, target):
    """Оставить проверенный кандидат без изменения активного каталога."""
    verify_bundle(staged)
    ready = _saved_name(Path(target), "ready")
    Path(staged).rename(ready)
    return ReleaseResult(ready)


def publish_bundle(staged, target, *, legacy=False, allow_legacy=False):
    """Windows не заменяет непустую папку: old→backup, stage→target, при ошибке backup→old.

    Между rename есть короткое окно отсутствующего target, но не смешанного комплекта.
    Для zero-downtime на VPS следует переключать Caddy на отдельный подготовленный релиз.
    Lock содержит пути восстановления на случай аварийного завершения процесса/питания.
    """
    staged, target = checked_path(staged), checked_path(target)
    if staged.parent != target.parent or staged == target:
        raise ValueError("подготовленный и активный релиз должны быть разными соседними каталогами")
    if not legacy:
        verify_bundle(staged)
    else:
        files_in(staged)
    lock = checked_path(target.with_name(f".{target.name}.publish-lock"))
    try:
        descriptor = os.open(lock, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise RuntimeError(f"релиз уже переключается или требует восстановления: {lock}") from None
    previous = None
    receipt = None
    receipt_owned = False
    published = False
    rollback_failed = False
    warnings = []
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            # Повторная проверка под lock: другой build мог успеть сменить активный релиз.
            if target.exists():
                files_in(target)
                if (target / MANIFEST_NAME).exists():
                    verify_bundle(target)
                elif not allow_legacy:
                    raise ValueError("у активного релиза нет манифеста; для первого перехода "
                                     "нужен явный --allow-legacy-deploy")
                previous = _saved_name(target, "previous")
                receipt = previous.with_name(previous.name + '.receipt.json')
                with receipt.open('x', encoding='utf-8') as saved:
                    receipt_owned = True
                    json.dump({'version': 1, 'directory': previous.name,
                               'files': file_inventory(target, include_manifest=True)}, saved,
                              ensure_ascii=False, sort_keys=True)
                    saved.flush()
                    os.fsync(saved.fileno())
            json.dump({"pid": os.getpid(), "target": target.name, "prepared": staged.name,
                       "previous": previous.name if previous else None}, stream)
            stream.flush()
            os.fsync(stream.fileno())
        if previous:
            target.rename(previous)
        try:
            staged.rename(target)
            published = True
        except BaseException:
            if previous:
                try:
                    previous.rename(target)
                except BaseException as error:
                    rollback_failed = True
                    raise RuntimeError(f"переключение не выполнено; прежний релиз сохранён в {previous}; "
                                       f"автооткат не удался: {error}") from error
            raise
    finally:
        if not rollback_failed:
            for path in (receipt if receipt_owned and not previous.exists() else None, lock):
                if path is None:
                    continue
                try:
                    path.unlink()
                except OSError as error:
                    if published:
                        warnings.append(f"релиз переключён, не очищен служебный файл {path}: {error}")
                    else:
                        # Не скрывать исходную ошибку переключения ошибкой cleanup.
                        exception = sys.exception()
                        if exception is not None:
                            exception.add_note(f"не очищен служебный файл {path}: {error}")
    return ReleaseResult(target, previous, tuple(warnings))


def rollback_release(previous, target):
    """Обратное переключение; не удалять ни предыдущий, ни заменяемый релиз."""
    previous, target = checked_path(previous), checked_path(target)
    if previous.parent != target.parent or not previous.name.startswith(f".{target.name}-previous-"):
        raise ValueError("откат разрешён только из сохранённого соседнего previous-релиза")
    receipt = checked_path(previous.with_name(previous.name + '.receipt.json'))
    try:
        saved = load_manifest_json(receipt)
    except (OSError, ValueError):
        raise ValueError(f"нет корректной контрольной описи предыдущего релиза: {receipt}") from None
    if (not isinstance(saved, dict) or type(saved.get('version')) is not int or saved['version'] != 1
            or saved.get('directory') != previous.name
            or not _matches_inventory(saved.get('files'), file_inventory(previous, include_manifest=True))):
        raise ValueError("SHA-256 предыдущего релиза не совпадает с сохранённой описью")
    return publish_bundle(previous, target, legacy=not (previous / MANIFEST_NAME).exists(), allow_legacy=True)


def promote_release(prepared, target, *, allow_legacy=False):
    """Переключить ранее проверенный --prepare-only кандидат без повторной сборки."""
    prepared, target = checked_path(prepared), checked_path(target)
    if prepared.parent != target.parent or not prepared.name.startswith(f".{target.name}-ready-"):
        raise ValueError("публикация разрешена только из подготовленного соседнего ready-релиза")
    return publish_bundle(prepared, target, allow_legacy=allow_legacy)

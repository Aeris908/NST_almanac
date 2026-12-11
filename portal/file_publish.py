import json
import shutil
import stat
import tempfile
from contextlib import contextmanager
from pathlib import Path

from portal.release import checked_path, safe_name


def _is_link(path):
    # `is_junction()` есть только в Python 3.12+, а публикация может запускаться на более старом runtime.
    junction = getattr(path, "is_junction", None)
    if path.is_symlink() or (junction is not None and junction()):
        return True
    try:
        attributes = path.lstat().st_file_attributes
    except (AttributeError, FileNotFoundError, NotADirectoryError):
        return False
    return bool(attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)


@contextmanager
def stage_sources(directory, sources, source_root):
    directory = checked_path(directory)
    source_root = checked_path(source_root)
    if _is_link(source_root):
        raise ValueError(f"каталог источников публикации является ссылкой: {source_root}")
    if not source_root.is_dir():
        raise ValueError(f"каталог источников публикации не является папкой: {source_root}")
    checked = []
    for name, source in sources.items():
        safe_name(name)
        source = Path(source)
        try:
            relative = source.relative_to(source_root)
        except ValueError:
            raise ValueError(f"источник публикации вне каталога: {source}") from None
        current = source_root
        for part in relative.parts:
            current = current / part
            if _is_link(current):
                raise ValueError(f"источник публикации является ссылкой: {current}")
        if not source.is_file():
            raise ValueError(f"нет файла источника публикации: {source}")
        checked.append((name, source))
    directory.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=f".{directory.name}-", dir=directory.parent) as temporary:
        staged = Path(temporary)
        for name, source in checked:
            target = staged / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
        yield staged


def _managed_parents(directory, names):
    parents = set()
    for name in names:
        parent = (directory / name).parent
        while parent != directory:
            parents.add(parent)
            parent = parent.parent
    return parents


def _rollback(directory, backup, changed, planned, existing_directories, directory_existed):
    errors = []
    for name in changed:
        target = directory / name
        try:
            if _is_link(target):
                raise RuntimeError(f"путь восстановления заменён ссылкой: {target}")
            if target.is_dir():
                raise RuntimeError(f"путь публикации заменён папкой: {target}")
            saved = backup / name
            if saved.exists() or _is_link(saved):
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(saved, target)
            elif target.exists() or _is_link(target):
                target.unlink()
        except Exception as error:  # noqa: BLE001 — продолжить восстановление остальных файлов.
            errors.append(f"{target}: {error}")
    for parent in sorted(_managed_parents(directory, planned) - existing_directories,
                         key=lambda path: len(path.parts), reverse=True):
        try:
            parent.rmdir()
        except OSError:
            pass
    if not directory_existed:
        try:
            directory.rmdir()
        except OSError:
            pass
    if errors:
        raise RuntimeError("; ".join(errors))


def replace_files(staged, directory, files, owned, manifest_name, *, backup_parent=None):
    """Публиковать с откатом; явный backup_parent оставляет backup внутри sandbox."""
    staged = checked_path(staged)
    directory = checked_path(directory)
    files = set(files)
    owned = set(owned)
    touched = files | owned | {manifest_name}
    names_by_casefold = {}
    for name in touched:
        safe_name(name)
        folded = name.casefold()
        previous = names_by_casefold.setdefault(folded, name)
        if previous != name:
            raise ValueError(f"имена публикации неоднозначны без учёта регистра: {previous!r}, {name!r}")
    if _is_link(directory):
        raise ValueError(f"каталог публикации является ссылкой: {directory}")
    if directory.exists() and not directory.is_dir():
        raise ValueError(f"каталог публикации не является папкой: {directory}")
    for name in touched:
        relative = Path(name)
        if relative.is_absolute() or not relative.parts or any(part in {"", ".", ".."} for part in relative.parts):
            raise ValueError(f"небезопасное имя файла публикации: {name!r}")
        checked_path(staged / name)
        if not (staged / name).is_file() and name in files:
            raise ValueError(f"нет подготовленного файла публикации: {name}")
        target = directory / name
        if (target.exists() or _is_link(target)) and (not target.is_file() or _is_link(target)):
            raise ValueError(f"по пути файла публикации находится папка или ссылка: {target}")
        for parent in _managed_parents(directory, {name}):
            if _is_link(parent):
                raise ValueError(f"родительский каталог публикации является ссылкой: {parent}")
            if parent.exists() and not parent.is_dir():
                raise ValueError(f"небезопасный родительский каталог публикации: {parent}")

    directory_existed = directory.exists()
    existing_directories = {path for path in _managed_parents(directory, touched) if path.is_dir()}
    backup_parent = checked_path(directory.parent if backup_parent is None else backup_parent)
    if backup_parent == staged or staged in backup_parent.parents:
        raise ValueError("резервная копия не должна находиться внутри временного staging")
    if any(backup_parent == directory / name or directory / name in backup_parent.parents for name in touched):
        raise ValueError("каталог резервной копии совпадает с файлом публикации")
    backup_parent.mkdir(parents=True, exist_ok=True)
    backup = Path(tempfile.mkdtemp(prefix=f".{directory.name}-backup-", dir=backup_parent))
    keep_backup = False
    try:
        for name in touched:
            source = directory / name
            if source.exists() or _is_link(source):
                saved = backup / name
                saved.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, saved)
        try:
            changed = set()
            directory.mkdir(parents=True, exist_ok=True)
            for name in sorted(files):
                target = directory / name
                target.parent.mkdir(parents=True, exist_ok=True)
                (staged / name).replace(target)
                changed.add(name)
            for name in sorted(owned - files):
                stale = directory / name
                if stale.exists() or _is_link(stale):
                    stale.unlink()
                    changed.add(name)
            manifest = {"version": 1, "files": sorted(files)}
            (staged / manifest_name).write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            (staged / manifest_name).replace(directory / manifest_name)
            changed.add(manifest_name)
        except BaseException:
            try:
                _rollback(directory, backup, changed, touched, existing_directories, directory_existed)
            except BaseException as rollback_error:
                keep_backup = True
                raise RuntimeError(
                    f"публикация {directory} не выполнена, откат завершился ошибкой: {rollback_error}; "
                    f"резервная копия сохранена: {backup}"
                ) from rollback_error
            raise
    finally:
        if not keep_backup:
            shutil.rmtree(backup)

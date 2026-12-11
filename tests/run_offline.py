"""Проверки без известных секретов, рабочей БД и внешней сети; loopback доступен.

Запуск: ``python tests/run_offline.py [аргументы pytest]``.
Чистая копия без SQLite-файлов: ``python tests/run_offline.py --clean-tree -ra``.
Отдельная проверка: ``python tests/run_offline.py --script tests/fixture_db.py``.
Защита наследуется дочерними Python-процессами через временный sitecustomize.
Это не OS sandbox: -S, native-код, прежние дескрипторы и враждебное изменение
bootstrap не изолированы. Окружение очищается по именам, а не по содержимому:
неизвестные имена секретов не распознаются. Отслеживаются файловые алиасы,
созданные/переименованные при работающем guard, не все прежние hardlink системы.
SQLite ATTACH к именованным файлам запрещён: authorizer не раскрывает путь из
параметров. Пустое имя временной БД разрешено для штатного SQLite VACUUM.
"""

import atexit
import ipaddress
import json
import os
import runpy
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
_protected_db = {ROOT / "data" / name for name in
                 ("nst.db", "nst.db-wal", "nst.db-shm", "nst.db-journal")}
_installed = False
_bootstrap = None
_protected_aliases = set()
_protected_ids = set()
_sqlite_connect = sqlite3.connect
_sqlite_connection = sqlite3.Connection
_sqlite_cursor = sqlite3.Cursor
_factory_cache = {}
_FILE_ERROR = "Offline-проверки не читают секреты и рабочую БД"
_node_roots = set()


def _local(address):
    """Разрешены только настоящие loopback-адреса, без внешнего DNS."""
    host = address[0] if isinstance(address, tuple) and address else address
    if isinstance(host, bytes):
        host = host.decode("ascii", errors="replace")
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(str(host).split("%", 1)[0]).is_loopback
    except ValueError:
        return False


def _path(value, *, resolve=True):
    if not isinstance(value, (str, bytes, os.PathLike)):
        return None
    text = os.fsdecode(value)
    if text.startswith("file:"):
        text = unquote(urlsplit(text).path)
        if os.name == "nt" and len(text) > 2 and text[0] == "/" and text[2] == ":":
            text = text[1:]
    return Path(text).resolve() if resolve else Path(text).absolute()


def _named_protected(path):
    name = path.name.casefold().rstrip(" .") if os.name == "nt" else path.name
    return (path in _protected_db or path in _protected_aliases or name == ".env"
            or (name.startswith(".env.") and name != ".env.example"))


def _identity(path):
    """Только файловые метаданные; содержимое защищённого файла не открывается."""
    try:
        info = path.stat()
    except OSError:
        return None
    return (info.st_dev, info.st_ino) if info.st_ino else None


def _file_denied(value):
    path = _path(value)
    if path is None:
        return False
    return (_named_protected(path) or _named_protected(_path(value, resolve=False))
            or bool(_protected_ids and _identity(path) in _protected_ids))


def _remember_alias(source, target):
    """Наблюдавшийся hardlink/rename остаётся закрытым, в том числе в дочернем Python."""
    identity = _identity(source)
    if identity:
        _protected_ids.add(identity)
    _protected_aliases.add(target)
    os.environ["NST_TEST_FILE_GUARD"] = json.dumps({
        "aliases": sorted(map(str, _protected_aliases)), "ids": sorted(_protected_ids),
    })


def _alias_path(value, directory_fd):
    # Разрешать неизвестный относительный dir_fd означало бы потерять источник алиаса.
    if directory_fd not in (None, -1) and not Path(os.fsdecode(value)).is_absolute():
        raise PermissionError("Offline-защита не разрешает файловые алиасы через dir_fd")
    return _path(value)


def _audit(event, args):
    """Проверка до ОС, включая reverse DNS, UDP sendmsg и обычный sqlite3.connect."""
    if event in {"socket.connect", "socket.sendto", "socket.sendmsg", "socket.getaddrinfo",
                 "socket.gethostbyname", "socket.gethostbyaddr", "socket.getnameinfo"}:
        address = args[1] if event in {"socket.connect", "socket.sendto", "socket.sendmsg"} else args[0]
        if event == "socket.sendmsg" and address is None:
            address = args[0].getpeername()
        if not _local(address):
            raise OSError("Внешняя сеть отключена во время offline-проверки")
    if event in {"open", "sqlite3.connect"} and _file_denied(args[0]):
        raise PermissionError(_FILE_ERROR)
    if event in {"os.link", "os.rename"}:
        source = _alias_path(args[0], args[2])
        target = _alias_path(args[1], args[3])
        if _file_denied(args[0]) or _file_denied(args[1]):
            _remember_alias(source, target)


def _statement(owner, operation, *args, **kwargs):
    """SQLite сворачивает отказ authorizer в DatabaseError; вернём явный отказ guard."""
    con = owner if isinstance(owner, _sqlite_connection) else owner.connection
    con._offline_attach_denied = False
    try:
        return operation(*args, **kwargs)
    except sqlite3.Error as error:
        if con._offline_attach_denied:
            raise PermissionError(_FILE_ERROR) from error
        raise
    finally:
        con._offline_attach_denied = False


class _SqliteStatements:
    """Общие точки выполнения у соединения и курсора, без подмены native-объектов."""

    def execute(self, *args, **kwargs):
        return _statement(self, super().execute, *args, **kwargs)

    def executemany(self, *args, **kwargs):
        return _statement(self, super().executemany, *args, **kwargs)

    def executescript(self, *args, **kwargs):
        return _statement(self, super().executescript, *args, **kwargs)


class _SqliteConnection(_SqliteStatements):
    """Неотключаемый ATTACH-authorizer, совместимый с пользовательским authorizer."""

    def __init__(self, *args, **kwargs):
        self._offline_attach_denied = False
        self._offline_authorizer = None
        super().__init__(*args, **kwargs)
        super().set_authorizer(self._offline_authorize)

    def _offline_authorize(self, action, *args):
        if action == sqlite3.SQLITE_ATTACH and args[0] != "":
            self._offline_attach_denied = True
            return sqlite3.SQLITE_DENY
        if self._offline_authorizer is not None:
            return self._offline_authorizer(action, *args)
        return sqlite3.SQLITE_OK

    def set_authorizer(self, authorizer, /):
        if authorizer is not None and not callable(authorizer):
            raise TypeError("authorizer должен быть callable или None")
        result = super().set_authorizer(self._offline_authorize)
        self._offline_authorizer = authorizer
        return result

    def cursor(self, factory=_sqlite_cursor):
        return super().cursor(factory=_guarded_factory(factory, _SqliteStatements, _sqlite_cursor))


def _guarded_factory(factory, mixin, expected):
    """Сохранять наследников Connection/Cursor, в том числе фабрики проверочных mock."""
    if not isinstance(factory, type) or not issubclass(factory, expected):
        raise TypeError("Offline-фабрика SQLite должна быть классом Connection/Cursor")
    if issubclass(factory, mixin):
        return factory
    key = factory, mixin
    if key not in _factory_cache:
        _factory_cache[key] = type(f"Offline{factory.__name__}", (mixin, factory), {})
    return _factory_cache[key]


def _connect(*args, **kwargs):
    positional = list(args)
    if len(positional) > 5:
        positional[5] = _guarded_factory(positional[5], _SqliteConnection, _sqlite_connection)
    else:
        factory = kwargs.get("factory", _sqlite_connection)
        kwargs["factory"] = _guarded_factory(factory, _SqliteConnection, _sqlite_connection)
    return _sqlite_connect(*positional, **kwargs)


def _secret_name(name):
    """Явный denylist; произвольные неизвестные названия секретов не распознаются."""
    name = name.upper()
    return name.endswith(("_TOKEN", "_SECRET", "_PASSWORD", "_API_KEY", "_ACCESS_KEY",
                          "_PRIVATE_KEY", "_CREDENTIALS")) or name in {
        "NST_POSTGRES_URL", "DATABASE_URL", "NST_PG_TEST_URL", "NST_DB_PATH", "PGPASSWORD",
        "NST_EDITOR_NAME", "NST_EDITOR_ORIGINS", "VERCEL", "SPORTCUP_DECISIONS",
    }


def install_sandbox():
    """Включить защиту до импорта db.build_db/build_final_analytics и collection."""
    global _installed, _bootstrap
    if _installed:
        return
    _installed = True
    sys.path.insert(0, str(ROOT))
    for name in list(os.environ):
        if _secret_name(name):
            os.environ.pop(name, None)
    if os.environ.get("NST_TEST_FILE_GUARD"):
        inherited = json.loads(os.environ["NST_TEST_FILE_GUARD"])
        _protected_aliases.update(map(Path, inherited["aliases"]))
        _protected_ids.update(map(tuple, inherited["ids"]))
    os.environ["NST_RUN_LIVE_TESTS"] = "0"
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    sys.dont_write_bytecode = True
    sys.addaudithook(_audit)
    sqlite3.connect = sqlite3.dbapi2.connect = _connect
    sqlite3.Connection = sqlite3.dbapi2.Connection = _guarded_factory(
        _sqlite_connection, _SqliteConnection, _sqlite_connection,
    )

    import portal.env_file as env

    env.ENV_PATH = ROOT / "__nst_test_env_disabled__"
    env.parse = lambda path=None: {}
    env.load = lambda path=None: {}
    env.secret = lambda name, path=None: os.environ.get(name, "")

    if os.environ.get("NST_TEST_NODE_ROOT"):
        _install_node_guard()

    # sitecustomize нужен CLI-тестам: их отдельный Python тоже импортирует старую аналитику.
    if not os.environ.get("NST_TEST_BOOTSTRAP"):
        directory = ROOT / "scratch"
        directory.mkdir(exist_ok=True)
        _bootstrap = tempfile.TemporaryDirectory(prefix="nst-offline-", dir=directory)
        atexit.register(_bootstrap.cleanup)
        boot = Path(_bootstrap.name)
        (boot / "sitecustomize.py").write_text(
            "from run_offline import install_sandbox\ninstall_sandbox()\n", encoding="utf-8"
        )
        os.environ["NST_TEST_BOOTSTRAP"] = str(boot)
        paths = [str(boot), str(ROOT / "tests"), str(ROOT)]
        if os.environ.get("PYTHONPATH"):
            paths.append(os.environ["PYTHONPATH"])
        os.environ["PYTHONPATH"] = os.pathsep.join(paths)


def _install_node_guard():
    """Передать собственный Node preload каждому child, не наследуя чужие опции.

    Python-окружение остаётся без NODE_OPTIONS. Ограничение resolver не запрещает
    файловые/сетевые native-вызовы и не защищает от намеренной подмены bootstrap.
    """
    root = Path(os.environ["NST_TEST_NODE_ROOT"]).resolve()
    if root != ROOT:
        raise RuntimeError("Node-проверка должна запускаться из своей чистой копии")
    guard = ROOT / "tests" / "node_runtime_guard.cjs"
    if not guard.is_file():
        raise RuntimeError("Отсутствует preload ограничения Node-модулей")
    _node_roots.add(root)
    for name in list(os.environ):
        if name.upper() in {"NODE_PATH", "NODE_OPTIONS"}:
            os.environ.pop(name)
    original = subprocess.Popen

    class NodeGuardPopen(original):
        """Все дочерние команды получают только известный preload текущей копии."""

        def __init__(self, args, *positional, **keywords):
            positional = list(positional)
            supplied = positional[10] if len(positional) > 10 else keywords.get("env")
            environment = dict(os.environ if supplied is None else supplied)
            for name in list(environment):
                if name.upper() in {"NODE_PATH", "NODE_OPTIONS"}:
                    environment.pop(name)
            cwd = positional[9] if len(positional) > 9 else keywords.get("cwd")
            directory = Path(cwd or os.getcwd()).resolve()
            # Dependency-тесты могут строить ещё одну проверенную копию в tmp_path.
            selected = max((path for path in _node_roots if directory.is_relative_to(path)),
                           key=lambda path: len(path.parts), default=root)
            environment["NST_TEST_NODE_ROOT"] = str(selected)
            environment["NODE_OPTIONS"] = ("--no-global-search-paths --require "
                                            + json.dumps(str(guard), ensure_ascii=False))
            if len(positional) > 10:
                positional[10] = environment
            else:
                keywords["env"] = environment
            super().__init__(args, *positional, **keywords)

    subprocess.Popen = NodeGuardPopen


def _plain_node_path(path):
    """Проверить каждый исходный компонент до resolve/read/copy, включая scope."""
    relative = path.relative_to(ROOT)
    if ".." in relative.parts:
        raise ValueError("недопустимый путь Node-зависимости")
    current = ROOT
    for part in (None, *relative.parts):
        if part is not None:
            current /= part
        if current.is_symlink() or current.is_junction():
            raise ValueError(f"{current}: ссылки Node-зависимостей не копируются")


def _copy_node_dependencies(target):
    """Материализовать runtime-цепочку jsdom из установленного wiki/admin lock.

    Исходники берутся из чистой копии, библиотеки — только из объявленного
    node_modules текущего checkout. NODE_PATH и код другого checkout не нужны.
    Версии сверяются с lock; это не проверка байтов npm-архивов по integrity.
    """
    admin = ROOT / "wiki" / "admin"
    modules = admin / "node_modules"
    hint = "Node-зависимости: выполните npm --prefix wiki/admin ci --ignore-scripts"
    try:
        for path in (admin / "package.json", admin / "package-lock.json", modules):
            _plain_node_path(path)
        package = json.loads((admin / "package.json").read_text(encoding="utf-8"))
        lock = json.loads((admin / "package-lock.json").read_text(encoding="utf-8"))
        packages = lock["packages"]
        declared = package["devDependencies"]["jsdom"]
        if declared != packages[""]["devDependencies"]["jsdom"]:
            raise ValueError("package.json расходится с lock")
        if (not admin.resolve().is_relative_to(ROOT.resolve())
                or modules.is_symlink() or modules.is_junction()
                or not modules.resolve().is_relative_to(admin.resolve())):
            raise ValueError("node_modules указывает за пределы пакета")
        pending, selected = ["node_modules/jsdom"], {}
        while pending:
            key = pending.pop()
            if key in selected:
                continue
            relative = Path(key)
            if relative.parts[0] != "node_modules" or ".." in relative.parts:
                raise ValueError("недопустимый путь в lock")
            entry = packages[key]
            source = admin / relative
            _plain_node_path(source / "package.json")
            if entry.get("link") or not source.resolve().is_relative_to(modules.resolve()):
                raise ValueError(f"{key}: локальные ссылки не являются npm-зависимостью")
            metadata = json.loads((source / "package.json").read_text(encoding="utf-8"))
            if (metadata["name"] != key.rsplit("node_modules/", 1)[-1]
                    or metadata["version"] != entry["version"]):
                raise ValueError(f"{key}: установленная версия расходится с lock")
            if any(path.is_symlink() or path.is_junction() for path in (source, *source.rglob("*"))):
                raise ValueError(f"{key}: ссылки внутри библиотеки не копируются")
            selected[key] = source
            for name in entry.get("dependencies", {}):
                parent = relative
                while True:
                    dependency = (parent / "node_modules" / name).as_posix()
                    if parent.name != "node_modules" and dependency in packages:
                        pending.append(dependency)
                        break
                    if not parent.parts:
                        raise ValueError(f"{key}: зависимость {name} отсутствует в lock")
                    parent = parent.parent
        # Сначала проверяется вся цепочка, затем копируются только locked-пакеты.
        for key, source in sorted(selected.items()):
            shutil.copytree(source, target / "wiki" / "admin" / key,
                            ignore=shutil.ignore_patterns("node_modules"))
    except (OSError, ValueError, KeyError) as error:
        raise RuntimeError(f"{hint}; {error}") from error
    print(f"Node-зависимости: jsdom {packages['node_modules/jsdom']['version']}, "
          f"locked-пакетов {len(selected)}", flush=True)
    _node_roots.add(target.resolve())


def run_clean_tree(args):
    """Проверить дерево без рабочей БД, не перемещая и не читая её в исходном проекте."""
    listed = subprocess.run([
        "git", "ls-files", "--cached", "--others", "--exclude-standard", "-z",
    ], cwd=ROOT, capture_output=True, check=True)
    reports = list(args)
    # Отчёт должен пережить удаление временной копии; относительные пути — от исходного ROOT.
    for index, arg in enumerate(reports):
        if arg.startswith(("--junitxml=", "--junit-xml=")):
            key, value = arg.split("=", 1)
            reports[index] = f"{key}={(ROOT / value).resolve()}"
        elif index and reports[index - 1] in {"--junitxml", "--junit-xml"}:
            reports[index] = str((ROOT / arg).resolve())
    if not any(arg.startswith(("--junitxml", "--junit-xml")) for arg in reports):
        reports.append(f"--junitxml={ROOT / 'scratch' / 'offline-clean-tree.xml'}")

    with tempfile.TemporaryDirectory(prefix="nst-clean-tree-", dir=ROOT / "scratch") as temporary:
        target = Path(temporary)
        for raw in sorted(set(listed.stdout.decode("utf-8").split("\0")) - {""}):
            relative = Path(raw)
            if relative.parts[0] in {".browser-check", "output", "deploy"}:
                continue
            if relative.name.endswith((".db", ".sqlite", ".db-wal", ".db-shm", ".db-journal")):
                continue
            source = ROOT / relative
            if not source.exists():
                continue
            if not source.resolve().is_relative_to(ROOT):
                raise ValueError("Чистая проверка не копирует ссылки за пределы проекта")
            destination = target / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)
        assert not (target / "data" / "nst.db").exists(), "Рабочая БД попала в тестовую копию"
        _copy_node_dependencies(target)
        # Synthetic clean-tree тесты перечисляют лишь runner; preload — часть harness.
        shutil.copy2(Path(__file__).with_name("node_runtime_guard.cjs"),
                     target / "tests" / "node_runtime_guard.cjs")
        env = dict(os.environ)
        for name in ("NST_TEST_BOOTSTRAP", "NST_TEST_DB", "PYTHONPATH", "NODE_PATH", "NODE_OPTIONS"):
            env.pop(name, None)
        env["NST_TEST_NODE_ROOT"] = str(target.resolve())
        print("Изолированный прогон: data/nst.db физически отсутствует", flush=True)
        result = subprocess.run([
            sys.executable, "-B", str(target / "tests" / "run_offline.py"), *reports,
        ], cwd=target, env=env, check=False)
        assert not (target / "data" / "nst.db").exists(), "Проверки создали рабочую БД"
        return result.returncode


def main(argv=None):
    install_sandbox()
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] == "--clean-tree":
        return run_clean_tree(args[1:])
    if args and args[0] == "--script":
        if len(args) < 2:
            raise SystemExit("После --script нужен путь к проверочному скрипту")
        script = (ROOT / args[1]).resolve()
        if not script.is_relative_to(ROOT):
            raise SystemExit("Проверочный скрипт должен находиться внутри репозитория")
        sys.argv = [str(script), *args[2:]]
        runpy.run_path(str(script), run_name="__main__")
        return 0
    import pytest

    return pytest.main(["-p", "no:cacheprovider", "-m", "not live", *args])


if __name__ == "__main__":
    # Иначе conftest загружает второй экземпляр с другим набором алиасов/SQLite-фабрик.
    sys.modules.setdefault("run_offline", sys.modules[__name__])
    raise SystemExit(main())

"""Ограничения дочерних Python-процессов сборки, устанавливаемые до импорта генератора."""

import os
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit


def install(workspace, source_database=None, *, offline=False):
    """Секреты и исходная БД недоступны; запись разрешена только внутри workspace."""
    workspace = Path(workspace).resolve()
    source_database = Path(source_database).resolve() if source_database is not None else None

    def path_of(value):
        if not isinstance(value, (str, bytes, os.PathLike)):
            return None
        text = os.fsdecode(value)
        if text.startswith('file:'):
            text = unquote(urlsplit(text).path)
            if os.name == 'nt' and len(text) > 2 and text[0] == '/' and text[2] == ':':
                text = text[1:]
        return Path(text).resolve()

    def writable(value):
        path = path_of(value)
        if path is not None and not path.is_relative_to(workspace):
            raise PermissionError('Генератор может писать только внутри защищённого workspace')

    def audit(event, args):
        if offline and event in {'socket.connect', 'socket.sendto', 'socket.sendmsg',
                                 'socket.getaddrinfo', 'socket.gethostbyname', 'socket.gethostbyaddr',
                                 'socket.getnameinfo'}:
            raise OSError('Сеть отключена для защищённой сборки')
        if event in {'open', 'sqlite3.connect'}:
            path = path_of(args[0])
            if path is not None:
                if (path == source_database or path.name == '.env'
                        or (path.name.startswith('.env.') and path.name != '.env.example')):
                    raise PermissionError('Генераторы не читают секреты и исходную базу')
                if event == 'sqlite3.connect':
                    writable(path)
                else:
                    mode, flags = args[1:3]
                    write_mode = isinstance(mode, str) and any(char in mode for char in 'wax+')
                    if write_mode or flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND):
                        writable(path)
        if event in {'os.mkdir', 'os.remove', 'os.rmdir', 'os.rename', 'os.chmod', 'os.chown',
                     'os.utime', 'os.truncate', 'os.link', 'os.symlink'}:
            writable(args[0])
            if event in {'os.rename', 'os.link', 'os.symlink'}:
                writable(args[1])

    sys.addaudithook(audit)

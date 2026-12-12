"""Optional-журнал ACME: точная схема production от 11.12.2026 и чтение всех версий.

Журнал не входит в 19 canonical-таблиц. Его ключи и CHECK подтверждены отдельным
read-only запросом; init основной схемы и табличные блокировки его не меняют.
"""

import contextlib
import re
import sqlite3

TABLE = "acme_editor_events"
COLUMNS = ("kind", "item_key", "version", "source_version", "value_json", "reason", "editor", "saved_at")
DDL = """
CREATE TABLE IF NOT EXISTS acme_editor_events (
    kind TEXT NOT NULL CHECK (kind IN ('nickname', 'tournament', 'match')),
    item_key TEXT NOT NULL,
    version INTEGER NOT NULL CHECK (version > 0),
    source_version TEXT NOT NULL,
    value_json TEXT NOT NULL,
    reason TEXT NOT NULL,
    editor TEXT NOT NULL,
    saved_at TEXT NOT NULL,
    PRIMARY KEY (kind, item_key, version)
)
"""


def _raw(connection):
    """Снять только известные обёртки транзакции и PG, не открывая второго соединения."""
    while getattr(connection, "connection", connection) is not connection:
        connection = connection.connection
    return getattr(connection, "_raw", connection)


def _rows(connection, statement):
    with contextlib.closing(_raw(connection).cursor()) as cursor:
        cursor.execute(statement)
        return [tuple(row) for row in cursor.fetchall()]


def table_columns(connection):
    """Полный каталог пользовательских таблиц; ошибки доступа не означают отсутствие."""
    connection = _raw(connection)
    if isinstance(connection, sqlite3.Connection):
        tables = [row[0] for row in _rows(connection,
                  "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        return {table: [(row[1], row[2].lower()) for row in _rows(
            connection, 'PRAGMA table_info("' + table.replace('"', '""') + '")')] for table in tables}
    result = {}
    for table, column, kind in _rows(connection, """
        SELECT c.table_name, c.column_name, c.data_type
        FROM information_schema.columns c
        JOIN information_schema.tables t
          ON c.table_schema = t.table_schema AND c.table_name = t.table_name
        WHERE c.table_schema = current_schema() AND t.table_type = 'BASE TABLE'
        ORDER BY c.table_name, c.ordinal_position
    """):
        result.setdefault(table, []).append((column, kind.lower()))
    return result


def check_columns(columns):
    """Нельзя тихо потерять новую колонку или привести иной тип к известному."""
    expected = {(column, "integer" if column == "version" else "text") for column in COLUMNS}
    if set(columns) != expected or len(columns) != len(expected):
        raise ValueError(f"Несовместимые колонки {TABLE}: {columns!r}")


def columns(connection):
    """Колонки только optional-таблицы; отсутствует лишь при пустом ответе каталога."""
    if isinstance(_raw(connection), sqlite3.Connection):
        result = _rows(connection, f'PRAGMA table_info("{TABLE}")')
        return [(row[1], row[2].lower()) for row in result] or None
    placeholder = "?" if hasattr(connection, "_raw") else "%s"
    with contextlib.closing(connection.cursor()) as cursor:
        cursor.execute(
            "select column_name, data_type from information_schema.columns "
            f"where table_schema = current_schema() and table_name = {placeholder}", (TABLE,))
        result = [(row[0], row[1].lower()) for row in cursor.fetchall()]
    return result or None


def read(connection):
    """Все версии событий дословно; отсутствие optional-журнала означает пустой список."""
    actual = columns(connection)
    if actual is None:
        return []
    check_columns(actual)
    names = ", ".join(f'"{column}"' for column in COLUMNS)
    return [dict(zip(COLUMNS, row)) for row in _rows(
        connection, f'SELECT {names} FROM "{TABLE}" ORDER BY kind,item_key,version')]


def ensure_schema(destination):
    """Создать пустое локальное расширение без commit, не изменяя canonical DDL."""
    if not isinstance(_raw(destination), sqlite3.Connection):
        raise ValueError("Схема optional-журнала создаётся только в SQLite-копии")
    actual = columns(destination)
    if actual is not None:
        check_columns(actual)
        info = _rows(destination, f'PRAGMA table_info("{TABLE}")')
        keys = {"kind": 1, "item_key": 2, "version": 3}
        if any(not row[3] or row[4] is not None or row[5] != keys.get(row[1], 0) for row in info):
            raise ValueError(f"Несовместимые NOT NULL/default/PK {TABLE}")
        sql = _rows(destination,
                    f"SELECT sql FROM sqlite_master WHERE type='table' AND name='{TABLE}'")[0][0]
        normalized = re.sub(r'\s+|"', "", sql).lower()
        if not all(check in normalized for check in (
            "check(kindin('nickname','tournament','match'))", "check(version>0)",
        )):
            raise ValueError(f"Несовместимые CHECK {TABLE}")
    destination.execute(DDL)


def copy(source, destination, *, source_columns=None):
    """Заменить журнал в чужой транзакции; отсутствие источника очищает прежние события."""
    actual = columns(source) if source_columns is None else source_columns.get(TABLE)
    if actual is not None:
        check_columns(actual)
    ensure_schema(destination)
    destination.execute(f'DELETE FROM "{TABLE}"')
    if actual is None:
        return 0
    names = ", ".join(f'"{column}"' for column in COLUMNS)
    rows = _rows(source, f'SELECT {names} FROM "{TABLE}"')
    destination.executemany(f'INSERT INTO "{TABLE}" ({names}) VALUES (?,?,?,?,?,?,?,?)', rows)
    return len(rows)

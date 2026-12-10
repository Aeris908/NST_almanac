"""Версионированный отпечаток содержимого SQLite/Postgres без записи и чтения секретов.

Один вызов читает один snapshot. Открытая транзакция SQLite либо REPEATABLE READ /
SERIALIZABLE в Postgres принадлежит вызывающему; собственная транзакция откатывается.
Обычный TEXT сохраняется дословно. JSON и даты в TEXT распознаются только в явно
перечисленных полях схемы, но не по сходству самого значения с JSON или датой.
"""

import contextlib
import hashlib
import json
import re
import sqlite3
from collections.abc import Mapping
from datetime import UTC, date, datetime
from decimal import Decimal

ALGORITHM = "nst-content-sha256-v1"
NORMALIZATION_VERSION = 1

JSON_COLUMNS = {
    ("tournament_docs", "payload"), ("tournament_docs", "match_keys"),
    ("incoming", "payload"), ("wiki_articles", "legacy_metadata"),
    ("wiki_articles", "media_json"), ("wiki_revisions", "media_json"),
}
DATETIME_COLUMNS = {
    ("players", "created_at"), ("players", "updated_at"),
    ("matches", "created_at"), ("matches", "updated_at"),
    ("corrections", "created_at"), ("corrections", "reverted_at"),
    ("incoming", "fetched_at"), ("standings", "fetched_at"),
    ("publish_requests", "created_at"), ("publish_requests", "applied_at"),
    ("wiki_articles", "created_at"), ("wiki_articles", "updated_at"),
    ("wiki_articles", "published_at"), ("wiki_articles", "deleted_at"),
    ("wiki_revisions", "created_at"), ("wiki_revisions", "published_at"),
}
DATE_COLUMNS = {("matches", "played_on")}
ISO_DATETIME = re.compile(
    r"\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?"
    r"(?:Z|[+-]\d{2}(?::?\d{2})?)?"
)


def _quoted(name):
    return '"' + name.replace('"', '""') + '"'


def _encoded(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"),
                      sort_keys=True, allow_nan=False).encode("utf-8")


def _query(connection, sql):
    with contextlib.closing(connection.cursor()) as cursor:
        cursor.execute(sql)
        names = [column[0] for column in cursor.description] if cursor.description else []
        return [tuple(row[name] for name in names) if isinstance(row, Mapping) else tuple(row)
                for row in cursor.fetchall()]


def _execute(connection, sql):
    with contextlib.closing(connection.cursor()) as cursor:
        cursor.execute(sql)


@contextlib.contextmanager
def _snapshot(connection):
    """Не завершать чужую транзакцию и не маскировать несогласованный READ COMMITTED."""
    raw = getattr(connection, "_raw", connection)  # db.pg.PgConnection или сырой psycopg
    if isinstance(raw, sqlite3.Connection):
        own = not raw.in_transaction
        if own:
            _execute(raw, "BEGIN")
        try:
            yield raw
        finally:
            if own:
                raw.rollback()
        return

    from psycopg.pq import TransactionStatus

    state = raw.info.transaction_status
    if state == TransactionStatus.IDLE:
        try:
            _execute(raw, "BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY" if raw.autocommit
                     else "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            yield raw
        finally:
            raw.rollback()
    elif state == TransactionStatus.INTRANS:
        isolation = _query(raw, "SHOW transaction_isolation")[0][0]
        if isolation.lower() not in {"repeatable read", "serializable"}:
            raise ValueError("Для отпечатка Postgres нужна транзакция REPEATABLE READ или SERIALIZABLE")
        yield raw
    else:
        raise ValueError("Соединение Postgres не готово к согласованному чтению")


def _kind(table, column, declared):
    declared = declared.lower().strip()
    base = declared.split("(", 1)[0].strip()
    if re.fullmatch(r"(?:tiny|small|medium|big)?int(?:eger|[248])?", base) or base in {
        "numeric", "decimal", "real", "double", "double precision", "float", "float4", "float8", "bool", "boolean",
    }:
        return "number"
    if base in {"json", "jsonb"}:
        return "json"
    if base in {"datetime", "timestamptz"} or base.startswith("timestamp"):
        return "datetime"
    if base == "date":
        return "date"
    if base in {"blob", "bytea"}:
        return "bytes"
    if any(word in base for word in ("text", "char", "clob")):
        key = (table, column)
        if key in JSON_COLUMNS:
            return "json"
        if key in DATETIME_COLUMNS:
            return "datetime"
        return "date" if key in DATE_COLUMNS else "text"
    return base or "dynamic"


def _schema(connection):
    """Только пользовательские таблицы; имена и колонки сортирует Python, не collation БД."""
    tables = {}
    if isinstance(connection, sqlite3.Connection):
        for (table,) in _query(connection, "SELECT name FROM sqlite_master WHERE type = 'table'"):
            if table.startswith("sqlite_"):
                continue
            tables[table] = [(row[1], _kind(table, row[1], row[2]))
                             for row in _query(connection, f"PRAGMA table_info({_quoted(table)})")]
    else:
        rows = _query(connection, """
            SELECT c.table_name, c.column_name, c.data_type
            FROM information_schema.columns c
            JOIN information_schema.tables t
              ON c.table_schema = t.table_schema AND c.table_name = t.table_name
            WHERE c.table_schema = current_schema() AND t.table_type = 'BASE TABLE'
        """)
        for table, column, declared in rows:
            tables.setdefault(table, []).append((column, _kind(table, column, declared)))
    return {table: sorted(columns) for table, columns in sorted(tables.items())}


def _number(value):
    """Без потери точности Decimal и без зависимости от decimal.getcontext().prec."""
    if isinstance(value, bool):
        value = int(value)
    number = value if isinstance(value, Decimal) else Decimal(str(value))
    if not number.is_finite():
        return "NaN" if number.is_nan() else ("-Infinity" if number.is_signed() else "Infinity")
    sign, digits, exponent = number.as_tuple()
    text = "".join(map(str, digits))
    if not number:
        return "0"
    trimmed = text.rstrip("0")
    exponent += len(text) - len(trimmed)
    return ("-" if sign else "") + trimmed + "e" + str(exponent)


def _timestamp(value):
    if isinstance(value, str):
        if not ISO_DATETIME.fullmatch(value):
            return None
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    # SQLite datetime('now') и старые timestamp без timezone — UTC, как db.pg.NOW_TEXT.
    value = value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    return value.isoformat(timespec="microseconds").replace("+00:00", "Z")


def _scalar(value):
    if value is None:
        return ["null"]
    if isinstance(value, str):
        return ["text", value]
    if isinstance(value, (bool, int, float, Decimal)):
        return ["number", _number(value)]
    if isinstance(value, (bytes, bytearray, memoryview)):
        return ["bytes", bytes(value).hex()]
    if isinstance(value, datetime):
        return ["datetime", _timestamp(value)]
    if isinstance(value, date):
        return ["date", value.isoformat()]
    raise TypeError(f"Неподдерживаемый тип значения для отпечатка: {type(value).__name__}")


def _json_value(value):
    if isinstance(value, dict):
        if not all(isinstance(key, str) for key in value):
            raise TypeError("Ключи JSON должны быть строками")
        return ["object", [[key, _json_value(item)] for key, item in sorted(value.items())]]
    if isinstance(value, list):
        return ["array", [_json_value(item) for item in value]]
    if isinstance(value, bool):
        return ["bool", value]
    return _scalar(value)


def _json_object(pairs):
    """Дубли ключей нельзя тихо потерять при сравнении с JSONB."""
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Повторный ключ JSON")
        result[key] = value
    return result


def _invalid_json_constant(value):
    raise ValueError("Недопустимая константа JSON")


def _cell(value, kind):
    if value is None:
        return ["null"]
    if kind == "json":
        try:
            parsed = json.loads(value, parse_int=Decimal, parse_float=Decimal,
                                object_pairs_hook=_json_object,
                                parse_constant=_invalid_json_constant) if isinstance(value, str) else value
        except ValueError:
            return ["invalid-json", _scalar(value)]
        return ["json", _json_value(parsed)]
    if kind == "datetime":
        timestamp = _timestamp(value)
        if timestamp is not None:
            return ["datetime", timestamp]
    if kind == "date" and isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        try:
            return ["date", date.fromisoformat(value).isoformat()]
        except ValueError:
            pass
    return _scalar(value)


def database_fingerprint(connection):
    """Вернуть JSON-совместимый {algorithm, normalization_version, sha256, tables}.

    tables — словарь ``имя: {rows: int, sha256: str}`` всех пользовательских таблиц
    SQLite или текущей схемы Postgres. В хеш входят имена/логические типы колонок,
    все значения (включая id и часы), повторы строк; порядок хранения не важен.
    Соединение не закрывается. Ошибки чтения/доступности БД не скрываются.
    """
    tables = {}
    with _snapshot(connection) as raw:
        for table, columns in _schema(raw).items():
            # ::text отличает SQL NULL от JSON null и не теряет точность JSONB-чисел.
            names = [f"{_quoted(name)}::text AS {_quoted(name)}"
                     if kind == "json" and not isinstance(raw, sqlite3.Connection) else _quoted(name)
                     for name, kind in columns]
            rows = _query(raw, f"SELECT {', '.join(names)} FROM {_quoted(table)}")
            encoded_rows = sorted(_encoded([_cell(value, kind) for value, (_, kind) in zip(row, columns)])
                                  for row in rows)
            digest = hashlib.sha256(_encoded(columns) + b"\n")
            for row in encoded_rows:
                digest.update(row + b"\n")
            tables[table] = {"rows": len(rows), "sha256": digest.hexdigest()}
    result = {"algorithm": ALGORITHM, "normalization_version": NORMALIZATION_VERSION, "tables": tables}
    return {**result, "sha256": hashlib.sha256(_encoded(result)).hexdigest()}

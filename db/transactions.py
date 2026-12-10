"""Граница матчевой правки: вложенные edit/review не фиксируют часть решения отдельно."""

from contextlib import contextmanager
from functools import wraps

# SQLite удерживает единственного писателя всей базы. На Postgres повторяем эту гарантию
# табличными блокировками, включая справочники и журнал; читателям SELECT они не мешают.
# Полный срез нужен также для согласованной локальной копии перед пересчётом ответа API.
LOCK_TABLES = (
    "corrections", "disciplines", "tournaments", "stages", "series", "tournament_docs",
    "players", "player_aliases", "matches", "match_sides", "side_players", "match_links",
    "standings", "standing_rows", "standing_row_players", "incoming", "publish_requests",
    "wiki_articles", "wiki_revisions",
)


class TransactionAborted(RuntimeError):
    """Вложенная операция потребовала откат: фиксировать внешний пакет уже нельзя."""


class TransactionConnection:
    """Соединение пакета: commit отложен, rollback запрещает фиксацию всего пакета.

    BEGIN существующих review-функций уже выполнен внешним владельцем. Соединение не меняет
    глобальных функций store и не передаётся другим запросам или потокам.
    """

    def __init__(self, connection):
        self.connection = connection
        self.rollback_only = False

    def __getattr__(self, name):
        return getattr(self.connection, name)

    def execute(self, statement, params=()):
        command = " ".join(statement.strip().rstrip(";").upper().split())
        if command in ("BEGIN", "BEGIN IMMEDIATE", "BEGIN TRANSACTION"):
            return self.connection.execute("select 1 where 1 = 0")
        if command in ("COMMIT", "END", "END TRANSACTION"):
            self.commit()
            return self.connection.execute("select 1 where 1 = 0")
        if command == "ROLLBACK":
            self.rollback()
            return self.connection.execute("select 1 where 1 = 0")
        return self.connection.execute(statement, params)

    def commit(self):
        """Фиксация принадлежит только внешнему atomic-контексту."""

    def rollback(self):
        """Даже перехваченная вложенная ошибка делает весь пакет нефиксируемым."""
        self.rollback_only = True

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        if exc_type is not None:
            self.rollback()


@contextmanager
def atomic(con):
    """Блокировка до первого чтения, единственный commit либо полный rollback.

    Самостоятельные edit-функции сохраняют прежний контракт: успех уже записан. Для
    review.BatchConnection commit внешнего владельца остаётся отложенным самим review.
    Повторный вход с соединением пакета не создаёт отдельную транзакцию или savepoint.
    Вложенным функциям нужно передавать именно выданное соединение, не исходный con:
    вызовы commit/rollback на исходном соединении обходят владельца транзакции.
    """
    if isinstance(con, TransactionConnection):
        try:
            yield con
        except BaseException:
            con.rollback()
            raise
        return

    transaction = TransactionConnection(con)
    try:
        if hasattr(con, "_raw"):
            con.execute("LOCK TABLE " + ", ".join(LOCK_TABLES) + " IN SHARE ROW EXCLUSIVE MODE")
        elif not con.in_transaction:
            con.execute("BEGIN IMMEDIATE")
        else:
            # Чужой BEGIN мог быть отложенным: право записи получаем до чтения старых значений.
            con.execute("update corrections set id = id where 0")
        yield transaction
        if transaction.rollback_only:
            raise TransactionAborted("Вложенная операция отменена; весь пакет правки откатан")
        con.commit()
    except BaseException:
        con.rollback()
        raise


def operation(function):
    """Оборачивает всю low-level операцию, включая записи до вызова journal/_write."""
    @wraps(function)
    def wrapped(con, *args, **kwargs):
        with atomic(con) as transaction:
            return function(transaction, *args, **kwargs)
    return wrapped


@contextmanager
def read_snapshot(con):
    """Один согласованный срез для ревизии/preview на новом читающем соединении."""
    try:
        if hasattr(con, "_raw"):
            con.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        else:
            con.execute("BEGIN")
        yield con
    finally:
        con.rollback()

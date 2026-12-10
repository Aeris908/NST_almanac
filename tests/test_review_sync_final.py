"""Независимые различия содержимого при одинаковой схеме и числе строк."""

import sqlite3
from contextlib import closing

import pytest

from db.content_fingerprint import database_fingerprint


@pytest.mark.parametrize("declared,left,right", [("", 1, "1"), ("JSON", "1", '"1"')])
def test_number_and_text_remain_distinct_with_same_schema_and_count(declared, left, right):
    """Число и его текстовое представление не должны получать один отпечаток."""
    with closing(sqlite3.connect(":memory:")) as con:
        con.execute(f"CREATE TABLE facts(value {declared})")
        con.execute("INSERT INTO facts VALUES (?)", (left,))
        before = database_fingerprint(con)
        con.execute("UPDATE facts SET value=?", (right,))
        after = database_fingerprint(con)
    assert before["tables"]["facts"]["rows"] == after["tables"]["facts"]["rows"] == 1
    assert before["sha256"] != after["sha256"]


def test_duplicate_multiplicity_changes_digest_without_changing_count_or_distinct_set():
    """[1,1,2] и [1,2,2] содержат те же разные значения, но разные повторы."""
    with closing(sqlite3.connect(":memory:")) as con:
        con.executescript("CREATE TABLE facts(value INTEGER); INSERT INTO facts VALUES (1),(1),(2);")
        before = database_fingerprint(con)
        before_distinct = con.execute("SELECT DISTINCT value FROM facts ORDER BY value").fetchall()
        con.execute("UPDATE facts SET value=2 WHERE rowid=1")
        after = database_fingerprint(con)
        assert con.execute("SELECT DISTINCT value FROM facts ORDER BY value").fetchall() == before_distinct
    assert before["tables"]["facts"]["rows"] == after["tables"]["facts"]["rows"] == 3
    assert before["sha256"] != after["sha256"]

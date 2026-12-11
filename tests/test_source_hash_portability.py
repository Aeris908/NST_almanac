"""Provenance допускает LF/CRLF, но обнаруживает изменение содержимого исходника."""

import hashlib

import pytest
import test_review_statistics_final as provenance

LF_SOURCE = b"value = 1\n# source\n"
EXPECTED = hashlib.sha256(LF_SOURCE).hexdigest()


@pytest.mark.parametrize(
    "source",
    [LF_SOURCE, b"value = 1\r\n# source\r\n", b"value = 1\r\n# source\n"],
    ids=["lf", "crlf", "mixed"],
)
def test_source_hash_preserves_content_across_line_endings(source):
    """Одинаковое содержимое сохраняет SHA, замена одного символа меняет его."""
    assert provenance._source_digest(source) == EXPECTED
    assert provenance._source_digest(source.replace(b"1", b"2", 1)) != EXPECTED


@pytest.mark.parametrize(
    "source",
    [
        b"value = 1 \n# source\n",
        b"value = 1\n# source",
        b"\xef\xbb\xbfvalue = 1\n# source\n",
        b"value = 1\r# source\n",
    ],
    ids=["space", "missing-final-lf", "utf8-bom", "bare-cr"],
)
def test_source_hash_keeps_non_crlf_bytes_significant(source):
    """Пробелы, завершающий LF, BOM и одиночный CR не нормализуются."""
    assert provenance._source_digest(source) != EXPECTED

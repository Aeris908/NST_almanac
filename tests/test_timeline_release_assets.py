"""Релиз обязан содержать открываемые из хронологии дополнительные страницы."""

import hashlib

import pytest

from portal.release import check_chunk_references


def test_year_pages_must_exist_and_match_name(tmp_path):
    root = tmp_path
    data = root / 'site-data'
    data.mkdir()
    body = '<h1>2014</h1>'.encode()
    digest = hashlib.sha256(body).hexdigest()[:20]
    path = data / f'timeline-2014-{digest}.html'
    (root / 'timeline.html').write_text(f'<a href="site-data/{path.name}#tournament-1">Протокол</a>')
    with pytest.raises(ValueError, match='обязательный чанк'):
        check_chunk_references(root)
    path.write_bytes(body)
    check_chunk_references(root)
    path.write_text('Другое содержимое')
    with pytest.raises(ValueError, match='SHA-256'):
        check_chunk_references(root)

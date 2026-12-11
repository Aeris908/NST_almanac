"""Постоянные ссылки каталога подтверждает полный индекс той же тестовой БД."""

import hashlib
import json
import shutil
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path
from urllib.parse import quote

import pytest

from db import store
from portal import player_pages, players_dataset

ROOT = Path(__file__).resolve().parents[1]
VALID_SLUGS = ("alpha", "Игрок", "Player", "UPPER", "player_name", "球員", "é")
UNAVAILABLE_SLUGS = (
    "CON", "con", "COM¹", "../escape", "a/b", "a\\b", "a.html", "", "e\u0301",
    "a" * 251, "duel", "DUEL", "straße", "STRASSE", "Кирпич", "кирпич",
)


def create_catalog(path, slugs):
    """Новая маленькая БД по канонической схеме; ники намеренно отличаются от slug."""
    with closing(sqlite3.connect(path)) as con:
        con.executescript((ROOT / "db/schema.sql").read_text(encoding="utf-8"))
        con.execute("insert into disciplines(slug,name) values ('soccer','Футбол')")
        con.executemany("insert into players(slug,nick) values (?,?)", [
            (slug, f'Игрок {index} / #? & "ник"') for index, slug in enumerate(slugs)
        ])
        con.commit()
    return path


@pytest.fixture
def links_db(tmp_path, monkeypatch):
    """Индекс, запросы каталога и алиасы настоящие; футбольному payload здесь нечего считать."""
    monkeypatch.setattr(players_dataset, "compose_payload", lambda _: {"profiles": []})
    return create_catalog(tmp_path / "ссылки.db", (*VALID_SLUGS, *UNAVAILABLE_SLUGS))


def test_dataset_передаёт_полный_канонический_индекс_без_изменения_базы(links_db):
    before = hashlib.sha256(links_db.read_bytes()).hexdigest()
    expected = {slug: f"player/{quote(slug, safe='')}.html" for slug in VALID_SLUGS}
    expected.update(dict.fromkeys(UNAVAILABLE_SLUGS))
    assert player_pages.player_page_index(links_db) == expected

    data = players_dataset.build_players_dataset(links_db)
    assert {player["slug"]: player["page_url"] for player in data["players"]} == expected
    assert all(player["nick"] != player["slug"] for player in data["players"])
    assert hashlib.sha256(links_db.read_bytes()).hexdigest() == before


def test_явный_db_path_сохраняется_при_чередовании_баз(tmp_path, monkeypatch):
    first = create_catalog(tmp_path / "первый.db", ("case", "CASE"))
    second = create_catalog(tmp_path / "второй.db", ("case", "Игрок"))
    monkeypatch.setattr(store, "DB_PATH", first)
    monkeypatch.setattr(players_dataset, "DB_PATH", first)
    monkeypatch.setattr(players_dataset, "compose_payload", lambda _: {"profiles": []})
    original = player_pages.load_player_pages
    paths = []

    def tracked(path):
        paths.append(Path(path))
        return original(path)

    monkeypatch.setattr(player_pages, "load_player_pages", tracked)
    for path, expected in (
        (second, {"case": "player/case.html", "Игрок": "player/%D0%98%D0%B3%D1%80%D0%BE%D0%BA.html"}),
        (first, {"case": None, "CASE": None}),
        (second, {"case": "player/case.html", "Игрок": "player/%D0%98%D0%B3%D1%80%D0%BE%D0%BA.html"}),
    ):
        data = players_dataset.build_players_dataset(path)
        assert {player["slug"]: player["page_url"] for player in data["players"]} == expected
    assert paths == [second, first, second]


def test_dataset_из_свежих_носителей_согласован_с_генератором(source_db):
    """Полная настоящая футбольная сборка читает только fixture, созданную runner в этом прогоне."""
    before = hashlib.sha256(source_db.read_bytes()).hexdigest()
    expected = player_pages.player_page_index(source_db)
    data = players_dataset.build_players_dataset(source_db)
    assert data["players"] and any(expected.values())
    assert {player["slug"]: player["page_url"] for player in data["players"]} == expected
    assert hashlib.sha256(source_db.read_bytes()).hexdigest() == before


@pytest.mark.parametrize("group", ["dataset", "legacy", "untrusted"])
def test_клиент_рендерит_подтверждённые_ссылки_и_сохраняет_hash(links_db, group):
    """Настоящий players.js выполняется в DOM с результатом настоящего dataset."""
    node = shutil.which("node")
    if not node:
        pytest.skip("для DOM-проверки каталога нужен Node.js")
    payload = {
        "data": players_dataset.build_players_dataset(links_db),
        "expected": player_pages.player_page_index(links_db),
    }
    result = subprocess.run(
        [node, "tests/player_profile_links.cjs", group], cwd=ROOT,
        input=json.dumps(payload, ensure_ascii=False),
        capture_output=True, text=True, encoding="utf-8", check=False, timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr

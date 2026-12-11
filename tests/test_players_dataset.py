"""Каталог игроков всех дисциплин — чистый архив: демо и дубли не считаются.

`portal/players_dataset.py` собирает карьеру игрока по всем дисциплинам прямо из базы.
Проверки идут по свойствам собранного каталога и по чистым хелперам исхода/фазы, а не по
номерам строк: их пересоздаёт каждая сборка. Демо-записи (#92) исключены решением владельца —
каталог показывает архив, а не синтетические встречи; дубли (`duplicate_of`) не удваивают счёт.
Исход стороны берётся из `outcome`/статуса базы, а не из подстроки в подписи.
"""

import hashlib
import json
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from portal.players_dataset import build_players_dataset, get_match_result

ROOT = Path(__file__).resolve().parents[1]

CANONICAL_MATCHES = """
select count(distinct m.id) from matches m
join tournaments t on t.id = m.tournament_id
join disciplines d on d.id = t.discipline_id
join match_sides ms on ms.match_id = m.id
join side_players sp on sp.side_id = ms.id
join players p on p.id = sp.player_id
where m.status in ('played', 'technical') and m.hidden_by is null
  and m.duplicate_of is null and m.source <> 'demo'
"""


@pytest.fixture(scope="module")
def catalog_db(tmp_path_factory, source_db):
    target = tmp_path_factory.mktemp("players_catalog") / "nst.db"
    shutil.copy(source_db, target)
    return target


@pytest.fixture(scope="module")
def dataset(catalog_db):
    return build_players_dataset(catalog_db)


@pytest.fixture(scope="module")
def catalog_ids(dataset):
    return {m["id"] for p in dataset["players"] for m in p["matches"]}


def test_каталог_имеет_форму_справочника(dataset):
    """Ответ — справочник: сводка, дисциплины и карточки с карьерой, турнирами и историей."""
    assert set(dataset) == {"stats", "disciplines", "players"}
    assert dataset["players"], "каталог пуст — проверка ничего не сторожит"
    for card in dataset["players"]:
        assert {"nick", "career", "disciplines", "tournaments", "matches", "top_rivals"} <= set(card)
        assert {"matches", "wins", "draws", "losses", "goals_for", "goals_against"} <= set(card["career"])


def test_демо_встречи_не_попадают_в_каталог(catalog_db, catalog_ids):
    """Демо-посев (#92) — синтетика для редактора, не архив: ни одна его игра не в карьере."""
    con = sqlite3.connect(str(catalog_db))
    demo = {r[0] for r in con.execute("select id from matches where source = 'demo'")}
    con.close()
    assert demo, "в базе нет демо-строк — проверка ничего не сторожит"
    assert not (catalog_ids & demo), f"демо-игры в каталоге: {sorted(catalog_ids & demo)}"


def test_дубли_не_удваивают_счёт(catalog_db, catalog_ids):
    """Помеченная дублем строка — не вторая игра: каноническая остаётся, копия не считается."""
    con = sqlite3.connect(str(catalog_db))
    dup = {r[0] for r in con.execute("select id from matches where duplicate_of is not null")}
    con.close()
    assert dup, "в базе нет дублей — проверка ничего не сторожит"
    assert not (catalog_ids & dup), f"дубли в каталоге: {sorted(catalog_ids & dup)[:8]}"


def test_всего_матчей_равно_канонической_выборке_базы(dataset, catalog_db):
    """Сводка считает состоявшиеся результаты: без расписания, void, скрытых, дублей и демо."""
    con = sqlite3.connect(str(catalog_db))
    expected = con.execute(CANONICAL_MATCHES).fetchone()[0]
    con.close()
    assert dataset["stats"]["total_matches"] == expected


def test_активные_игроки_идут_первыми(dataset):
    """Порядок витрины: сначала активные, затем Зал славы, затем ветераны."""
    flags = [(p["is_active"], p["is_hall_of_famer"]) for p in dataset["players"]]
    assert flags == sorted(flags, reverse=True)


def test_career_сходится_с_историей(dataset):
    """Победы/ничьи/поражения карьеры считаются по той же истории, что лежит в карточке."""
    for card in dataset["players"]:
        history = card["matches"]
        career = card["career"]
        assert career["matches"] == len(history)
        assert career["wins"] == sum(1 for m in history if m["res_type"] == "win")
        assert career["draws"] == sum(1 for m in history if m["res_type"] == "draw")
        assert career["losses"] == sum(1 for m in history if m["res_type"] == "loss")


def test_исход_при_равном_счёте_решает_outcome():
    """Нога 4:4 с outcome win — победа по буллитам (#88), а не ничья по голам."""
    assert get_match_result(4, 4, "win") == ("ПОБЕДА", "win")
    assert get_match_result(4, 4, "loss") == ("ПОРАЖЕНИЕ", "loss")
    assert get_match_result(4, 4, "draw") == ("НИЧЬЯ", "draw")


def test_исход_без_outcome_берётся_из_счёта():
    """Нет исхода сторон — победителя говорит счёт; равный счёт без исхода — ничья."""
    assert get_match_result(5, 3) == ("ПОБЕДА", "win")
    assert get_match_result(2, 3) == ("ПОРАЖЕНИЕ", "loss")
    assert get_match_result(3, 3) == ("НИЧЬЯ", "draw")


def test_технический_результат_по_статусу_строки():
    """Статус technical даёт подпись ТП поверх исхода стороны."""
    assert get_match_result(5, 3, "win", "technical") == ("ТП (ПОБЕДА)", "win")
    assert get_match_result(1, 5, "loss", "technical") == ("ТП (ПОРАЖЕНИЕ)", "loss")


def test_технический_результат_не_выдумывается_из_подстроки():
    """Четвёртый аргумент — статус строки, а не подпись: «тп» не есть статус technical.

    Технический результат определяется точным статусом базы, а не поиском букв «тп»/«тех»
    в тексте: иначе обычная победа с заметкой, содержащей эти буквы, стала бы technical.
    """
    assert get_match_result(5, 3, "win", "тп") == ("ПОБЕДА", "win")


def test_без_данных_исход_не_определён():
    """Ни исхода, ни счёта — сторона без результата, а не выдуманная ничья."""
    assert get_match_result(None, None) == ("—", "none")


def test_флаги_периода_из_фазы():
    """ОТ и буллиты — из фазы матча, а не из поиска «pk»/«буллит» в подписи."""
    from portal.players_dataset import period_flags

    assert period_flags("penalties") == (False, True)
    assert period_flags("overtime") == (True, False)
    assert period_flags("overtime_penalties") == (True, True)
    assert period_flags("regular") == (False, False)
    assert period_flags(None) == (False, False)


def isolated_catalog(tmp_path, monkeypatch, *, status="played", source="special_data",
                     scores=(4, 2), outcomes=("win", "loss"), series=None,
                     title="Проверочный турнир", note="4:2", document=True, teams=False):
    """Один вымышленный результат, без реальных источников и футбольной сборки."""
    from portal import players_dataset

    monkeypatch.setattr(players_dataset, "compose_payload", lambda _: {"profiles": []})
    path = tmp_path / "каталог.db"
    with closing(sqlite3.connect(path)) as con:
        con.executescript((ROOT / "db/schema.sql").read_text(encoding="utf-8"))
        con.execute("insert into disciplines(id,slug,name) values (1,'soccer','Футбол')")
        con.execute("insert into tournaments(id,discipline_id,season,kind,name) values (1,1,'Season 9','special',?)", (title,))
        con.execute("insert into stages(id,tournament_id,name,order_index) values (1,1,'Финал',0)")
        if document:
            con.execute("insert into tournament_docs(id,kind,doc_key,title,payload,match_field,match_keys) "
                        "values (1,'special','test',?,?,'matches',?)",
                        (title, json.dumps({"id": "test", "title": title, "matches": []}),
                         json.dumps(["p1", "p2", "score"])))
        con.execute("insert into matches(id,tournament_id,stage_id,row_set,status,phase,source,source_ref,"
                    "series_detail,doc_id,note) values (1,1,1,'special',?,'regular',?,'test:1',?,?,?)",
                    (status, source, series, 1 if document else None, note))
        for index, names in enumerate((("A", "C"), ("B", "D")) if teams else (("A",), ("B",))):
            side = index + 1
            con.execute("insert into match_sides(id,match_id,side_index,score,outcome,label) values (?,1,?,?,?,?)",
                        (side, index, scores[index], outcomes[index], " & ".join(names)))
            for seat, name in enumerate(names):
                pid = con.execute("insert into players(slug,nick) values (?,?)", (name.lower(), name)).lastrowid
                con.execute("insert into side_players(side_id,player_id,seat_index) values (?,?,?)", (side, pid, seat))
        con.commit()
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    result = build_players_dataset(path)
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before
    return result


@pytest.mark.parametrize("fields", [
    {"status": "technical", "scores": (5, 0), "outcomes": ("win", "none")},
    {"source": "cup_tables", "scores": (3, 0)},
    {"series": "4:2, 1:2, 3:0", "scores": (2, 1)},
    {"title": "Контрольный турнир пенальти", "scores": (7, 6)},
    {"note": "Победа A", "scores": (1, 0)},
    {"scores": (None, 2)},
])
def test_non_goal_units_are_excluded_from_all_three_catalog_totals(tmp_path, monkeypatch, fields):
    """Один и тот же фильтр голов применяется к карьере, дисциплине и турниру обеих сторон."""
    result = isolated_catalog(tmp_path, monkeypatch, **fields)
    for card in result["players"]:
        assert card["career"]["matches"] == 1
        for total in (card["career"], card["disciplines"][0], card["tournaments"][0]):
            assert (total["goals_for"], total["goals_against"]) == (0, 0)
        assert not card["matches"][0]["has_goal_score"]


@pytest.mark.parametrize("scores", [(0, 0), (None, None)])
def test_both_technical_none_sides_lose_without_goals(tmp_path, monkeypatch, scores):
    """ТП обеим сторонам — два формальных поражения, не две ничьи."""
    result = isolated_catalog(tmp_path, monkeypatch, status="technical", scores=scores,
                              outcomes=("none", "none"))
    for card in result["players"]:
        for total in (card["career"], card["disciplines"][0], card["tournaments"][0]):
            assert (total["matches"], total["wins"], total["draws"], total["losses"]) == (1, 0, 0, 1)
            assert total["goals_for"] == total["goals_against"] == 0


def test_schedule_is_not_a_result_in_any_catalog_aggregate(tmp_path, monkeypatch):
    """Даже заполненный плановый счёт не попадает в карьеру и её знаменатель."""
    result = isolated_catalog(tmp_path, monkeypatch, status="scheduled")
    assert result["stats"]["total_matches"] == 0
    for card in result["players"]:
        assert card["career"]["matches"] == card["career"]["wins"] == 0
        assert not card["matches"] and not card["disciplines"] and not card["tournaments"]


def test_team_goal_score_is_counted_once_per_participant_not_split(tmp_path, monkeypatch):
    """Командная карьера хранит участие в счёте стороны, не долю личных голов."""
    result = isolated_catalog(tmp_path, monkeypatch, teams=True)
    for card in result["players"]:
        expected = (4, 2) if card["nick"] in ("A", "C") else (2, 4)
        for total in (card["career"], card["disciplines"][0], card["tournaments"][0]):
            assert (total["goals_for"], total["goals_against"]) == expected
        assert card["matches"][0]["has_goal_score"]


def test_plain_match_note_does_not_cancel_actual_goal_score(tmp_path, monkeypatch):
    """Вне документа note — комментарий, не нечисловая ячейка счёта."""
    result = isolated_catalog(tmp_path, monkeypatch, document=False, note="Победа после камбэка")
    card = next(card for card in result["players"] if card["nick"] == "A")
    for total in (card["career"], card["disciplines"][0], card["tournaments"][0]):
        assert (total["goals_for"], total["goals_against"]) == (4, 2)


@pytest.mark.parametrize("note,expected", [
    ("победа A", (1, 0, 0)), ("победа B", (0, 0, 1)),
    ("победа Неизвестного", (0, 0, 0)),
])
def test_source_text_does_not_become_a_service_draw_in_catalog(tmp_path, monkeypatch, note, expected):
    """Текстовый исход имеет одинаковую семантику в карьере, дисциплине и турнире."""
    result = isolated_catalog(tmp_path, monkeypatch, note=note, scores=(0, 0), outcomes=("draw", "draw"))
    card = next(card for card in result["players"] if card["nick"] == "A")
    for total in (card["career"], card["disciplines"][0], card["tournaments"][0]):
        assert (total["wins"], total["draws"], total["losses"]) == expected
        assert total["goals_for"] == total["goals_against"] == 0


def test_text_winner_uses_only_existing_aliases_and_never_substrings():
    """Tymoschuk — штатный алиас Bubnov; частичное совпадение A/AA не доказательство."""
    from portal.player_records import text_outcomes

    assert text_outcomes("победа Tymoschuk", ["Bubnov", "Other"]) == ["win", "loss"]
    assert text_outcomes("победа A", ["AA", "B"]) == ["none", "none"]

"""Охваты футбольной статистики. Отбор и формулу Elo этот модуль не меняет."""

from collections import defaultdict
from math import isfinite
from numbers import Real

from portal.names import match_sort_key

SCOPE_RULES = {
    "career": "Карьера: сезоны, Кубки лиг, спецтурниры и командные встречи. Одна сводка серии — один результат, не голы. В 2×2 каждому участнику записан счёт стороны, не личные голы. Технические исходы входят в результаты и процент побед, но не в голы и игры на ноль.",
    "goals": "Голы и игры на ноль: только сыгранные встречи с подтверждённым счётом голов, без технических результатов, сводок серий и отдельных турниров пенальти. Нулевая ничья тоже является игрой на ноль; сухая победа — отдельная метрика.",
    "season": "Лидеры чемпионатов: только category=season, без Кубков лиг, спецтурниров и командников; технические результаты исключены. «Сухая стена» считает только победы на ноль, а не нулевые ничьи.",
    "profile_h2h": "Соперники профиля: вся сыгранная история, включая кубки, серии и команды, без технических исходов. Пара соперников остаётся одной стороной, не разбивается на личные дуэли. Криптонит/клиент — от трёх результатов с этой стороной.",
    "h2h": "Калькулятор H2H: одиночные встречи из сезонов (включая Кубки лиг) и спецтурниров, без командных сторон. Технические исходы входят в баланс результатов; голы и среднее — только по сыгранным матчам со счётом голов, без серий и отдельных турниров пенальти.",
    "master": "Мастер-таблица и рекорды: каноническая история рейтинга 1×1, а не вся карьера. Серия даёт один результат, но не голы и не игру на ноль. Сухие матчи включают 0:0. Редакционные титулы и описания соперничеств не являются пересчётом медалей.",
    "medals": "Медали: только известные подиумы чемпионатов и победители Кубков лиг. Неизвестный подиум не означает отсутствие наград; спецтурниры и команды не входят. «Финалы» — известные первое/второе места чемпионатов, без кубковых финалов.",
    "rating": "Elo v2: отдельная каноническая история db/rating_history.py. Её отбор, порядок и формула здесь не меняются; число результатов не обязано совпадать с карьерой или H2H.",
    "showcase": "Сезонная витрина: архивные строки каталога и Кубков лиг, включая технические исходы и сводки серий. Число строк — не число сыгранных матчей; голы и среднее считаются только по подтверждённым сыгранным матчам со счётом голов.",
    "headline": "Шапка архива: сезонная витрина, спецтурниры и опубликованные playoff_matches командников. Это число архивных строк, включая строки без числового счёта. Голы — только подтверждённый счёт голов; командные голы здесь считаются один раз на матч, а не по каждому участнику.",
}


def is_technical(match):
    """Технический исход определяется флагами/статусом, не счётом 5:0."""
    return bool(match.get("is_technical") or match.get("is_forfeit") or match.get("status") == "technical")


def is_result(match):
    """Отсутствующий статус — старый контракт сыгранного архивного результата."""
    return match.get("status", "played") in ("played", "technical") and not match.get("hidden_by")


_NO_SCORE_TEXT = object()


def score_facts(source, series_detail, scores, *, text=_NO_SCORE_TEXT, title=""):
    """Единицы счёта из явных фактов: сводка серии, голы или неизвестные числа.

    Текст проверяется только у документов, где note является ячейкой счёта.
    Произвольная заметка обычного матча не отменяет его числовые голы.
    """
    from portal.player_records import parse_scores

    is_series = source == "cup_tables" or bool(series_detail)
    kind = "series" if is_series else "goals"
    if any(value is None for value in scores) or (text is not _NO_SCORE_TEXT and parse_scores(text) is None):
        kind = "unknown"
    if "пенальт" in title.lower():
        kind = "penalties"
    return {"is_series": is_series, "score_kind": kind}


def has_goal_score(match):
    """Счёт голов, а не технический счёт, победы в серии или отдельные пенальти."""
    if not is_result(match) or is_technical(match) or match.get("is_series"):
        return False
    if match.get("score_kind") in ("series", "penalties", "unknown") or match.get("category") == "penalty":
        return False
    scores = (match.get("score_for"), match.get("score_against")) if "score_for" in match else (match.get("s1"), match.get("s2"))
    return all(isinstance(value, Real) and not isinstance(value, bool) and isfinite(value) and value >= 0 for value in scores)


def clean_sheet(match, *, winning_only=False):
    """Игра на ноль; для сезонной «Сухой стены» дополнительно нужна победа."""
    return has_goal_score(match) and match.get("score_against") == 0 and (not winning_only or match.get("result") == "ПОБЕДА")


def history_rivalries(matches, minimum=3):
    """Криптонит/клиент на том же охвате, что список соперников профиля."""
    opponents = defaultdict(lambda: {"w": 0, "l": 0, "tot": 0})
    for match in matches:
        if not is_result(match) or is_technical(match) or not match.get("opponent"):
            continue
        row = opponents[match["opponent"]]
        row["tot"] += 1
        row["w"] += match.get("result") == "ПОБЕДА"
        row["l"] += match.get("result") == "ПОРАЖЕНИЕ"
    eligible = [(name, row) for name, row in opponents.items() if row["tot"] >= minimum]
    if not eligible:
        return None, None

    def key(item):
        return item[1]["w"] / item[1]["tot"], item[1]["tot"]

    def result(item):
        name, row = item
        return {"name": name, **row, "wr": round(row["w"] / row["tot"] * 100, 1)}

    worst = min(eligible, key=lambda item: (key(item)[0], -key(item)[1]))
    return result(worst), result(max(eligible, key=key))


def _facts_query(sql):
    """Дополняет существующий SELECT фактами, сохраняя его WHERE и порядок строк."""
    return sql.replace("select ", "select m.id as statistics_id, m.status as statistics_status, "
                       "m.phase as statistics_phase, "
                       "m.source as statistics_source, m.source_ref as statistics_ref, "
                       "m.series_detail as statistics_series, sa.outcome as statistics_a, "
                       "sb.outcome as statistics_b, sa.score as statistics_score_a, "
                       "sb.score as statistics_score_b, ", 1)


def _attach_facts(rows, records, expected):
    """Это тот же SELECT читателя, не поиск дубля по паре/счёту; несовпадение — ошибка."""
    from db.fields import flags_of
    from portal.player_records import text_outcomes

    if len(rows) != len(records):
        raise ValueError("Статистика: проекция читателя изменилась во время чтения")
    for row, record in zip(rows, records):
        if any(row.get(key) != value for key, value in expected(record).items()):
            raise ValueError("Статистика: строка не соответствует проекции читателя")
        row.update(match_id=record["statistics_id"], status=record["statistics_status"],
                    source_ref=record["statistics_ref"])
        row["phase"] = record["statistics_phase"]
        row["ot"], row["pk"] = flags_of(row["phase"])
        row["is_technical"] = record["statistics_status"] == "technical"
        scores = record["statistics_score_a"], record["statistics_score_b"]
        row.update(score_facts(record["statistics_source"], record["statistics_series"], scores,
                               **({"text": row["score"]} if "score" in row else {})))
        if "score" in row:
            # «Победа A»/«счёт ног не опубликован» — исход, но не подтверждённые голы.
            # Импортёр мог записать для такой строки служебные 0:0 или 1:0.
            row["s1"], row["s2"] = scores
        row["outcome"] = [record["statistics_a"], record["statistics_b"]]
        names = (row.get("p1") or row.get("t1") or "", row.get("p2") or row.get("t2") or "")
        if row["is_technical"]:
            row["technical_loser"] = next((name for name, outcome in zip(names, row["outcome"]) if outcome in ("none", "loss")), None)
        elif "score" in row and (outcomes := text_outcomes(row["score"], names, row["outcome"])) is not None:
            row["outcome"] = outcomes
            row["note"] = row["score"]


def attach_database_facts(db_path, catalog, cups, data):
    """Возвращает потерянные проекцией статусы/идентичности без записи в БД.

    Читатели db.catalog/db.docs оставлены совместимыми для остальных потребителей.
    Каждый запрос имеет ровно прежние JOIN/WHERE/ORDER BY, а перед переносом фактов
    проверяется исходная проекция. Никаких склеек или исключений по счёту здесь нет.
    """
    import sqlite3

    from db import catalog as reader
    from db import docs, store

    con = store.connect(db_path)
    con.row_factory = sqlite3.Row
    try:
        records = con.execute(_facts_query(reader.BASE_SQL)).fetchall()
        _attach_facts(catalog, records, lambda row: {
            **{key: row[key] for key in ("season", "league", "tour", "stage", "p1", "p2", "s1", "s2")},
            "source": reader.raw_source(row["source"], row["source_locator"]),
        })
        records = con.execute(_facts_query(reader.CUP_SQL)).fetchall()
        _attach_facts(cups, records, lambda row: {key: row[key] for key in ("season", "league", "tour", "p1", "p2", "s1", "s2")})
        for kind, tournaments in (("special", data.special_tournaments), ("team", data.team_tournaments)):
            document_rows = con.execute(docs.DOCS_SQL, (kind,)).fetchall()
            documents = {row["doc_key"]: row for row in document_rows}
            for tournament in tournaments:
                document = documents[tournament["id"]]
                field = document["match_field"]
                if field not in tournament:
                    continue
                keys = store.parse_json(document["match_keys"], default=[])
                records = con.execute(_facts_query(docs.DOC_MATCHES_SQL.format(live="", manual="")), (document["id"],)).fetchall()
                _attach_facts(tournament[field], records, lambda row, keys=keys: {key: docs.row_value(row, key) for key in keys})
                for match in tournament[field]:
                    if "пенальт" in tournament.get("title", "").lower():
                        match["score_kind"] = "penalties"
    finally:
        con.close()


def build_player_records(data, combined_matches):
    """Существующий разбор истории, но факты строки не теряются при развороте сторон."""
    from portal import player_records as reader

    histories = defaultdict(list)
    addon = defaultdict(lambda: {"reg_w": 0, "ot_w": 0, "pk_w": 0, "reg_l": 0, "ot_l": 0, "pk_l": 0, "draws": 0})

    def append(match, populate):
        if not is_result(match):
            return
        rows = defaultdict(list)
        populate(rows)
        side_keys = ("t1", "t2") if "t1" in match else ("p1", "p2")
        names = [match.get(key) or "" for key in side_keys]
        source_outcomes = None if is_technical(match) else reader.text_outcomes(match.get("score"), names, match.get("outcome") or [])
        for name, history in rows.items():
            for row in history:
                for field in ("match_id", "source_ref", "status", "phase", "is_series", "score_kind", "is_technical"):
                    if field in match:
                        row[field] = match[field]
                # У парного матча исход общий для всех участников стороны.
                sides = [reader.parse_pair(side) for side in names]
                index = next((i for i, members in enumerate(sides) if name in members), None)
                outcomes = source_outcomes if source_outcomes is not None else match.get("outcome")
                if index is not None and outcomes:
                    outcome = outcomes[index]
                    if is_technical(match):
                        row["result"] = "ТП (ПОБЕДА)" if outcome == "win" else "ТП (ПОРАЖЕНИЕ)" if outcome in ("loss", "none") else "НЕИЗВЕСТНО"
                    elif outcome in reader.RESULT_BY_OUTCOME and not (
                        outcome == "draw" and row.get("pk") and row["result"] in ("ПОБЕДА", "ПОРАЖЕНИЕ")
                    ):
                        row["result"] = reader.RESULT_BY_OUTCOME[outcome]
                    elif source_outcomes is not None:
                        row["result"] = "НЕИЗВЕСТНО"
                if source_outcomes is not None:
                    row["note"] = match["score"]
                histories[name].append(row)

    for match in combined_matches:
        append(match, lambda rows, match=match: reader.add_season_records(rows, addon, match))

    for index, tournament in enumerate(data.special_tournaments):
        for match in tournament.get("matches", []):
            append(match, lambda rows, index=index, tournament=tournament, match=match:
                   reader.add_special_records(rows, index, {**tournament, "matches": [match]}, data.vk_sources_lookup))
    for index, tournament in enumerate(data.team_tournaments):
        for match in tournament.get("matches") or tournament.get("playoff_matches") or []:
            append(match, lambda rows, index=index, tournament=tournament, match=match:
                   reader.add_team_records(rows, index, {**tournament, "matches": [match]}))
    for history in histories.values():
        history.sort(key=match_sort_key)
    return histories, addon


def apply_public_statistics(payload):
    """Охват витрины и известные награды; карьера и сезонные лидеры не смешиваются."""
    seasonal = [match for season in payload["seasons"] for match in season.get("matches", [])]
    scored = [match for match in seasonal if has_goal_score(match)]
    goals = sum(match["s1"] + match["s2"] for match in scored)
    payload["metadata"].update(total_goals_recorded=goals, scored_matches=len(scored),
                               avg_goals_per_match=round(goals / len(scored), 2) if scored else 0.0)
    from portal.player_records import parse_scores

    # Охват старого headline_stats сохраняется: team.playoff_matches, не вся история 2×2.
    headline_rows = [*seasonal, *payload["special_matches"]]
    for tournament in payload["team_tournaments"]:
        for match in tournament.get("playoff_matches") or []:
            if "s1" in match and "s2" in match:
                headline_rows.append(match)
            elif (scores := parse_scores(match.get("score"))) is not None:
                headline_rows.append({**match, "s1": scores[0], "s2": scores[1]})
    payload["headline"]["goals"] = sum(match["s1"] + match["s2"] for match in headline_rows if has_goal_score(match))
    payload["statistics_policy"] = {"version": 1, "scopes": dict(SCOPE_RULES)}
    apply_known_achievements(payload)


def apply_known_achievements(payload):
    """Числа наград — известные подиумы, а не именные fallback или догадка по счёту."""
    from portal.league_analytics import NO_MEDALS, count_medals
    from portal.names import norm_medalist_name

    seasons = []
    unknown = []
    conflicts = []
    for season in payload["seasons"]:
        facts = dict(season)
        podium = season.get("podium") or {}
        if "cup_winner" in podium:
            declared = norm_medalist_name(season.get("cup_winner"))
            bracket = norm_medalist_name(podium["cup_winner"])
            if declared and bracket and declared != bracket:
                facts["cup_winner"] = None
                conflicts.append({"season": season.get("name"), "recap": declared, "cup_podium": bracket})
                unknown.append(f"{season.get('name')}: конфликт победителя Кубка лиг — recap: {declared}; кубковый подиум: {bracket}")
            else:
                facts["cup_winner"] = podium["cup_winner"]
        seasons.append(facts)
        for field, label in (("champion", "чемпион"), ("runner_up", "второе место"),
                             ("third_place", "третье место"), ("cup_winner", "победитель Кубка лиг")):
            if not facts.get(field):
                unknown.append(f"{facts.get('title') or facts.get('name')}: {label}")

    medals = count_medals(seasons)
    for profile in payload["profiles"]:
        name = profile["player"]
        profile["medals"] = medals.get(name, {**NO_MEDALS, "titles": []})
        profile["achievements_scope"] = "known_podiums"
        profile["premier_titles"] = sum(name in [norm_medalist_name(part) for part in str(season.get("champion") or "").split("/")] for season in seasons)
        profile["cup_titles"] = sum(name == norm_medalist_name(season.get("cup_winner")) for season in seasons)
        profile["major_finals"] = profile["medals"]["finals"]
        # Подиумов младших дивизионов в этих фактах нет. Неизвестно, не ноль.
        profile["minor_titles"] = None
    payload["medal_leaders"] = sorted(
        [profile for profile in payload["profiles"] if any(profile["medals"][key] for key in ("gold", "silver", "bronze"))],
        key=lambda profile: tuple(profile["medals"][key] for key in ("gold", "silver", "bronze", "finals")), reverse=True,
    )
    payload["statistics_policy"]["unknown_podiums"] = unknown
    payload["statistics_policy"]["achievement_conflicts"] = conflicts

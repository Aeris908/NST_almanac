"""Идемпотентный импорт нормализованного ACME-баскетбольного носителя."""

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from db import store
from db.build_db import stage_order
from db.review_queue import upsert
from portal.acme_archive import effective_scores
from portal.names import clean_alias

ROOT = Path(__file__).resolve().parent.parent
CARRIER = ROOT / "data" / "acme_basketball.json"
SOURCE = "acme_basketball"
BATCH = "acme_basketball_2026-11-29"
RESULT_KEYS = ("new", "matched", "changed", "skipped", "duplicates", "ambiguous", "standings", "review")


def _fold(text):
    return store.fold(clean_alias(text))


def _player_index(con):
    people = {}
    for row in con.execute("select id,nick from players"):
        people.setdefault(_fold(row[1]), set()).add(row[0])
    for row in con.execute("select alias,player_id from player_aliases"):
        people.setdefault(_fold(row[0]), set()).add(row[1])
    return {name: next(iter(ids)) for name, ids in people.items() if len(ids) == 1}


def _queue(con, ref, payload, verdict="conflict", match_id=None):
    upsert(con, BATCH, SOURCE, ref, payload, verdict, match_id)


def _unknown(con, name, game, people, result):
    key = f"unknown-player:{_fold(name)}"
    if key not in result["_unknown"]:
        _queue(con, key, {"задача": "Связать ник с существующим игроком или завести отдельную карточку",
                          "ник": name, "источник": game.get("source_locator"),
                          "ссылки": [url for _, url in game.get("links", [])],
                          "как_выглядит": game.get("source_text")})
        result["_unknown"].add(key)
        result["review"] += 1


def _resolve_sides(con, game, people, result):
    resolved, labels = [], []
    for side in game["sides"]:
        ids, label = [], []
        for name in side:
            label.append(name)
            player_id = people.get(_fold(name))
            if player_id is None:
                _unknown(con, name, game, people, result)
            else:
                ids.append(player_id)
        if len(ids) != len(set(ids)):
            return None
        resolved.append(ids)
        labels.append(" & ".join(label))
    if all(resolved) and resolved[0] == resolved[1]:
        return None
    return resolved, labels


def _ensure_tournament(con, game):
    row = con.execute("select id from tournaments where discipline_id=2 and season=? and kind=? and name=?",
                      (game["season"], game["kind"], game["tournament"])).fetchone()
    if row:
        return row[0]
    con.execute("insert into tournaments(discipline_id,season,kind,name) values (2,?,?,?)",
                (game["season"], game["kind"], game["tournament"]))
    return con.execute("select id from tournaments where discipline_id=2 and season=? and kind=? and name=?",
                       (game["season"], game["kind"], game["tournament"])).fetchone()[0]


def _ensure_stage(con, tournament_id, name):
    row = con.execute("select id from stages where tournament_id=? and name=?", (tournament_id, name)).fetchone()
    if row:
        return row[0]
    con.execute("insert into stages(tournament_id,name,order_index) values (?,?,?)",
                (tournament_id, name, stage_order(name)))
    return con.execute("select id from stages where tournament_id=? and name=?", (tournament_id, name)).fetchone()[0]


def _ensure_series(con, tournament_id, game):
    label = f"{game['stage']} — {' & '.join(' & '.join(side) for side in game['sides'])} [{game['series_ref'][-8:]}]"
    row = con.execute("select id from series where tournament_id=? and name=?", (tournament_id, label)).fetchone()
    if row:
        return row[0]
    con.execute("insert into series(tournament_id,name,order_index) values (?,?,0)", (tournament_id, label))
    return con.execute("select id from series where tournament_id=? and name=?", (tournament_id, label)).fetchone()[0]


def _reset(con):
    doomed = [row[0] for row in con.execute("select id from matches where source=? and manual=0", (SOURCE,))]
    if doomed:
        placeholders = ",".join("?" for _ in doomed)
        dangling = con.execute(
            f"""select count(*) from corrections c where c.reverted_at is null and (
                (c.table_name='matches' and c.row_id in ({placeholders})) or
                (c.table_name='match_sides' and c.row_id in
                 (select id from match_sides where match_id in ({placeholders}))))""",
            doomed * 2).fetchone()[0]
        if dangling:
            raise ValueError(f"Журнал правок ссылается на {dangling} пересоздаваемых ACME-строк")
        con.execute(f"update incoming set matched_match_id=null where matched_match_id in ({placeholders})", doomed)
        for field in ("duplicate_of", "hidden_by"):
            con.execute(f"update matches set {field}=null where {field} in ({placeholders})", doomed)
        con.execute(
            f"delete from side_players where side_id in "
            f"(select id from match_sides where match_id in ({placeholders}))", doomed)
        con.execute(f"delete from match_sides where match_id in ({placeholders})", doomed)
        con.execute(f"delete from match_links where match_id in ({placeholders})", doomed)
        con.execute(f"delete from matches where id in ({placeholders})", doomed)
    standings = [row[0] for row in con.execute("select id from standings where source=?", (SOURCE,))]
    if standings:
        placeholders = ",".join("?" for _ in standings)
        con.execute(
            f"delete from standing_row_players where standing_row_id in "
            f"(select id from standing_rows where standings_id in ({placeholders}))", standings)
        con.execute(f"delete from standing_rows where standings_id in ({placeholders})", standings)
        con.execute(f"delete from standings where id in ({placeholders})", standings)


def _existing(con, ref):
    return con.execute("select id from matches where source=? and source_ref=? and manual=1", (SOURCE, ref)).fetchone()


def _outcomes(game):
    effective = effective_scores(game)
    if effective[0] == effective[1]:
        return ("draw", "draw")
    if game.get("technical"):
        return ("none", "win") if effective[0] < effective[1] else ("win", "none")
    return ("win", "loss") if effective[0] > effective[1] else ("loss", "win")


def _insert_match(con, game, people, result):
    scores = effective_scores(game)
    if game.get("phase") == "overtime" and scores[0] == scores[1]:
        _queue(con, game["ref"], {"задача": "Уточнить итоговый счёт овертайма",
                                  "reason": "unresolved_overtime", "match": game,
                                  "ссылки": [url for _, url in game.get("links", [])]})
        result["ambiguous"] += 1
        return
    existing = _existing(con, game["ref"])
    if existing:
        kept = con.execute(
            """select sa.score,sb.score from matches m join match_sides sa on sa.match_id=m.id and sa.side_index=0
               join match_sides sb on sb.match_id=m.id and sb.side_index=1 where m.id=?""", (existing[0],)).fetchone()
        if kept and tuple(kept) != scores:
            _queue(con, game["ref"], {"задача": "Разрешить конфликт источника с ручной правкой",
                                      "как_выглядит": f"{game['sides']} {scores[0]}:{scores[1]}",
                                      "source_ref": game["ref"], "kept_manual_id": existing[0]}, match_id=existing[0])
            result["ambiguous"] += 1
        else:
            result["matched"] += 1
        return existing[0]
    sides = _resolve_sides(con, game, people, result)
    if sides is None:
        _queue(con, game["ref"], {"задача": "Проверить состав: игроки сторон совпали", "match": game})
        result["ambiguous"] += 1
        return
    player_ids, labels = sides
    tournament_id = _ensure_tournament(con, game)
    stage_id = _ensure_stage(con, tournament_id, game.get("stage") or "Регулярный сезон")
    series_id = _ensure_series(con, tournament_id, game) if game.get("series_ref") else None
    outcome_a, outcome_b = _outcomes(game)
    con.execute(
        """insert into matches(tournament_id,stage_id,series_id,game_index,row_set,league,tour,is_playoff,phase,
           order_in_source,status,in_rating_pool,manual,source,source_ref,source_locator,source_page,source_text,
           series_detail,note,played_on,date_precision) values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (tournament_id, stage_id, series_id, game.get("game_index"), "catalog", game.get("league"), game.get("tour"),
         int("Плей-офф" in (game.get("stage") or "") or game.get("game_index") is not None),
         game.get("phase") or "regular", result["_order"], "technical" if game.get("technical") else "played",
         0, 0, SOURCE, game["ref"], game.get("source_locator"), game.get("source_page"),
         game.get("source_text"), None, game.get("note") or "", game.get("played_on"), "none"))
    result["_order"] += 1
    match_id = con.execute("select last_insert_rowid()").fetchone()[0]
    for index, (score, outcome, label, ids) in enumerate(zip(scores, (outcome_a, outcome_b), labels, player_ids)):
        con.execute("insert into match_sides(match_id,side_index,outcome,score,label) values (?,?,?,?,?)",
                    (match_id, index, outcome, score, label))
        side_id = con.execute("select last_insert_rowid()").fetchone()[0]
        for seat, player_id in enumerate(ids):
            con.execute("insert into side_players(side_id,player_id,seat_index) values (?,?,?)", (side_id, player_id, seat))
    for kind, url in game.get("links", []):
        con.execute("insert into match_links(match_id,kind,url) values (?,?,?)", (match_id, kind, url))
    result["new"] += 1
    return match_id


def _number(value):
    if value is None or str(value).strip() in ("", "-", "—"):
        return None
    found = re.search(r"-?\d+", str(value).replace("−", "-"))
    return int(found.group()) if found else None


def _insert_standings(con, snapshot, people, result):
    tournament_id = _ensure_tournament(con, snapshot)
    source_hash = hashlib.sha256(str(snapshot.get("source_text") or "").encode("utf-8")).hexdigest()
    source_page = snapshot.get("source_page") or ""
    source_url = f"https://vk.com/page-66162180_{Path(source_page).stem}" if source_page.endswith(".html") else source_page
    con.execute(
        """insert into standings(tournament_id,league,stage,source,source_ref,source_url,source_locator,source_hash)
           values (?,?,?,?,?,?,?,?)""",
        (tournament_id, snapshot.get("league"), snapshot.get("stage") or "Регулярный сезон", SOURCE,
         snapshot["ref"], source_url, snapshot.get("source_locator"), source_hash))
    standings_id = con.execute("select last_insert_rowid()").fetchone()[0]
    for row in snapshot.get("rows", []):
        label = row.get("label") or row.get("participant_label") or ""
        names = [part.strip() for part in label.split("&") if part.strip()]
        key = " & ".join(sorted(name.casefold() for name in names)) or _fold(label)
        con.execute(
            """insert into standing_rows(standings_id,rank,participant_key,participant_label,games,wins,
               overtime_wins,overtime_losses,losses,draws,points_for,points_against,point_diff,points,note,source_text)
               values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (standings_id, _number(row.get("rank")), key, label, _number(row.get("games")), _number(row.get("wins")),
             _number(row.get("overtime_wins")), _number(row.get("overtime_losses")), _number(row.get("losses")),
             _number(row.get("draws")), _number(row.get("points_for")), _number(row.get("points_against")),
             _number(row.get("point_diff")), _number(row.get("points")), row.get("note") or "",
             row.get("source_text") or label))
        row_id = con.execute("select last_insert_rowid()").fetchone()[0]
        for seat, name in enumerate(names):
            player_id = people.get(_fold(name))
            if player_id is None:
                _unknown(con, name, snapshot, people, result)
                continue
            con.execute("insert into standing_row_players(standing_row_id,player_id,seat_index) values (?,?,?)",
                        (row_id, player_id, seat))
    result["standings"] += 1


def import_carrier(con, carrier, dry_run=False):
    """Один импорт целиком; dry-run откатывает savepoint и не оставляет изменений."""
    result = {key: 0 for key in RESULT_KEYS}
    result["_unknown"] = set()
    result["_order"] = 1
    if carrier.get("version") != 1:
        raise ValueError("неподдерживаемая версия ACME-носителя")
    if dry_run:
        con.execute("savepoint acme_dry_run")
    try:
        people = _player_index(con)
        _reset(con)
        series_scores = {}
        series_matches = {}
        for game in carrier.get("matches", []):
            if game.get("review"):
                _queue(con, game["ref"], {"задача": "Разрешить конфликт источников", "reason": game.get("review"),
                                          "match": game, "ссылки": [url for _, url in game.get("links", [])]})
                result["ambiguous"] += 1
                continue
            match_id = _insert_match(con, game, people, result)
            if game.get("series_ref"):
                scores = effective_scores(game)
                series_scores.setdefault(game["series_ref"], []).append(
                    f"{scores[0]}:{scores[1]}")
                if match_id is not None:
                    series_matches.setdefault(game["series_ref"], []).append(match_id)
        for series_ref, scores in series_scores.items():
            detail = ", ".join(scores)
            for match_id in series_matches.get(series_ref, []):
                con.execute("update matches set series_detail=? where id=?", (detail, match_id))
        for snapshot in carrier.get("standings", []):
            _insert_standings(con, snapshot, people, result)
        result.pop("_unknown")
        result.pop("_order")
        return result
    finally:
        if dry_run:
            con.execute("rollback to savepoint acme_dry_run")
            con.execute("release savepoint acme_dry_run")


def main(argv=None):
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Импорт ACME-баскетбольного носителя")
    parser.add_argument("--db", default=str(store.DB_PATH))
    parser.add_argument("--carrier", default=str(CARRIER))
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--apply", action="store_true", help="применить носитель (поведение по умолчанию)")
    args = parser.parse_args(argv)
    carrier = json.loads(Path(args.carrier).read_text(encoding="utf-8"))
    con = store.connect(args.db)
    try:
        result = import_carrier(con, carrier, dry_run=args.dry_run)
        if not args.dry_run:
            con.commit()
        else:
            con.rollback()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()
    prefix = "ACME dry-run: " if args.dry_run else "ACME: "
    print(prefix + ", ".join(f"{key} {value}" for key, value in result.items()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

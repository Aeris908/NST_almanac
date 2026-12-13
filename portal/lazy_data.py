"""Статические части данных с адресами по содержимому; расчёты API остаются полными."""
import copy
import hashlib
import json
from pathlib import Path

from portal.avatars import fallback_avatar


def chunk(value, directory):
    encoded = json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    name = hashlib.sha256(encoded).hexdigest()[:20] + '.json'
    directory.mkdir(parents=True, exist_ok=True)
    (directory / name).write_bytes(encoded)
    return 'site-data/' + name


def soccer_summary(payload, directory):
    """Полный payload не мутируется: предпросмотр и статистика используют все протоколы."""
    result = copy.deepcopy(payload)
    def profiles(value):
        if isinstance(value, dict):
            if 'match_history' in value:
                value['lazy_url'] = chunk({'match_history':value.pop('match_history')}, directory)
            for child in list(value.values()):
                profiles(child)
        elif isinstance(value, list):
            for child in value:
                profiles(child)
    # Эти срезы нужны аналитике при сборке, но не используются витриной.
    for key in ("divisions", "clutch_index"):
        result.pop(key, None)
    profiles(result)
    # Отдельный файл подгружается только при открытии зала славы.
    leaders = ("medal_leaders", "clean_sheet_leaders", "clutch_leaders", "spec_attacking",
               "spec_defensive", "top_scorers_leaders", "veterans_longevity", "records")
    if all(key in result for key in leaders):
        result["hall"] = {"lazy_url": chunk({key: result.pop(key) for key in leaders}, directory)}
    for player in result.get("profiles", []):
        player.pop("all_quotes", None)
        if player.get("player") and player.get("avatar") == fallback_avatar(player["player"]):
            player.pop("avatar")
    # Сравнение не требует таблиц, плей-офф и прочих деталей девяти сезонов.
    # Храним исходные матчи без новой фильтрации, чтобы не менять правила подсчёта.
    if "special_matches" in result or result.get("seasons"):
        comparison = {
            "seasons": [
                {k: season[k] for k in ("id", "title", "league", "matches") if k in season}
                for season in result.get("seasons", [])
            ],
            "special_matches": result.pop("special_matches", []),
        }
        result["comparison"] = {"lazy_url": chunk(comparison, directory)}
    for key in ('seasons','team_tournaments','special_tournaments'):
        for item in result.get(key, []):
            for field in ('matches','playoff_matches'):
                if isinstance(item.get(field),list):item[field]=[copy.deepcopy(game) for game in item[field]]
                counts={}
                for game in item.get(field,[]) or []:
                    if not isinstance(game,dict):continue
                    identity={k:game.get(k) for k in ('p1','p2','t1','t2','tour','league','stage','vk_url','source_ref')}
                    token=hashlib.sha256(json.dumps(identity,ensure_ascii=False,sort_keys=True).encode()).hexdigest()[:12]
                    counts[token]=counts.get(token,0)+1
                    game['_anchor']=token+'-'+str(counts[token])
            url = chunk(item, directory)
            header = {k:v for k,v in item.items() if k in ('id','name','title','year','season_year','champion','participants_count')}
            item.clear()
            item.update(header, lazy_url=url)
    return result


def catalog_summary(payload):
    """Только поля карточки и досье. Полный набор остаётся для страниц игроков."""
    result = copy.deepcopy(payload)
    for player in result.get('players', []):
        player["tournament_count"] = len(player.pop("tournaments", []) or [])
        player.pop("all_quotes", None)
        player["top_rivals"] = (player.get("top_rivals") or [])[:1]
        if player.get("nick") and player.get("avatar") == fallback_avatar(player["nick"]):
            # Сохраняем реальные фото. Пиксельный аватар восстановит avatars.js.
            player["avatar"] = None
        # Каталог использует только пять последних исходов; подробная история доступна в дисциплине.
        player['matches'] = [{'res_type':m.get('res_type')} for m in player.get('matches', [])[:5]]
    return result

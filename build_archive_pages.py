"""Собрать аддитивные разделы архива в подготовленной рабочей копии релиза.

Общий конвейер вызывает этот модуль только внутри своего защищённого workspace.
Отдельный запуск позволяет явно выбрать каталог; исходный SQLite не изменяется.
"""

import argparse
from pathlib import Path

from build_player_pages import build_pages as build_players
from build_search_page import build_page as build_search
from build_timeline_page import build_page as build_timeline
from db import store

ROOT = Path(__file__).resolve().parent


def main(db_path=store.DB_PATH, output_dir=ROOT):
    """Один согласованный источник и каталог для поиска, игроков и хронологии."""
    output = Path(output_dir)
    result = {
        "search": build_search(output, db_path=db_path),
        "players": build_players(db_path, output_dir=output / "player"),
        "timeline": build_timeline(db_path, output / "timeline.html"),
    }
    print(f"Дополнительные разделы: игроков {result['players']['pages']}, "
          f"событий {result['timeline']['stats']['events']}; каталог {output}")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=store.DB_PATH)
    parser.add_argument("--output", type=Path, default=ROOT)
    args = parser.parse_args()
    main(args.db, args.output)

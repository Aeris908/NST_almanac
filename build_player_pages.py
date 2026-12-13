"""Отдельная сборка player/<slug>.html без изменения старых страниц и данных.

Запуск: python build_player_pages.py --db data/nst.db --output <сборочный-каталог>/player
Выходной каталог обязателен, чтобы проверка случайно не перезаписала рабочий сайт.
Для интеграции: OUTPUT_DIRECTORY копируется целиком, ASSETS добавляется к ассетам сайта.
Результат page_urls / portal.player_pages.player_page_index() передаётся каталогу как
p.page_url: None честно отключает переход, включая регистровые коллизии.
Удаления устаревших файлов нет; цельный набор следует собирать в новом staging-каталоге.
"""

import argparse
from pathlib import Path

from db import store
from portal.player_pages import build_html, load_player_pages

OUTPUT_DIRECTORY = "player"
ASSETS = ("player-pages.css",)
SHARED_ASSETS = ("favicon.svg", "portal-nav.css", "audio-player.css", "audio-player.js", "audio/playlist-manifest.js")


def _check_output_path(path):
    """Не перезаписываем файлы через symlink/junction, в том числе в родителях."""
    for item in (path, *path.parents):
        if item.is_symlink() or getattr(item, "is_junction", lambda: False)():
            raise ValueError("Выходной путь страниц игроков не должен проходить через ссылку")


def build_pages(db_path=store.DB_PATH, *, output_dir):
    """Явный каталог player; ассеты остаются уровнем выше, как в остальном сайте."""
    output = Path(output_dir).absolute()
    if output.name != OUTPUT_DIRECTORY:
        raise ValueError("Укажите отдельный выходной каталог player, не корень сайта")
    _check_output_path(output)
    if output.exists() and not output.is_dir():
        raise ValueError("Выходной путь страниц игроков должен быть каталогом")
    pages = load_player_pages(db_path)
    # Чтение и рендер полностью заканчиваются до первого изменения выходных файлов.
    rendered = [(output / page["filename"], build_html(page)) for page in pages if page["filename"]]
    unavailable = [{key: page[key] for key in ("id", "slug", "nick", "unavailable_reason", "fallback_url")}
                   for page in pages if not page["filename"]]
    for target, _ in rendered:
        _check_output_path(target)
        if target.exists() and not target.is_file():
            raise ValueError("Вместо страницы игрока найден не файл")
        if target.exists() and target.stat().st_nlink > 1:
            raise ValueError("Страница игрока не должна быть жёсткой ссылкой")
        if not store.is_pg(db_path) and (target.resolve() == Path(db_path).resolve()
                or (target.exists() and target.samefile(db_path))):
            raise ValueError("Страница игрока не может перезаписать входную базу")
    output.mkdir(parents=True, exist_ok=True)
    for target, html in rendered:
        target.write_text(html, encoding="utf-8", newline="\n")
    return {"output_dir": output, "pages": len(rendered), "files": [path for path, _ in rendered],
            "unavailable": unavailable, "page_urls": {page["slug"]: page["page_url"] for page in pages}}


def main(argv=None):
    """CLI без .env, сети, пересоздания БД и неявной публикации."""
    parser = argparse.ArgumentParser(description="Постоянные страницы игроков из БД (только чтение)")
    parser.add_argument("--db", default=store.DB_PATH, help="SQLite-файл или явно заданный Postgres DSN")
    parser.add_argument("--output", required=True, type=Path, help="Отдельный выходной каталог player")
    args = parser.parse_args(argv)
    result = build_pages(args.db, output_dir=args.output)
    print(f'Страницы игроков: {result["pages"]}; недоступно: {len(result["unavailable"])}; '
          f'каталог: {result["output_dir"]}')
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Собирает отдельную страницу общего поиска без сети, API и изменения базы.

Пример из корня: python build_search_page.py --output scratch/search-task11
В общий пайплайн этот генератор подключается отдельно; каталог вывода обязателен.
"""

import argparse
import hashlib
import sqlite3
import sys
import tempfile
from pathlib import Path

from portal.file_publish import replace_files
from portal.release import checked_path
from portal.site_search import build_index, index_bytes
from portal.templates import group_thousands, render

ROOT = Path(__file__).resolve().parent
MANIFEST = ".nst-search-manifest.json"
ASSETS = ("search.js", "search.css")


def _check_output(output, inputs, names):
    """Проверяет пути до mkdir/staging, в том числе hardlink на источник."""
    output = checked_path(output)
    if output.exists() and not output.is_dir():
        raise ValueError("Каталог вывода поиска не должен быть файлом")
    for name in names:
        target = checked_path(output / name)
        if target.exists() and not target.is_file():
            raise ValueError("По пути файла поиска находится каталог")
        for source in inputs:
            if target == source or (target.exists() and source.exists() and target.samefile(source)):
                raise ValueError("Вывод поиска не должен перезаписывать его источники")
    return output


def build_page(output_dir, *, db_path=ROOT / "data/nst.db", quotes_path=ROOT / "nst_quotes.json"):
    """Готовит весь комплект до публикации; чужие файлы и старые индексы не удаляет."""
    inputs = {Path(db_path).resolve(), Path(quotes_path).resolve()}
    output = _check_output(output_dir, inputs, ("search.html", *ASSETS, MANIFEST))
    index = build_index(db_path, quotes_path)
    content = index_bytes(index)
    digest = hashlib.sha256(content).hexdigest()
    index_name = f"site-data/search-{digest}.json"
    page = render("search_page.html", {
        "INDEX_URL": index_name,
        "PLAYERS": group_thousands(index["counts"]["player"]),
        "TOURNAMENTS": group_thousands(index["counts"]["tournament"]),
        "ARTICLES": group_thousands(index["counts"]["article"]),
        "QUOTES": group_thousands(index["counts"]["quote"]),
    })
    files = {"search.html": page.encode("utf-8"), index_name: content}
    files.update({name: (ROOT / name).read_bytes() for name in ASSETS})
    _check_output(output, inputs, files)
    output_existed = output.exists()
    output.mkdir(parents=True, exist_ok=True)
    try:
        # Оба временных каталога остаются в output, даже если это корень workspace.
        with tempfile.TemporaryDirectory(prefix=".nst-search-", dir=output) as temporary:
            staged = Path(temporary)
            for name, data in files.items():
                target = staged / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
            replace_files(staged, output, files=set(files), owned=set(), manifest_name=MANIFEST,
                          backup_parent=output)
    finally:
        if not output_existed:
            try:
                output.rmdir()  # Только пустой собственный output; аварийный backup не трогаем.
            except OSError:
                pass
    return {
        "page": output / "search.html", "assets": [output / name for name in ASSETS],
        "index": output / index_name, "manifest": output / MANIFEST,
        "counts": index["counts"], "index_bytes": len(content),
    }


def main(argv=None):
    """Печатает точные пути для включения комплекта в статический релиз."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=ROOT / "data/nst.db", help="Локальная SQLite")
    parser.add_argument("--quotes", type=Path, default=ROOT / "nst_quotes.json", help="Замороженный цитатник")
    parser.add_argument("--output", required=True, type=Path, help="Каталог подготовленного сайта")
    args = parser.parse_args(argv)
    try:
        result = build_page(args.output, db_path=args.db, quotes_path=args.quotes)
    except (OSError, TypeError, ValueError, sqlite3.Error) as error:
        parser.exit(1, f"Поиск не собран: {error}\n")
    print(f"Страница: {result['page']}")
    for path in result["assets"]:
        print(f"Ассет: {path}")
    print(f"Индекс: {result['index']} ({result['index_bytes']} байт)")
    print(f"Манифест: {result['manifest']}")
    print("Записи: " + ", ".join(f"{kind}={count}" for kind, count in result["counts"].items()))
    return result


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    main()

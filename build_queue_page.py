# build_queue_page.py
"""Сборка страницы кабинета лороведа (queue.html) с очередью задач на проверку."""

import sys
from pathlib import Path

from db import api, store
from portal.lazy_data import chunk
from portal.templates import json_for_script, render

sys.stdout.reconfigure(encoding="utf-8")
OUTPUT_PATH = Path("queue.html")


def queue_index(tasks, directory):
    """Один полный поисковый индекс; большой протокол загружается только по его ID."""
    result = []
    fields = ("id", "source_ref", "edit_version", "batch", "match_id", "task", "tour",
              "sides", "shown", "algorithm_doubt", "review_doc_key")
    for task in tasks:
        row = task.get("row") or {}
        brief = {key: task[key] for key in fields if key in task}
        tournament = task.get("review_doc_key") or row.get("doc_key") or row.get("tournament") or ""
        docs = task.get("review_documents") or []
        title = next((doc["title"] for doc in docs if doc["doc_key"] == tournament), None)
        brief["_tournament"] = tournament
        brief["_title"] = title or row.get("tournament") or tournament
        brief["_has_games"] = bool(task.get("review_matches") or task.get("match_id"))
        # Повторно привязываем ответ к ID и версии. Остальные поля не передаём дважды.
        detail = {k: v for k, v in task.items() if k not in fields or k in ("id", "edit_version")}
        brief["_detail"] = chunk(detail, directory)
        result.append(brief)
    return result


def build_html(tasks, published_revision=None, directory=None):
    """Для сборки — компактный индекс; без каталога сохраняется автономный формат."""
    if directory is not None:
        tasks = queue_index(tasks, directory)
    return render("queue_page.html", {
        "QUEUE_DATA_JSON": json_for_script(tasks),
        "PUBLISHED_REVISION_JSON": json_for_script(published_revision),
    })


def main(db_path=store.DB_PATH):
    tasks = api.queue(db_path)
    html = build_html(tasks, api.publication_revision(db_path), OUTPUT_PATH.parent / "site-data")
    OUTPUT_PATH.write_text(html, encoding="utf-8")
    print(f"Queue page written to {OUTPUT_PATH.resolve()} ({OUTPUT_PATH.stat().st_size / 1024:.1f} KiB) | "
          f"задач в очереди: {len(tasks)}")


if __name__ == "__main__":
    main()

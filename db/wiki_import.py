"""Идемпотентный перенос архива wiki-pages: dry-run по умолчанию, запись одной транзакцией.

    python db/wiki_import.py
    python db/wiki_import.py --apply --db data/nst.db

Исходник VK и metadata-only история остаются отдельно от редактируемого HTML. Уже перенесённые
статьи пропускаются по legacy_id, поэтому повторный импорт не затирает правки лороведа.
"""

import argparse
import hashlib
import html
import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from db import edit, store, wiki, wiki_render  # noqa: E402

ARCHIVE_PATH = ROOT / "archive" / "wiki-pages-2026-11-28" / "export" / "articles.jsonl"
DB_PATH = store.DB_PATH
ORIGIN = "wiki-pages"
METADATA_FIELDS = ("group_id", "views", "created", "edited", "creator_id", "editor_id", "editorSystem")


def _load(source):
    path = Path(source)
    if not path.is_file():
        raise wiki.WikiError(f"нет архива {path}")
    raw = path.read_bytes()
    manifest_path = path.parent.parent / "archive-manifest.json"
    if manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        relative = path.resolve().relative_to(manifest_path.parent.resolve()).as_posix()
        expected = manifest.get("files", {}).get(relative, {}).get("sha256")
        if not expected:
            raise wiki.WikiError(f"манифест архива не описывает {relative}")
        actual = hashlib.sha256(raw).hexdigest()
        if actual != expected:
            raise wiki.WikiError(f"sha-256 архива не совпал: ожидался {expected}, получен {actual}")
    try:
        lines = raw.decode("utf-8").splitlines()
    except UnicodeDecodeError as error:
        raise wiki.WikiError(f"архив не в UTF-8: {error}") from None
    records = []
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError as error:
            raise wiki.WikiError(f"строка {number} не JSON: {error}") from None
        if not isinstance(record, dict) or not isinstance(record.get("article"), dict):
            raise wiki.WikiError(f"строка {number}: нужен объект article")
        if not isinstance(record.get("history"), list):
            raise wiki.WikiError(f"строка {number}: history должен быть списком")
        records.append(record)
    return records


def _legacy_id(value):
    text = str(value)
    if not re.fullmatch(r"[0-9]+", text) or int(text) < 1:
        raise wiki.WikiError(f"некорректный legacy_id {value!r}")
    return int(text)


def _prepare(records):
    prepared = []
    seen = set()
    for record in records:
        article = record["article"]
        legacy_id = _legacy_id(article.get("id"))
        if legacy_id in seen:
            raise wiki.WikiError(f"повторяющийся legacy_id {legacy_id} в архиве")
        seen.add(legacy_id)
        title = article.get("title")
        if not isinstance(title, str) or not title.strip():
            raise wiki.WikiError(f"у статьи {legacy_id} нет названия")
        source = article.get("source")
        if source is None:
            source = ""
        if not isinstance(source, str):
            raise wiki.WikiError(f"source статьи {legacy_id} должен быть текстом")
        editor_system = article.get("editorSystem", 0)
        if isinstance(editor_system, bool) or editor_system not in (0, 1):
            raise wiki.WikiError(f"editorSystem статьи {legacy_id} бывает 0 или 1")
        photos = article.get("photos")
        videos = article.get("videos")
        photos = {} if photos is None else photos
        videos = {} if videos is None else videos
        if not isinstance(photos, dict) or not isinstance(videos, dict):
            raise wiki.WikiError(f"photos и videos статьи {legacy_id} должны быть объектами")
        history = record["history"]
        if any(not isinstance(item, dict) for item in history):
            raise wiki.WikiError(f"история статьи {legacy_id} должна состоять из объектов")
        metadata = {field: article.get(field) for field in METADATA_FIELDS}
        metadata.update({"origin": ORIGIN, "photos": photos, "videos": videos, "history": history})
        prepared.append({
            "legacy_id": legacy_id,
            "slug": f"p{legacy_id}",
            "title": title.strip(),
            "source": source,
            "source_format": "html" if editor_system == 1 else "vk",
            "photos": photos,
            "videos": videos,
            "metadata": metadata,
            "view_url": wiki._view_url(article.get("view_url")),
            "empty": not source,
        })
    articles = {str(item["legacy_id"]): item["slug"] for item in prepared}
    titles = {}
    for item in prepared:
        key = " ".join(html.unescape(item["title"]).replace("_", " ").split()).casefold()
        titles.setdefault(key, []).append(item["slug"])
    for item in prepared:
        if item["source_format"] == "html":
            rendered = wiki_render.render_html(item["source"])
        else:
            rendered = wiki_render.render_vk(
                item["source"], photos=item["photos"], videos=item["videos"],
                articles=articles, titles=titles,
            )
        item["rendered"] = rendered
    return prepared


def _existing(con):
    rows = con.execute(
        "select legacy_id, slug, source_format, legacy_source, legacy_metadata from wiki_articles"
    ).fetchall()
    by_id = {int(row["legacy_id"]): dict(row) for row in rows if row["legacy_id"] is not None}
    by_slug = {row["slug"]: row["legacy_id"] for row in rows}
    return by_id, by_slug


def _actions(prepared, existing):
    by_id, by_slug = existing
    actions = []
    for item in prepared:
        if item["legacy_id"] in by_id:
            current = by_id[item["legacy_id"]]
            try:
                metadata = store.parse_json(current["legacy_metadata"], None)
            except (TypeError, ValueError):
                metadata = None
            expected = {
                "slug": item["slug"],
                "source_format": item["source_format"],
                "legacy_source": item["source"],
                "legacy_metadata": item["metadata"],
            }
            actual = {
                "slug": current["slug"],
                "source_format": current["source_format"],
                "legacy_source": current["legacy_source"],
                "legacy_metadata": metadata,
            }
            mismatched = [field for field in expected if expected[field] != actual[field]]
            if mismatched:
                raise wiki.WikiError(
                    f"legacy_id {item['legacy_id']} уже есть, но происхождение не совпадает: "
                    + ", ".join(mismatched)
                )
            actions.append("existing")
            continue
        if item["slug"] in by_slug:
            raise wiki.WikiError(f"slug {item['slug']} уже занят другой статьёй")
        actions.append("create")
    return actions


def _insert(con, item, editor, now):
    rendered = item["rendered"]
    media_json = json.dumps(rendered.media, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    metadata_json = json.dumps(item["metadata"], ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    con.execute(
        "insert into wiki_articles(legacy_id, slug, title, source_format, legacy_source, "
        "legacy_metadata, body_html, body_text, media_json, view_url, status, created_at, "
        "updated_at, published_at, editor_name, revision) "
        "values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'published', ?, ?, ?, ?, 1)",
        (item["legacy_id"], item["slug"], item["title"], item["source_format"], item["source"],
         metadata_json, rendered.body_html, rendered.body_text, media_json, item["view_url"],
         now, now, now, editor),
    )
    article_id = con.execute("select id from wiki_articles where legacy_id = ?",
                             (item["legacy_id"],)).fetchone()[0]
    snapshot = {
        "title": item["title"], "body_html": rendered.body_html, "body_text": rendered.body_text,
        "source_format": item["source_format"], "media_json": media_json, "revision": 1,
    }
    wiki._insert_revision(con, article_id, 1, snapshot, editor, now, now, "импорт wiki-pages")


def _report(source, prepared, actions, applied):
    issues = Counter()
    rows = []
    for item, action in zip(prepared, actions):
        for issue in item["rendered"].issues:
            issues[issue["kind"]] += issue["count"]
        rows.append({
            "legacy_id": item["legacy_id"], "slug": item["slug"], "title": item["title"],
            "source_format": item["source_format"], "action": action,
            "empty": item["empty"], "issues": item["rendered"].issues,
        })
    return {
        "source": str(source), "applied": applied, "total": len(rows),
        "new": actions.count("create"), "existing": actions.count("existing"),
        "empty": sum(item["empty"] for item in prepared),
        "problematic": sum(bool(item["rendered"].issues) for item in prepared),
        "issues": dict(sorted(issues.items())), "articles": rows,
    }


def import_archive(source=ARCHIVE_PATH, db_path=DB_PATH, *, apply=False, editor="Импорт wiki-pages"):
    records = _load(source)
    prepared = _prepare(records)
    editor = wiki._editor(editor)
    con = edit.connect(db_path)
    try:
        if apply:
            with wiki._transaction(con):
                actions = _actions(prepared, _existing(con))
                now = edit._now()
                for item, action in zip(prepared, actions):
                    if action == "create":
                        _insert(con, item, editor, now)
                return _report(source, prepared, actions, True)
        actions = _actions(prepared, _existing(con))
        return _report(source, prepared, actions, False)
    finally:
        con.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", default=str(ARCHIVE_PATH), help="JSONL-архив статей")
    parser.add_argument("--db", default=str(DB_PATH), help="база SQLite или PostgreSQL")
    parser.add_argument("--apply", action="store_true", help="записать; без флага только отчёт")
    parser.add_argument("--editor", default="Импорт wiki-pages", help="подпись импорта в журнале вики")
    args = parser.parse_args(argv)
    report = import_archive(args.source, args.db, apply=args.apply, editor=args.editor)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

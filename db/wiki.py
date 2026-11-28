"""Редактура вики: текущий снимок, полные ревизии и публикация отдельным шагом."""

import json
import re
import unicodedata
import uuid
from contextlib import contextmanager

from db import edit, store, wiki_render

DB_PATH = store.DB_PATH
SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
TRANSLIT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
    "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "h", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sch", "ъ": "",
    "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
}


class WikiError(edit.EditError):
    """Статья не найдена, занят slug или сохранение устарело."""


@contextmanager
def _transaction(con):
    try:
        if hasattr(con, "_raw"):
            con.execute("LOCK TABLE wiki_articles, wiki_revisions IN SHARE ROW EXCLUSIVE MODE")
        elif not con.in_transaction:
            con.execute("BEGIN IMMEDIATE")
        yield
        con.commit()
    except Exception:
        con.rollback()
        raise


def _text(value, field, *, required=False):
    if value is None and not required:
        return ""
    if not isinstance(value, str):
        raise WikiError(f"{field} должен быть текстом")
    value = value.strip()
    if required and not value:
        raise WikiError(f"нужно заполнить {field}")
    return value


def _html(value):
    if value is None:
        return ""
    if not isinstance(value, str):
        raise WikiError("body_html должен быть текстом")
    return value


def _editor(editor):
    editor = _text(editor, "подпись редактора", required=True)
    return editor


def _number(value, field, *, required=False, minimum=1):
    if value is None and not required:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise WikiError(f"{field} должен быть числом")
    if isinstance(value, str) and not re.fullmatch(r"[+-]?\d+", value.strip()):
        raise WikiError(f"{field} должен быть числом")
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise WikiError(f"{field} должен быть числом") from None
    if number < minimum:
        raise WikiError(f"{field} должен быть не меньше {minimum}")
    return number


def _json(value, field):
    if not isinstance(value, dict):
        raise WikiError(f"{field} должен быть объектом JSON")
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _slug(value, title, legacy_id):
    if value is None:
        ascii_title = "".join(TRANSLIT.get(char, char) for char in title.casefold())
        normalized = unicodedata.normalize("NFKD", ascii_title)
        value = re.sub(r"[^a-z0-9]+", "-", normalized).strip("-")
        if not value:
            value = f"wiki-{legacy_id}" if legacy_id else f"wiki-{uuid.uuid4().hex[:10]}"
    if not isinstance(value, str):
        raise WikiError("slug должен быть текстом")
    value = value.strip().lower()
    if not SLUG.fullmatch(value):
        raise WikiError("slug может содержать только латинские буквы, цифры и дефис")
    if value == "index":
        raise WikiError("slug index зарезервирован для каталога вики")
    return value


def _view_url(value):
    if value in (None, ""):
        return None
    safe = wiki_render._safe_url(value)
    if not safe:
        raise WikiError("view_url должен быть безопасным адресом http или https")
    return safe


def _article(con, row):
    if row is None:
        return None
    result = dict(row)
    result["legacy_metadata"] = store.parse_json(result["legacy_metadata"], {})
    result["media"] = store.parse_json(result.pop("media_json"), {})
    result["has_published_revision"] = bool(con.execute(
        "select 1 from wiki_revisions where article_id = ? and published_at is not null limit 1",
        (result["id"],),
    ).fetchone())
    return result


def _revision(row):
    result = dict(row)
    result["media"] = store.parse_json(result.pop("media_json"), {})
    return result


def _find(con, value):
    text = str(value)
    if isinstance(value, int) and not isinstance(value, bool):
        row = con.execute("select * from wiki_articles where id = ?", (value,)).fetchone()
    else:
        row = con.execute("select * from wiki_articles where slug = ?", (text,)).fetchone()
        if row is None and text.isdigit():
            row = con.execute("select * from wiki_articles where id = ?", (int(text),)).fetchone()
    if row is None:
        raise WikiError(f"статьи {value} в базе нет — откройте список заново")
    return row


def _expect(current, expect):
    if expect is None:
        raise WikiError("для сохранения нужен expect — номер текущей ревизии")
    number = _number(expect, "expect")
    if current["revision"] != number:
        raise WikiError(f"статья уже изменилась: ожидалась ревизия {number}, "
                        f"сейчас {current['revision']} — откройте статью заново")
    return number


def _active(current):
    if current["deleted_at"] is not None:
        raise WikiError("статья в корзине — сначала восстановите её")


def _insert_revision(con, article_id, revision, snapshot, editor, created_at, published_at, note):
    con.execute(
        "insert into wiki_revisions(article_id, revision, title, body_html, body_text, "
        "source_format, media_json, editor_name, created_at, published_at, note) "
        "values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (article_id, revision, snapshot["title"], snapshot["body_html"], snapshot["body_text"],
         snapshot["source_format"], snapshot["media_json"], editor, created_at, published_at, note),
    )


def _update_article(con, article_id, snapshot, editor, now):
    con.execute(
        "update wiki_articles set title = ?, body_html = ?, body_text = ?, media_json = ?, "
        "status = 'draft', updated_at = ?, published_at = null, editor_name = ?, revision = ? "
        "where id = ?",
        (snapshot["title"], snapshot["body_html"], snapshot["body_text"], snapshot["media_json"],
         now, editor, snapshot["revision"], article_id),
    )


def create(spec, editor, db_path=DB_PATH):
    if not isinstance(spec, dict):
        raise WikiError("статья должна быть объектом")
    editor = _editor(editor)
    title = _text(spec.get("title"), "название", required=True)
    legacy_id = _number(spec.get("legacy_id"), "legacy_id")
    slug = _slug(spec.get("slug"), title, legacy_id)
    source_format = _text(spec.get("source_format") or "html", "source_format")
    if source_format not in {"vk", "html"}:
        raise WikiError("source_format бывает vk или html")
    legacy_source = spec.get("legacy_source")
    if legacy_source is None:
        legacy_source = ""
    if not isinstance(legacy_source, str):
        raise WikiError("legacy_source должен быть текстом")
    rendered = wiki_render.render_html(_html(spec.get("body_html")))
    media_json = json.dumps(rendered.media, ensure_ascii=False, sort_keys=True,
                            separators=(",", ":"))
    metadata = spec.get("legacy_metadata")
    metadata_json = _json({} if metadata is None else metadata, "legacy_metadata")
    view_url = _view_url(spec.get("view_url"))
    note = _text(spec.get("note"), "note")

    con = edit.connect(db_path)
    try:
        with _transaction(con):
            if con.execute("select 1 from wiki_articles where slug = ?", (slug,)).fetchone():
                raise WikiError(f"slug {slug} уже занят")
            if legacy_id is not None and con.execute(
                    "select 1 from wiki_articles where legacy_id = ?", (legacy_id,)).fetchone():
                raise WikiError(f"legacy_id {legacy_id} уже есть в базе")
            now = edit._now()
            con.execute(
                "insert into wiki_articles(legacy_id, slug, title, source_format, legacy_source, "
                "legacy_metadata, body_html, body_text, media_json, view_url, status, created_at, "
                "updated_at, editor_name, revision) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'draft', "
                "?, ?, ?, 1)",
                (legacy_id, slug, title, source_format, legacy_source, metadata_json,
                 rendered.body_html, rendered.body_text, media_json, view_url, now, now, editor),
            )
            article_id = con.execute("select last_insert_rowid()").fetchone()[0]
            snapshot = {
                "title": title, "body_html": rendered.body_html, "body_text": rendered.body_text,
                "source_format": source_format, "media_json": media_json, "revision": 1,
            }
            _insert_revision(con, article_id, 1, snapshot, editor, now, None, note)
            return {"article": _article(con, con.execute(
                "select * from wiki_articles where id = ?", (article_id,)).fetchone())}
    finally:
        con.close()


def list_articles(query="", status="", limit=50, offset=0, db_path=DB_PATH):
    query = _text(query, "query")
    status = _text(status, "status")
    if status and status not in {"draft", "published", "deleted"}:
        raise WikiError("status бывает draft, published или deleted")
    limit = _number(limit, "limit")
    offset = _number(offset, "offset", minimum=0)
    if limit > 200:
        raise WikiError("limit не может быть больше 200")
    where = []
    params = []
    if query:
        where.append("(instr(fold(title), fold(?)) > 0 or instr(fold(body_text), fold(?)) > 0)")
        params.extend([query, query])
    if status == "deleted":
        where.append("deleted_at is not null")
    else:
        where.append("deleted_at is null")
        if status:
            where.append("status = ?")
            params.append(status)
    clause = " where " + " and ".join(where) if where else ""
    con = edit.connect(db_path)
    try:
        total = con.execute("select count(*) from wiki_articles" + clause, params).fetchone()[0]
        rows = con.execute(
            "select * from wiki_articles" + clause + " order by updated_at desc, id desc limit ? offset ?",
            params + [limit, offset],
        ).fetchall()
        return {"total": total, "limit": limit, "offset": offset,
                "articles": [_article(con, row) for row in rows]}
    finally:
        con.close()


def get(article_id_or_slug, db_path=DB_PATH):
    con = edit.connect(db_path)
    try:
        return {"article": _article(con, _find(con, article_id_or_slug))}
    finally:
        con.close()


def revisions(article_id, db_path=DB_PATH):
    con = edit.connect(db_path)
    try:
        article = _find(con, article_id)
        rows = con.execute(
            "select * from wiki_revisions where article_id = ? order by revision desc",
            (article["id"],),
        ).fetchall()
        return [_revision(row) for row in rows]
    finally:
        con.close()


def save(article_id, spec, editor, expect=None, db_path=DB_PATH):
    if not isinstance(spec, dict):
        raise WikiError("сохранение должно быть объектом")
    editor = _editor(editor)
    con = edit.connect(db_path)
    try:
        with _transaction(con):
            current = _find(con, article_id)
            _expect(current, expect)
            _active(current)
            title = _text(spec.get("title"), "название", required=True) \
                if "title" in spec else current["title"]
            rendered = wiki_render.render_html(_html(spec.get("body_html", current["body_html"])))
            revision = current["revision"] + 1
            now = edit._now()
            snapshot = {
                "title": title, "body_html": rendered.body_html, "body_text": rendered.body_text,
                "source_format": current["source_format"],
                "media_json": json.dumps(rendered.media, ensure_ascii=False, sort_keys=True,
                                         separators=(",", ":")),
                "revision": revision,
            }
            note = _text(spec.get("note"), "note")
            _insert_revision(con, current["id"], revision, snapshot, editor, now, None, note)
            _update_article(con, current["id"], snapshot, editor, now)
            return {"article": _article(con, con.execute(
                "select * from wiki_articles where id = ?", (current["id"],)).fetchone())}
    finally:
        con.close()


def publish(article_id, editor, expect=None, db_path=DB_PATH):
    editor = _editor(editor)
    con = edit.connect(db_path)
    try:
        with _transaction(con):
            current = _find(con, article_id)
            _expect(current, expect)
            _active(current)
            published = con.execute(
                "select published_at from wiki_revisions where article_id = ? and revision = ?",
                (current["id"], current["revision"]),
            ).fetchone()
            if published is not None and published[0] is not None:
                raise WikiError("текущая ревизия уже опубликована")
            now = edit._now()
            changed = con.execute(
                "update wiki_revisions set published_at = ? where article_id = ? and revision = ?",
                (now, current["id"], current["revision"]),
            ).rowcount
            if changed != 1:
                raise WikiError("у статьи нет текущей ревизии — сохраните её заново")
            con.execute(
                "update wiki_articles set status = 'published', published_at = ?, updated_at = ?, "
                "editor_name = ? where id = ?",
                (now, now, editor, current["id"]),
            )
            return {"article": _article(con, con.execute(
                "select * from wiki_articles where id = ?", (current["id"],)).fetchone())}
    finally:
        con.close()


def restore(article_id, revision, editor, expect=None, db_path=DB_PATH):
    editor = _editor(editor)
    revision = _number(revision, "revision")
    con = edit.connect(db_path)
    try:
        with _transaction(con):
            current = _find(con, article_id)
            _expect(current, expect)
            _active(current)
            source = con.execute(
                "select * from wiki_revisions where article_id = ? and revision = ?",
                (current["id"], revision),
            ).fetchone()
            if source is None:
                raise WikiError(f"ревизии {revision} у статьи нет")
            restored_revision = current["revision"] + 1
            now = edit._now()
            snapshot = {
                "title": source["title"], "body_html": source["body_html"],
                "body_text": source["body_text"], "source_format": source["source_format"],
                "media_json": source["media_json"], "revision": restored_revision,
            }
            note = f"восстановление ревизии {revision}"
            _insert_revision(con, current["id"], restored_revision, snapshot, editor, now, None, note)
            _update_article(con, current["id"], snapshot, editor, now)
            return {"article": _article(con, con.execute(
                "select * from wiki_articles where id = ?", (current["id"],)).fetchone())}
    finally:
        con.close()


def delete(article_id, editor, expect=None, db_path=DB_PATH):
    editor = _editor(editor)
    con = edit.connect(db_path)
    try:
        with _transaction(con):
            current = _find(con, article_id)
            _expect(current, expect)
            if current["deleted_at"] is not None:
                raise WikiError("статья уже в корзине")
            now = edit._now()
            con.execute(
                "update wiki_articles set deleted_at = ?, deleted_by = ?, updated_at = ?, "
                "editor_name = ? where id = ?",
                (now, editor, now, editor, current["id"]),
            )
            return {"article": _article(con, con.execute(
                "select * from wiki_articles where id = ?", (current["id"],)).fetchone())}
    finally:
        con.close()


def recover(article_id, editor, expect=None, db_path=DB_PATH):
    editor = _editor(editor)
    con = edit.connect(db_path)
    try:
        with _transaction(con):
            current = _find(con, article_id)
            _expect(current, expect)
            if current["deleted_at"] is None:
                raise WikiError("статья не в корзине")
            now = edit._now()
            con.execute(
                "update wiki_articles set deleted_at = null, deleted_by = null, updated_at = ?, "
                "editor_name = ? where id = ?",
                (now, editor, current["id"]),
            )
            return {"article": _article(con, con.execute(
                "select * from wiki_articles where id = ?", (current["id"],)).fetchone())}
    finally:
        con.close()

"""Импорт архива wiki-pages: сначала отчёт, потом атомарная запись без затирания правок."""

import json
from pathlib import Path

import pytest
from db import edit, validate, wiki, wiki_import


ARCHIVE = Path("archive/wiki-pages-2026-11-28/export/articles.jsonl")


def _record(legacy_id=101, *, title="Первая", source="", editor_system=0, photos=None, videos=None):
    return {
        "article": {
            "id": str(legacy_id),
            "group_id": "66162180",
            "title": title,
            "source": source,
            "view_url": f"https://vk.com/page-66162180_{legacy_id}",
            "views": 7,
            "created": 1434538588,
            "edited": 1434538588,
            "creator_id": "4816055",
            "editor_id": "234423097",
            "editorSystem": editor_system,
            "photos": photos or {},
            "videos": videos or {},
        },
        "history": [
            {"length": len(source), "edited_at": 1434538588,
             "editor_id": "234423097", "editor_name": "Кай Блейз"},
            {"length": 0, "edited_at": 1434000000,
             "editor_id": "4816055", "editor_name": "Андрей Харламов"},
        ],
    }


def _write(tmp_path, records, name="articles.jsonl"):
    path = tmp_path / "export" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in records),
                    encoding="utf-8")
    return path


def _counts(con):
    return tuple(con.execute(f"select count(*) from {table}").fetchone()[0]
                 for table in ("wiki_articles", "wiki_revisions"))


def test_dry_run_renders_and_reports_without_writing(tmp_path, con, db_path):
    source = ("== Заголовок ==\n[[photo-66162180_456239287|100x100px]]\n"
              "[[page-66162180_102|Вторая]]")
    path = _write(tmp_path, [
        _record(source=source, photos={"-66162180_456239287": "https://images.example/a.png"}),
        _record(102, title="Вторая"),
    ])
    before = _counts(con)

    report = wiki_import.import_archive(path, db_path=db_path, apply=False, editor="tester")

    assert report["applied"] is False
    assert report["total"] == 2 and report["new"] == 2 and report["existing"] == 0
    assert report["empty"] == 1 and report["problematic"] == 0
    assert [row["action"] for row in report["articles"]] == ["create", "create"]
    assert report["articles"][0]["slug"] == "p101"
    assert _counts(con) == before == (0, 0)


def test_apply_preserves_source_media_history_and_does_not_overwrite_edits(tmp_path, con, db_path):
    source = ("== Заголовок ==\n[[photo-66162180_456239287|100x100px]]\n"
              "[[page-66162180_102|Вторая]]")
    path = _write(tmp_path, [
        _record(source=source, photos={"-66162180_456239287": "https://images.example/a.png"}),
        _record(102, title="Вторая", editor_system=1, source="<p>HTML</p>"),
    ])

    report = wiki_import.import_archive(path, db_path=db_path, apply=True, editor="Импортёр")

    assert report["applied"] is True and report["new"] == 2
    assert _counts(con) == (2, 2)
    row = con.execute("select * from wiki_articles where legacy_id = 101").fetchone()
    assert row["slug"] == "p101" and row["title"] == "Первая"
    assert row["legacy_source"] == source and row["source_format"] == "vk"
    assert row["view_url"] == "https://vk.com/page-66162180_101"
    assert row["status"] == "published" and row["published_at"]
    assert row["editor_name"] == "Импортёр"
    assert 'href="/wiki/p102.html"' in row["body_html"]
    assert '<img src="https://images.example/a.png"' in row["body_html"]
    assert json.loads(row["media_json"])["photos"] == {
        "-66162180_456239287": "https://images.example/a.png"
    }
    metadata = json.loads(row["legacy_metadata"])
    assert metadata["group_id"] == "66162180" and metadata["views"] == 7
    assert metadata["history"] == json.loads(path.read_text(encoding="utf-8").splitlines()[0])["history"]
    assert metadata["photos"] == {"-66162180_456239287": "https://images.example/a.png"}
    assert metadata["origin"] == "wiki-pages"
    revision = con.execute("select * from wiki_revisions where article_id = ?", (row["id"],)).fetchone()
    assert revision["revision"] == 1 and revision["published_at"] == row["published_at"]
    empty = con.execute("select * from wiki_articles where legacy_id = 102").fetchone()
    assert empty["source_format"] == "html" and empty["body_html"] == "<p>HTML</p>"

    edited = wiki.save(row["id"], {"body_html": "<p>правка лороведа</p>"}, "Лоровед",
                       expect=1, db_path=db_path)["article"]
    repeated = wiki_import.import_archive(path, db_path=db_path, apply=True, editor="Импортёр")
    assert repeated["new"] == 0 and repeated["existing"] == 2
    assert _counts(con) == (2, 3)
    kept = wiki.get(row["id"], db_path=db_path)["article"]
    assert kept["body_html"] == edited["body_html"] == "<p>правка лороведа</p>"
    assert kept["revision"] == 2 and kept["status"] == "draft"


@pytest.mark.parametrize("apply", [False, True])
@pytest.mark.parametrize("field", ["slug", "source_format", "legacy_source", "legacy_metadata"])
def test_existing_legacy_id_must_match_immutable_archive_identity(
    tmp_path, con, db_path, apply, field
):
    path = _write(tmp_path, [_record(source="== Исходник ==")])
    wiki_import.import_archive(path, db_path=db_path, apply=True, editor="tester")
    row = con.execute("select * from wiki_articles where legacy_id = 101").fetchone()
    if field == "legacy_metadata":
        metadata = json.loads(row[field])
        metadata["origin"] = "another-source"
        value = json.dumps(metadata, ensure_ascii=False)
    else:
        value = {"slug": "another-slug", "source_format": "html", "legacy_source": "другой"}[field]
    con.execute(f"update wiki_articles set {field} = ? where id = ?", (value, row["id"]))
    con.commit()

    with pytest.raises(edit.EditError, match="legacy_id 101|происхожд"):
        wiki_import.import_archive(path, db_path=db_path, apply=apply, editor="tester")
    assert _counts(con) == (1, 1)


def test_duplicate_legacy_ids_refuse_the_whole_import(tmp_path, con, db_path):
    path = _write(tmp_path, [_record(101), _record(101, title="Дубликат")])
    with pytest.raises(edit.EditError, match="duplicate|повтор"):
        wiki_import.import_archive(path, db_path=db_path, apply=True, editor="tester")
    assert _counts(con) == (0, 0)


def test_slug_conflict_is_checked_before_any_insert(tmp_path, con, db_path):
    wiki.create({"slug": "p101", "title": "Уже занято"}, "tester", db_path=db_path)
    path = _write(tmp_path, [_record(102, title="Сначала"), _record(101, title="Потом")])
    with pytest.raises(edit.EditError, match="slug"):
        wiki_import.import_archive(path, db_path=db_path, apply=True, editor="tester")
    assert _counts(con) == (1, 1)
    assert con.execute("select count(*) from wiki_articles where legacy_id is not null").fetchone()[0] == 0


def test_archive_checksum_mismatch_refuses_import(tmp_path, con, db_path):
    path = _write(tmp_path, [_record()])
    manifest = tmp_path / "archive-manifest.json"
    manifest.write_text(json.dumps({"files": {"export/articles.jsonl": {"sha256": "0" * 64}}}),
                        encoding="utf-8")
    with pytest.raises(edit.EditError, match="sha|контроль"):
        wiki_import.import_archive(path, db_path=db_path, apply=True, editor="tester")
    assert _counts(con) == (0, 0)


def test_cli_defaults_to_dry_run(tmp_path, con, db_path, capsys):
    path = _write(tmp_path, [_record()])
    assert wiki_import.main(["--source", str(path), "--db", str(db_path)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["applied"] is False and report["new"] == 1
    assert _counts(con) == (0, 0)


def test_complete_archive_imports_once_with_every_legacy_history_item(con, db_path):
    report = wiki_import.import_archive(ARCHIVE, db_path=db_path, apply=True, editor="Импорт архива")
    assert report["total"] == report["new"] == 749
    assert report["existing"] == 0 and report["empty"] == 139
    assert report["problematic"] > 0 and report["issues"]
    assert _counts(con) == (749, 749)
    assert con.execute("select count(*) from wiki_articles where status = 'published'").fetchone()[0] == 749
    assert con.execute("select count(*) from wiki_articles where source_format = 'vk'").fetchone()[0] == 748
    assert con.execute("select count(*) from wiki_articles where source_format = 'html'").fetchone()[0] == 1
    history = sum(len(json.loads(row[0])["history"])
                  for row in con.execute("select legacy_metadata from wiki_articles"))
    assert history == 20097
    assert validate.wiki_problems(con) == []

    repeated = wiki_import.import_archive(ARCHIVE, db_path=db_path, apply=False, editor="Импорт архива")
    assert repeated["new"] == 0 and repeated["existing"] == 749
    assert _counts(con) == (749, 749)

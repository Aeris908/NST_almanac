"""Редактура вики: оптимистичная блокировка, полные ревизии и двухшаговая публикация."""

import json

import pytest
from db import edit, store, wiki


def test_create_sanitizes_html_extracts_media_and_keeps_legacy_source(con, db_path):
    source = "== Исходник ВК =="
    result = wiki.create({
        "slug": "new-article",
        "title": "  Тестовая статья  ",
        "body_html": "<p>safe<script>alert(1)</script></p>"
                     '<img src="https://images.example/a.png" alt="A">',
        "legacy_id": 123,
        "legacy_source": source,
        "legacy_metadata": {"created": 1434538588},
        "view_url": "https://vk.com/page-66162180_123",
    }, "tester", db_path=db_path)
    article = result["article"]
    assert article["title"] == "Тестовая статья"
    assert article["status"] == "draft" and article["revision"] == 1
    assert article["has_published_revision"] is False
    assert "<script" not in article["body_html"]
    assert article["body_text"] == "safe A"
    assert article["media"]["photos"] == {"https://images.example/a.png": ""}
    row = con.execute("select * from wiki_articles where id = ?", (article["id"],)).fetchone()
    assert row["legacy_source"] == source
    assert json.loads(row["legacy_metadata"]) == {"created": 1434538588}
    revision = con.execute("select * from wiki_revisions where article_id = ?",
                           (article["id"],)).fetchone()
    assert revision["revision"] == 1 and revision["body_html"] == article["body_html"]


def test_create_generates_ascii_slug_and_rejects_taken_or_unsafe_slug(con, db_path):
    first = wiki.create({"title": "Привет мир"}, "tester", db_path=db_path)["article"]
    assert first["slug"] == "privet-mir"
    with pytest.raises(edit.EditError) as error:
        wiki.create({"slug": first["slug"], "title": "Другая"}, "tester", db_path=db_path)
    assert "slug" in str(error.value)
    with pytest.raises(edit.EditError):
        wiki.create({"slug": "../secret", "title": "Опасно"}, "tester", db_path=db_path)


def test_save_creates_full_revision_and_refuses_stale_expect(con, db_path):
    created = wiki.create({"slug": "history", "title": "История", "body_html": "<p>один</p>",
                           "legacy_source": "не тронуть"}, "tester", db_path=db_path)["article"]
    saved = wiki.save(created["id"], {"title": "История", "body_html": "<p>два</p>",
                                     "note": "правка"}, "tester", expect=1, db_path=db_path)["article"]
    assert saved["revision"] == 2 and saved["status"] == "draft"
    assert saved["body_text"] == "два"
    with pytest.raises(edit.EditError) as error:
        wiki.save(created["id"], {"body_html": "<p>чужое</p>"}, "tester", expect=1, db_path=db_path)
    assert "изменилась" in str(error.value)
    revisions = wiki.revisions(created["id"], db_path=db_path)
    assert [item["revision"] for item in revisions] == [2, 1]
    assert revisions[0]["body_html"] == "<p>два</p>" and revisions[0]["note"] == "правка"
    assert revisions[1]["body_html"] == "<p>один</p>"
    assert wiki.revisions(created["slug"], db_path=db_path) == revisions
    assert con.execute("select legacy_source from wiki_articles where id = ?",
                       (created["id"],)).fetchone()[0] == "не тронуть"


def test_publish_marks_current_revision_and_later_save_returns_to_draft(con, db_path):
    created = wiki.create({"slug": "publication", "title": "Публикация", "body_html": "<p>1</p>"},
                          "tester", db_path=db_path)["article"]
    saved = wiki.save(created["id"], {"body_html": "<p>2</p>"}, "tester", expect=1,
                      db_path=db_path)["article"]
    published = wiki.publish(saved["id"], "tester", expect=2, db_path=db_path)["article"]
    assert published["status"] == "published" and published["published_at"]
    assert published["has_published_revision"] is True
    current = con.execute("select * from wiki_revisions where article_id = ? and revision = 2",
                          (created["id"],)).fetchone()
    assert current["published_at"] == published["published_at"]
    draft = wiki.save(created["id"], {"body_html": "<p>3</p>"}, "tester", expect=2,
                      db_path=db_path)["article"]
    assert draft["status"] == "draft" and draft["published_at"] is None
    assert draft["has_published_revision"] is True
    assert wiki.get(created["id"], db_path=db_path)["article"]["has_published_revision"] is True
    old = con.execute("select published_at from wiki_revisions where article_id = ? and revision = 2",
                      (created["id"],)).fetchone()[0]
    assert old == published["published_at"], "последняя опубликованная версия потеряла дату"


def test_restore_copies_old_snapshot_into_a_new_revision(con, db_path):
    created = wiki.create({"slug": "restore", "title": "Восстановление", "body_html": "<p>1</p>"},
                          "tester", db_path=db_path)["article"]
    wiki.save(created["id"], {"body_html": "<p>2</p>"}, "tester", expect=1, db_path=db_path)
    third = wiki.save(created["id"], {"body_html": "<p>3</p>"}, "tester", expect=2,
                      db_path=db_path)["article"]
    restored = wiki.restore(created["id"], 1, "tester", expect=3, db_path=db_path)["article"]
    assert restored["revision"] == 4 and restored["body_html"] == "<p>1</p>"
    assert restored["status"] == "draft"
    revisions = wiki.revisions(created["id"], db_path=db_path)
    assert [item["revision"] for item in revisions] == [4, 3, 2, 1]
    assert revisions[0]["note"] == "восстановление ревизии 1"
    assert third["body_html"] == "<p>3</p>"


def test_list_searches_title_and_text_and_treats_wildcards_literally(con, db_path):
    wiki.create({"slug": "percent", "title": "100% guide", "body_html": "<p>alpha</p>"},
                "tester", db_path=db_path)
    wiki.create({"slug": "wildcard", "title": "100X guide", "body_html": "<p>beta</p>"},
                "tester", db_path=db_path)
    found = wiki.list_articles(query="100%", db_path=db_path)
    assert found["total"] == 1 and found["articles"][0]["slug"] == "percent"
    assert wiki.list_articles(query="alpha", db_path=db_path)["total"] == 1
    draft = wiki.create({"slug": "draft-only", "title": "Draft"}, "tester", db_path=db_path)["article"]
    wiki.publish(draft["id"], "tester", expect=1, db_path=db_path)
    assert wiki.list_articles(status="draft", db_path=db_path)["total"] == 2
    assert wiki.list_articles(status="published", db_path=db_path)["total"] == 1


def test_missing_expect_unknown_article_and_revision_refuse(con, db_path):
    created = wiki.create({"slug": "errors", "title": "Ошибки"}, "tester", db_path=db_path)["article"]
    with pytest.raises(edit.EditError) as error:
        wiki.save(created["id"], {"body_html": "<p>x</p>"}, "tester", db_path=db_path)
    assert "expect" in str(error.value)
    with pytest.raises(edit.EditError):
        wiki.get(999999, db_path=db_path)
    with pytest.raises(edit.EditError):
        wiki.restore(created["id"], 99, "tester", expect=1, db_path=db_path)
    with pytest.raises(edit.EditError):
        wiki.publish(created["id"], "tester", expect=99, db_path=db_path)


def test_empty_article_and_plain_text_are_valid(con, db_path):
    article = wiki.create({"slug": "empty", "title": "Пусто", "body_html": ""},
                          "tester", db_path=db_path)["article"]
    assert article["body_html"] == "" and article["body_text"] == ""
    assert wiki.get(article["id"], db_path=db_path)["article"]["revision"] == 1


def test_numeric_slug_is_not_confused_with_article_id(db_path):
    article = wiki.create({"title": "123"}, "tester", db_path=db_path)["article"]
    assert article["slug"] == "123"
    assert wiki.get("123", db_path=db_path)["article"]["id"] == article["id"]
    assert wiki.get(article["id"], db_path=db_path)["article"]["slug"] == "123"


def test_slug_transliteration_keeps_russian_short_i(db_path):
    article = wiki.create({"title": "Чай йожик"}, "tester", db_path=db_path)["article"]
    assert article["slug"] == "chay-yozhik"


@pytest.mark.parametrize("spec", [
    {"title": "Ошибка", "body_html": 42},
    {"title": "Ошибка", "legacy_metadata": []},
    {"title": "Ошибка", "legacy_source": []},
])
def test_create_refuses_wrong_body_and_metadata_types(db_path, spec):
    with pytest.raises(edit.EditError):
        wiki.create(spec, "tester", db_path=db_path)


def test_save_refuses_wrong_body_type(db_path):
    article = wiki.create({"title": "Проверка"}, "tester", db_path=db_path)["article"]
    with pytest.raises(edit.EditError):
        wiki.save(article["id"], {"body_html": []}, "tester", expect=1, db_path=db_path)
    assert wiki.get(article["id"], db_path=db_path)["article"]["revision"] == 1


def test_article_view_url_must_be_safe_and_editor_is_required(db_path):
    with pytest.raises(edit.EditError):
        wiki.create({"slug": "unsafe", "title": "Опасно", "view_url": "javascript:alert(1)"},
                    "tester", db_path=db_path)
    with pytest.raises(edit.EditError):
        wiki.create({"slug": "anonymous", "title": "Без подписи"}, "", db_path=db_path)


def test_publish_refuses_already_published_current_revision(con, db_path):
    created = wiki.create({"slug": "republish", "title": "Без повторной публикации"},
                          "tester", db_path=db_path)["article"]
    published = wiki.publish(created["id"], "tester", expect=1, db_path=db_path)["article"]
    with pytest.raises(edit.EditError, match="уже опубликована"):
        wiki.publish(created["id"], "tester", expect=1, db_path=db_path)
    current = wiki.get(created["id"], db_path=db_path)["article"]
    assert current["published_at"] == published["published_at"]
    assert current["updated_at"] == published["updated_at"]
    row = con.execute("select published_at from wiki_revisions where article_id = ? and revision = 1",
                      (created["id"],)).fetchone()
    assert row[0] == published["published_at"]


@pytest.mark.parametrize("expect", [1.9, True])
def test_revision_guard_rejects_fractional_and_boolean_numbers(db_path, expect):
    created = wiki.create({"title": "Целая ревизия"}, "tester", db_path=db_path)["article"]
    with pytest.raises(edit.EditError, match="числом"):
        wiki.save(created["id"], {"body_html": "<p>нет</p>"}, "tester", expect=expect,
                  db_path=db_path)
    assert wiki.get(created["id"], db_path=db_path)["article"]["revision"] == 1


def test_fingerprint_covers_wiki_articles_and_revisions(fingerprint):
    state = fingerprint()
    assert "wiki_articles" in state
    assert "wiki_revisions" in state


def test_soft_delete_preserves_publication_source_and_history_and_recover_restores_visibility(con, db_path):
    created = wiki.create({
        "slug": "trash", "title": "В корзине", "body_html": "<p>один</p>",
        "legacy_source": "== Неизменяемый VK ==", "legacy_metadata": {"history": [1, 2]},
    }, "tester", db_path=db_path)["article"]
    saved = wiki.save(created["id"], {"body_html": "<p>два</p>"}, "tester", expect=1,
                      db_path=db_path)["article"]
    published = wiki.publish(saved["id"], "tester", expect=2, db_path=db_path)["article"]
    history = wiki.revisions(created["id"], db_path=db_path)

    deleted = wiki.delete(created["id"], "Лоровед", expect=2, db_path=db_path)["article"]

    assert deleted["deleted_at"] and deleted["deleted_by"] == "Лоровед"
    assert deleted["revision"] == published["revision"] == 2
    assert deleted["status"] == published["status"] == "published"
    assert deleted["published_at"] == published["published_at"]
    assert deleted["body_html"] == published["body_html"] == "<p>два</p>"
    assert deleted["legacy_source"] == "== Неизменяемый VK =="
    assert deleted["legacy_metadata"] == {"history": [1, 2]}
    assert wiki.revisions(created["id"], db_path=db_path) == history
    assert wiki.list_articles(db_path=db_path)["total"] == 0
    assert wiki.list_articles(status="draft", db_path=db_path)["total"] == 0
    assert wiki.list_articles(status="published", db_path=db_path)["total"] == 0
    trash = wiki.list_articles(status="deleted", db_path=db_path)
    assert trash["total"] == 1 and trash["articles"][0]["id"] == created["id"]
    assert wiki.get(created["slug"], db_path=db_path)["article"]["deleted_at"] == deleted["deleted_at"]

    recovered = wiki.recover(created["id"], "Лоровед", expect=2, db_path=db_path)["article"]

    assert recovered["deleted_at"] is None and recovered["deleted_by"] is None
    assert recovered["revision"] == 2 and recovered["status"] == "published"
    assert recovered["published_at"] == published["published_at"]
    assert recovered["legacy_source"] == "== Неизменяемый VK =="
    assert wiki.revisions(created["id"], db_path=db_path) == history
    assert wiki.list_articles(db_path=db_path)["total"] == 1
    assert wiki.list_articles(status="published", db_path=db_path)["total"] == 1
    assert wiki.list_articles(status="deleted", db_path=db_path)["total"] == 0
    assert con.execute("select count(*) from wiki_articles where id = ?", (created["id"],)).fetchone()[0] == 1
    assert con.execute("select count(*) from wiki_revisions where article_id = ?", (created["id"],)).fetchone()[0] == 2


def test_soft_delete_and_recover_require_expect_and_refuse_edits_while_in_trash(db_path):
    created = wiki.create({"slug": "guarded-trash", "title": "Охраняемая корзина"},
                          "tester", db_path=db_path)["article"]
    with pytest.raises(edit.EditError, match="expect"):
        wiki.delete(created["id"], "tester", db_path=db_path)
    with pytest.raises(edit.EditError, match="изменилась"):
        wiki.delete(created["id"], "tester", expect=99, db_path=db_path)
    assert wiki.get(created["id"], db_path=db_path)["article"]["deleted_at"] is None

    wiki.delete(created["id"], "tester", expect=1, db_path=db_path)
    for operation in (
        lambda: wiki.save(created["id"], {"body_html": "<p>нет</p>"}, "tester", expect=1, db_path=db_path),
        lambda: wiki.publish(created["id"], "tester", expect=1, db_path=db_path),
        lambda: wiki.restore(created["id"], 1, "tester", expect=1, db_path=db_path),
    ):
        with pytest.raises(edit.EditError, match="корзин"):
            operation()
    with pytest.raises(edit.EditError, match="изменилась"):
        wiki.recover(created["id"], "tester", expect=99, db_path=db_path)
    assert wiki.get(created["id"], db_path=db_path)["article"]["deleted_at"]
    assert wiki.recover(created["id"], "tester", expect=1, db_path=db_path)["article"]["deleted_at"] is None

"""Строгие типы HTTP-запроса проверяются до любого вызова ядра записи."""

import io
import json
from email.message import Message
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import quote

import pytest
from support import SCOREFUL
from test_transport import EDITOR, OWN_ORIGIN, TOKEN, function, matches, served

from api import handler as transport
from db import api, serve


POST_PATHS = ("/api/edit", "/api/locate", "/api/wiki/articles",
              *(f"/api/wiki/articles/1/{action}" for action in
                ("save", "publish", "restore", "delete", "recover")))


@pytest.fixture(autouse=True)
def contract_api(monkeypatch):
    """Ошибочные запросы не нуждаются в БД; ни один не должен попасть в мутатор."""
    monkeypatch.setenv("NST_EDITOR_TOKEN", TOKEN)
    monkeypatch.setenv("NST_EDITOR_NAME", EDITOR)
    monkeypatch.setenv("NST_EDITOR_ORIGINS", OWN_ORIGIN)
    calls = SimpleNamespace(
        mutate=Mock(return_value={"ok": True}),
        locate=Mock(return_value=[]),
        wiki_create=Mock(return_value={"article": {}}),
        wiki_save=Mock(return_value={"article": {}}),
        wiki_publish=Mock(return_value={"article": {}}),
        wiki_restore=Mock(return_value={"article": {}}),
        wiki_delete=Mock(return_value={"article": {}}),
        wiki_recover=Mock(return_value={"article": {}}),
    )
    monkeypatch.setattr(serve, "api", calls)
    return calls


@pytest.fixture(params=("local", "hosted", "hosted-router"))
def raw_request(request):
    """Настоящие обработчики с буферами; заголовки сохраняют повторы и регистр."""
    def send(raw, path="/api/edit", *, lengths=None, extra=()):
        cls = serve.Handler if request.param == "local" else transport.handler
        handler = object.__new__(cls)
        handler.command, handler.request_version = "POST", "HTTP/1.1"
        handler.path = "/api/handler?nst_handle=" + quote(path, safe="") \
            if request.param == "hosted-router" else path
        handler.requestline = f"POST {handler.path} HTTP/1.1"
        handler.close_connection = False
        handler.headers = Message()
        fields = (("Authorization", "Bearer " + TOKEN), ("Origin", OWN_ORIGIN),
                  ("Content-Type", "application/json; charset=utf-8"))
        for key, value in (*fields, *extra):
            handler.headers[key] = value
        for length in (str(len(raw)),) if lengths is None else lengths:
            handler.headers["Content-Length"] = length
        handler.rfile, handler.wfile = io.BytesIO(raw), io.BytesIO()
        handler.do_POST()
        head, _, body = handler.wfile.getvalue().partition(b"\r\n\r\n")
        lines = head.decode("latin-1").split("\r\n")
        headers = dict(line.split(": ", 1) for line in lines[1:] if ": " in line)
        return {"statusCode": int(lines[0].split()[1]), "headers": headers,
                "body": json.loads(body.decode("utf-8")), "closed": handler.close_connection,
                "consumed": handler.rfile.tell()}
    return send


def _refused_before_core(answer, contract_api):
    """Ни ошибка JSON, ни ошибка framing не разрешает даже вход в доменное ядро."""
    assert answer["statusCode"] == 400, answer
    assert answer["body"]["ok"] is False and answer["body"]["error"]
    assert answer["headers"]["Content-Type"] == "application/json; charset=utf-8"
    assert answer["headers"]["Access-Control-Allow-Origin"] == OWN_ORIGIN
    for call in vars(contract_api).values():
        call.assert_not_called()


def refused(body, field):
    """Оба транспорта отдают одинаковую читаемую ошибку с CORS для своей страницы."""
    answer, _ = matches("POST", "/api/edit", body=body, origin=OWN_ORIGIN)
    assert answer["statusCode"] == 400
    assert answer["body"]["ok"] is False
    assert field in answer["body"]["error"]
    assert answer["headers"]["Content-Type"] == "application/json; charset=utf-8"
    assert answer["headers"]["Access-Control-Allow-Origin"] == OWN_ORIGIN


@pytest.mark.parametrize("value", ("false", "true", "", 0, 1, None, [], {}, [False]))
def test_persist_accepts_only_json_boolean(value, contract_api):
    refused({"operation": "publish-request", "args": {}, "persist": value}, "persist")
    contract_api.mutate.assert_not_called()


@pytest.mark.parametrize("value", (None, False, 0, "", [], ["match_id"], "аргументы"))
def test_args_must_be_an_object_even_when_falsy(value, contract_api):
    refused({"operation": "publish-request", "args": value}, "args")
    contract_api.mutate.assert_not_called()


@pytest.mark.parametrize("value", (None, False, 1, [], {}, ["set-score"]))
def test_operation_must_be_a_string(value, contract_api):
    refused({"operation": value, "args": {}}, "operation")
    contract_api.mutate.assert_not_called()


@pytest.mark.parametrize("value", (False, True, 1, 1.5, [], {}, "", "  "))
def test_match_expect_is_a_revision_string_not_a_wiki_number(value, contract_api):
    refused({"operation": "publish-request", "expect": value}, "expect")
    contract_api.mutate.assert_not_called()


@pytest.mark.parametrize("value", (None, False, 1, [], {}))
def test_editor_from_body_cannot_have_an_arbitrary_type(value, contract_api):
    refused({"operation": "publish-request", "editor": value}, "editor")
    contract_api.mutate.assert_not_called()


@pytest.mark.parametrize("persist", (False, True, "не передан"))
@pytest.mark.parametrize("expect", (None, "ревизия"))
def test_boolean_mode_optional_args_and_server_editor_are_preserved(persist, expect, contract_api):
    body = {"operation": "publish-request", "editor": "чужая подпись", "expect": expect}
    if persist != "не передан":
        body["persist"] = persist
    answer, _ = matches("POST", "/api/edit", body=body)
    assert answer["statusCode"] == 200
    assert contract_api.mutate.call_count == 2
    for call in contract_api.mutate.call_args_list:
        assert call.args == ("publish-request", {}, EDITOR)
        assert call.kwargs == {"persist": persist is True, "expect": expect}


@pytest.mark.parametrize("operation,args,field", (
    ("set-score", {"match_id": True, "s1": 1, "s2": 0}, "match_id"),
    ("set-score", {"match_id": 1.0, "s1": 1, "s2": 0}, "match_id"),
    ("set-score", {"match_id": "1", "s1": 1, "s2": 0}, "match_id"),
    ("set-score", {"match_id": [], "s1": 1, "s2": 0}, "match_id"),
    ("set-score", {"match_id": 0, "s1": 1, "s2": 0}, "match_id"),
    ("set-score", {"match_id": 2**63, "s1": 1, "s2": 0}, "match_id"),
    ("set-score", {"match_id": 1, "s1": True, "s2": 0}, "s1"),
    ("set-score", {"match_id": 1, "s1": 1.0, "s2": 0}, "s1"),
    ("set-score", {"match_id": 1, "s1": "1", "s2": 0}, "s1"),
    ("set-score", {"match_id": 1, "s1": -1, "s2": 0}, "s1"),
    ("set-score", {"match_id": 1, "s1": 2**63, "s2": 0}, "s1"),
    ("set-score", {"match_id": 1, "s1": 1, "s2": False}, "s2"),
    ("set-players", {"match_id": 1, "sides": [1, 2]}, "sides"),
    ("set-players", {"match_id": 1, "sides": [{}, "Игрок"]}, "sides"),
    ("set-players", {"match_id": 1, "sides": ["", "Игрок"]}, "sides"),
    ("set-players", {"match_id": 1, "sides": "Игрок"}, "sides"),
    ("set-source", {"match_id": 1, "links": "адрес"}, "links"),
    ("set-source", {"match_id": 1, "links": [["video", 1]]}, "links"),
    ("set-source", {"match_id": 1, "links": [[None, "https://example.test"]]}, "links"),
    ("set-source", {"match_id": 1, "links": [["video"]]}, "links"),
    ("set-source", {"match_id": 1, "note": {}}, "note"),
    ("set-rating", {"match_id": 1, "rated": "false"}, "rated"),
    ("set-rating", {"match_id": 1, "rated": None}, "rated"),
    ("rate-scope", {"season": "Сезон 1", "rated": 0}, "rated"),
    ("set-phase", {"match_id": 1, "playoff": "false"}, "playoff"),
    ("set-phase", {"match_id": 1, "phase": []}, "phase"),
    ("set-doc", {"doc_key": "турнир", "frame": []}, "frame"),
    ("add-tournament", {"doc_key": "турнир", "title": 1}, "title"),
    ("rename-player", {"player_id": False, "nick": "Игрок"}, "player_id"),
    ("merge-player", {"keep_id": 1, "drop_id": 2.0}, "drop_id"),
    ("undo", {"what": False}, "what"),
    ("undo", {"what": {}}, "what"),
    ("add-match", {"season": "Сезон 1", "sides": ["А", "Б"], "s1": True}, "s1"),
    ("add-match", {"season": "Сезон 1", "sides": [["А"], ["Б"]]}, "sides"),
))
def test_argument_types_are_checked_before_mutation(operation, args, field, contract_api):
    refused({"operation": operation, "args": args, "persist": True}, field)
    contract_api.mutate.assert_not_called()


@pytest.mark.parametrize("games,field", (
    (None, "games"),
    ({}, "games"),
    ([1], "games"),
    ([{"match_id": True}], "games[0].match_id"),
    ([{"s1": False}], "games[0].s1"),
    ([{"playoff": "false"}], "games[0].playoff"),
    ([{"confirmed": 1}], "games[0].confirmed"),
    ([{"sides": [{}, "Б"]}], "games[0].sides"),
))
def test_review_games_also_have_typed_arguments(games, field, contract_api):
    refused({"operation": "review-task", "args": {
        "task_id": 1, "decision": "save", "note": "сверено", "games": games},
        "persist": True}, field)
    contract_api.mutate.assert_not_called()


@pytest.mark.parametrize("args", (
    {"match_id": 1, "note": None, "links": None},
    {"match_id": 1, "note": "", "links": []},
))
def test_source_fields_keep_their_null_and_empty_semantics(args, contract_api):
    answer, _ = matches("POST", "/api/edit", body={"operation": "set-source", "args": args})
    assert answer["statusCode"] == 200
    assert contract_api.mutate.call_args.args[1] == args


def test_legal_argument_shapes_for_every_operation_still_reach_the_core(contract_api):
    """Новые проверки не меняют значения штатных запросов редактора и очереди."""
    cases = {
        "add-video": {"match_id": 1, "url": "https://example.test/video"},
        "set-score": {"match_id": 1, "s1": 0, "s2": 0},
        "set-players": {"match_id": 1, "sides": ["А", "Б & В"]},
        "set-source": {"match_id": 1, "note": "", "links": [["video", "https://example.test"]]},
        "set-place": {"match_id": 1, "tour": "", "stage": "Финал", "league": None},
        "set-date": {"match_id": 1, "played_on": "2026", "source_date_raw": "2026 год"},
        "set-phase": {"match_id": 1, "phase": "regular", "playoff": None},
        "set-provenance": {"match_id": 1, "source": "editor", "source_ref": "строка",
                           "source_locator": "", "source_page": "1", "source_text": "Протокол"},
        "set-rating": {"match_id": 1, "rated": False},
        "rate-scope": {"season": "Сезон 1", "rated": True},
        "add-match": {"season": "Сезон 1", "sides": ["А", "Б"], "s1": None, "s2": None,
                      "playoff": False, "links": []},
        "add-tournament": {"doc_key": "турнир", "title": "Турнир", "frame": {"category": "Архив"}},
        "set-doc": {"doc_key": "турнир", "title": "Турнир", "frame": {"matches": []}},
        "drop-match": {"match_id": 1},
        "drop-tournament": {"doc_key": "турнир"},
        "rename-player": {"player_id": 1, "nick": "Игрок"},
        "merge-player": {"keep_id": 1, "drop_id": 2},
        "void": {"match_id": 1, "reason": "Нет подтверждения"},
        "unvoid": {"match_id": 1},
        "unhide": {"match_id": 1},
        "publish-request": {"note": "Сверено"},
        "undo": {"what": "op:метка"},
        "review-task": {"task_id": 1, "decision": "save", "note": "Сверено", "task_expect": "версия",
                        "games": [{"doc_key": "турнир", "sides": ["А & Б", "В & Г"], "s1": 1, "s2": 0,
                                   "pk1": None, "pk2": None, "from_report": True, "confirmed": True,
                                   "playoff": False}]},
        "review-existing": {"task_id": 1, "match_id": 1, "outcome": "regular", "note": "Сверено",
                            "task_expect": "версия", "s1": 1, "s2": 0, "pk1": None, "pk2": None},
    }
    assert set(cases) == set(serve.OPERATIONS)
    for operation, args in cases.items():
        contract_api.mutate.reset_mock()
        answer, _ = matches("POST", "/api/edit", body={"operation": operation, "args": args,
                                                       "persist": True, "expect": "ревизия"})
        assert answer["statusCode"] == 200, (operation, answer)
        assert contract_api.mutate.call_count == 2
        assert contract_api.mutate.call_args.args == (operation, args, EDITOR)
        assert contract_api.mutate.call_args.kwargs == {"persist": True, "expect": "ревизия"}


@pytest.mark.parametrize("value", ("false", 0, None, [], {}))
def test_locate_hidden_flag_is_boolean(value, contract_api):
    answer, _ = matches("POST", "/api/locate", body={"a": "А", "b": "Б", "include_hidden": value})
    assert answer["statusCode"] == 400
    assert "include_hidden" in answer["body"]["error"]
    contract_api.locate.assert_not_called()


@pytest.mark.parametrize("field", ("a", "b", "p1", "p2", "season", "tour", "score"))
def test_locate_text_fields_do_not_accept_objects(field, contract_api):
    answer, _ = matches("POST", "/api/locate", body={field: {"не": "текст"}})
    assert answer["statusCode"] == 400
    assert field in answer["body"]["error"]
    contract_api.locate.assert_not_called()


def test_locate_aliases_and_boolean_hidden_flag_are_preserved(contract_api):
    answer, _ = matches("POST", "/api/locate", body={"p1": "А", "p2": "Б", "include_hidden": True})
    assert answer["statusCode"] == 200
    assert contract_api.locate.call_args.args == ("А", "Б")
    assert contract_api.locate.call_args.kwargs["include_hidden"] is True


@pytest.mark.parametrize("raw", (
    b"\xff",
    b'{"operation":"publish-request","args":{"note":NaN}}',
    b'{"operation":"publish-request","args":{"note":Infinity}}',
    b'{"operation":"publish-request","args":{"note":-Infinity}}',
    b"[" * 1100 + b"]" * 1100,
    b"null",
))
def test_invalid_json_is_a_cors_json_400_on_both_transports(raw, contract_api):
    answer, _ = matches("POST", "/api/edit", raw=raw, origin=OWN_ORIGIN)
    assert answer["statusCode"] == 400
    assert answer["body"]["ok"] is False
    assert answer["headers"]["Access-Control-Allow-Origin"] == OWN_ORIGIN
    contract_api.mutate.assert_not_called()


@pytest.mark.parametrize("encoding", ("utf-16", "utf-16-le", "utf-16-be",
                                     "utf-32", "utf-32-le", "utf-32-be"))
def test_json_auto_detection_does_not_allow_non_utf8_on_any_route(
        encoding, raw_request, contract_api):
    raw = json.dumps({"operation": "publish-request", "persist": True,
                      "title": "Статья"}).encode(encoding)
    for path in POST_PATHS:
        _refused_before_core(raw_request(raw, path), contract_api)


@pytest.mark.parametrize("raw", (
    pytest.param(b'{"x":"\xed\xa0\x80"}', id="raw-surrogate"),
    pytest.param(b'{"x":"\\ud800"}', id="escaped-high-surrogate"),
    pytest.param(b'{"x":"\\udfff"}', id="escaped-low-surrogate"),
    pytest.param(b'{"x":[{"\\ud800":"value"}]}', id="nested-key-surrogate"),
    pytest.param(b'{"x":["\\udc00"]}', id="array-surrogate"),
    pytest.param(b'{"x":NaN}', id="nan"),
    pytest.param(b'{"x":Infinity}', id="infinity"),
    pytest.param(b'{"x":-Infinity}', id="negative-infinity"),
    pytest.param(b'{"x":{"nested":[1e9999]}}', id="overflow"),
    pytest.param(b'{"x":{"nested":[-1e9999]}}', id="negative-overflow"),
    pytest.param(b'{"persist":false,"persist":true}', id="duplicate-mode"),
    pytest.param(b'{"title":"same","title":"same"}', id="duplicate-identical"),
    pytest.param(b'{"x":[{"a":0,"a":1}]}', id="nested-duplicate"),
    pytest.param(b'{"x":{"a":0,"\\u0061":1}}', id="escaped-duplicate"),
    pytest.param(b'{"x":{"\\ud83c\\udfc6":0,"\\ud83c\\udfc6":1}}', id="emoji-duplicate"),
))
def test_invalid_json_values_are_rejected_before_every_post_core(raw, raw_request, contract_api):
    raw = b'{"operation":"publish-request","persist":true,"title":"Contract",' + raw[1:]
    for path in POST_PATHS:
        _refused_before_core(raw_request(raw, path), contract_api)


@pytest.mark.parametrize("lengths,extra", (
    ((), ()),
    (("+2",), ()),
    (("0_2",), ()),
    ((" 2",), ()),
    (("2 ",), ()),
    (("\u0662",), ()),
    (("2, 2",), ()),
    (("2", "2"), ()),
    (("2", "3"), ()),
    (("2",), (("content-length", "2"),)),
    (("2",), (("Transfer-Encoding", "chunked"),)),
    (("2",), (("transfer-encoding", "identity"),)),
    (("2",), (("Transfer-Encoding", ""),)),
))
def test_ambiguous_or_invalid_framing_closes_without_any_core_call(
        lengths, extra, raw_request, contract_api):
    for path in POST_PATHS:
        answer = raw_request(b"{}", path, lengths=lengths, extra=extra)
        _refused_before_core(answer, contract_api)
        assert answer["closed"] is True
        assert answer["consumed"] == 0


@pytest.mark.parametrize("ascii_only", (True, False))
def test_finite_numbers_unicode_and_null_keep_their_values(ascii_only, raw_request, contract_api):
    frame = {"matches": [], "metadata": {"⚽ 🏆": [None, False, 0, -2, 1.5, 1e308, 1e-308]}}
    body = {"operation": "set-doc", "args": {"doc_key": "турнир", "frame": frame}}
    raw = json.dumps(body, ensure_ascii=ascii_only).encode("utf-8")
    answer = raw_request(raw, lengths=("0" + str(len(raw)),))
    assert answer["statusCode"] == 200
    contract_api.mutate.assert_called_once_with("set-doc", body["args"], EDITOR,
                                                persist=False, expect=None)


@pytest.mark.parametrize("field,values", (
    ("expect", (None, True, False, 0, -1, 1.0, "", "1.0", "1e1", [], {}, 2**63)),
    ("revision", (None, True, False, 0, -1, 1.0, "", "1.0", "1e1", [], {}, str(2**63))),
    ("legacy_id", (True, 0, -1, 1.0, "1.0", [], {})),
    ("title", (None, True, 1, [], {})),
    ("slug", (True, 1, [], {})),
    ("body_html", (True, 1, [], {})),
    ("source_format", (True, 1, [], {})),
    ("legacy_source", (True, 1, [], {})),
    ("view_url", (True, 1, [], {})),
    ("note", (True, 1, [], {})),
    ("legacy_metadata", (True, 1, "{}", [])),
))
def test_invalid_wiki_field_types_do_not_enter_the_mutators(
        field, values, raw_request, contract_api):
    for value in values:
        for path in POST_PATHS[2:]:
            raw = json.dumps({"title": "Статья", "expect": 1, "revision": 1,
                              field: value}).encode("utf-8")
            answer = raw_request(raw, path)
            _refused_before_core(answer, contract_api)
            assert field in answer["body"]["error"]


@pytest.mark.parametrize("revision", (1, "1", " +1 ", "\u0660\u0661"))
def test_wiki_integer_strings_optional_nulls_and_unicode_are_preserved(
        revision, raw_request, contract_api):
    body = {"title": "Статья 🏆", "body_html": None, "note": None,
            "legacy_source": None, "legacy_metadata": {"🏆": [None, False, 1.5, 1e308]},
            "legacy_id": None, "expect": revision, "revision": revision}
    raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
    for path in POST_PATHS[2:]:
        answer = raw_request(raw, path)
        assert answer["statusCode"] == 200, answer
    contract_api.wiki_create.assert_called_once_with(body, EDITOR)
    contract_api.wiki_save.assert_called_once_with("1", body, EDITOR, expect=revision)
    contract_api.wiki_restore.assert_called_once_with("1", revision, EDITOR, expect=revision)
    for name in ("wiki_publish", "wiki_delete", "wiki_recover"):
        getattr(contract_api, name).assert_called_once_with("1", EDITOR, expect=revision)


@pytest.mark.parametrize("length", (None, "не число", "1.5", "-1", str(serve.MAX_BODY + 1), "100"))
def test_invalid_length_returns_json_instead_of_escaping_the_local_handler(length, contract_api):
    answer, _ = matches("POST", "/api/edit", raw=b"{}", origin=OWN_ORIGIN,
                        extra={"Content-Length": length})
    assert answer["statusCode"] == 400
    assert answer["body"]["ok"] is False
    assert answer["headers"]["Access-Control-Allow-Origin"] == OWN_ORIGIN
    contract_api.mutate.assert_not_called()


def test_wiki_editor_is_also_server_owned(contract_api):
    body = {"title": "Статья", "editor": "чужая подпись"}
    answer, _ = matches("POST", "/api/wiki/articles", body=body)
    assert answer["statusCode"] == 200
    assert contract_api.wiki_create.call_args.args == (body, EDITOR)
    answer, _ = matches("POST", "/api/wiki/articles", body={"title": "Статья", "editor": []})
    assert answer["statusCode"] == 400
    assert "editor" in answer["body"]["error"]
    assert contract_api.wiki_create.call_count == 2


@pytest.fixture
def bound_db(db_path, monkeypatch):
    """Интеграционные проверки используют только отдельную копию рабочего среза."""
    monkeypatch.setattr(transport, "_bound", [""])
    transport.bind_database(db_path)
    return db_path


def test_string_false_does_not_change_database_or_journal(bound_db, find):
    match_id = find(SCOREFUL, what="матч с числами")
    before = bound_db.read_bytes()
    refused({"operation": "set-score", "args": {"match_id": match_id, "s1": 7, "s2": 2},
             "persist": "false"}, "persist")
    assert bound_db.read_bytes() == before, "невалидный persist изменил данные или журнал"


def test_default_mode_is_a_real_preview(bound_db, find):
    match_id = find(SCOREFUL, what="матч с числами")
    before = bound_db.read_bytes()
    answer, _ = matches("POST", "/api/edit", body={
        "operation": "set-score", "args": {"match_id": match_id, "s1": 7, "s2": 2}})
    assert answer["statusCode"] == 200
    assert answer["body"]["persisted"] is False
    assert answer["body"]["journal"] == []
    assert bound_db.read_bytes() == before


def test_wiki_keeps_integer_string_revisions_and_rejects_boolean(bound_db):
    created = served("POST", "/api/wiki/articles", body={"slug": "contract", "title": "Контракт"})
    assert created["statusCode"] == 200
    article_id = created["body"]["article"]["id"]
    path = f"/api/wiki/articles/{article_id}/save"
    before = bound_db.read_bytes()
    for value in (True, False, 1.0, [], {}):
        answer, _ = matches("POST", path, body={"expect": value, "body_html": "<p>нет</p>"})
        assert answer["statusCode"] == 400
        assert "expect" in answer["body"]["error"]
        assert bound_db.read_bytes() == before
    for send in (served, function):
        current = api.wiki_article(article_id, db_path=bound_db)["article"]["revision"]
        answer = send("POST", path, body={"expect": str(current), "body_html": "<p>да</p>"})
        assert answer["statusCode"] == 200
        assert answer["body"]["article"]["revision"] == current + 1
        assert answer["body"]["article"]["editor_name"] == EDITOR

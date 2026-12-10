"""Независимая финальная приёмка HTTP: байтовые заголовки, границы и вызовы ядра."""

import importlib.util
import io
import json
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock
from urllib.parse import quote

import pytest

ROOT = Path(__file__).resolve().parent.parent
ORIGIN = "https://review-http.example.test"
TOKEN = "http-final-synthetic-token"
EDITOR = "Независимый HTTP-проверяющий"
DEFAULT = object()
WIKI_ACTIONS = ("save", "publish", "restore", "delete", "recover")
POST_PATHS = ("/api/edit", "/api/locate", "/api/wiki/articles", *(
    f"/api/wiki/articles/1/{action}" for action in WIKI_ACTIONS
))


def _load(name, path, monkeypatch):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, module)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def boundary(monkeypatch):
    """Загрузить настоящие HTTP-классы без активных api/edit/store и без БД."""
    monkeypatch.setattr(sys, "path", list(sys.path))
    package = ModuleType("db")
    package.__path__ = [str(ROOT / "db")]
    api = ModuleType("db.api")
    api.DB_PATH = ROOT / "__final_review_no_database__.db"
    edit = ModuleType("db.edit")
    edit.EditError = type("EditError", (ValueError,), {})
    store = ModuleType("db.store")
    store.DB_PATH = api.DB_PATH
    store.is_pg = lambda _path: False
    store.connect = Mock(side_effect=AssertionError("Приёмка не открывает БД"))
    for name, module in (("db", package), ("db.api", api), ("db.edit", edit), ("db.store", store)):
        monkeypatch.setitem(sys.modules, name, module)
    package.api, package.edit, package.store = api, edit, store
    env = ModuleType("portal.env_file")
    values = {"NST_EDITOR_TOKEN": TOKEN, "NST_EDITOR_NAME": EDITOR, "NST_EDITOR_ORIGINS": ORIGIN}
    env.secret = lambda name, path=None: values.get(name, "")
    monkeypatch.setitem(sys.modules, "portal.env_file", env)
    serve = _load("db.serve", ROOT / "db/serve.py", monkeypatch)
    package.serve = serve
    hosted = _load("_final_review_hosted", ROOT / "api/handler.py", monkeypatch)
    calls = SimpleNamespace(**{
        name: Mock(return_value=[] if name == "locate" else {"ok": True})
        for name in ("mutate", "locate", "wiki_create", "wiki_save", "wiki_publish",
                     "wiki_restore", "wiki_delete", "wiki_recover")
    })
    serve.api = calls
    yield SimpleNamespace(serve=serve, hosted=hosted, calls=calls)
    store.connect.assert_not_called()


@pytest.fixture(params=("local", "hosted", "hosted-router"))
def channel(request):
    return request.param


def _ask(boundary, channel, body=None, *, raw=None, path="/api/edit", framing=DEFAULT,
         extra=(), authorize=True, origin=ORIGIN, full_request=False):
    """Разобрать настоящие HTTP-байты штатным parse_request, без listener и сокетов."""
    payload = raw if raw is not None else json.dumps(body, ensure_ascii=False).encode("utf-8")
    target = "/api/handler?nst_handle=" + quote(path, safe="") if channel == "hosted-router" else path
    fields = [b"Host: review-http.example.test", b"Content-Type: application/json"]
    if origin is not None:
        fields.append(b"Origin: " + origin.encode("ascii"))
    if authorize:
        fields.append(b"Authorization: Bearer " + TOKEN.encode("ascii"))
    fields.extend([b"Content-Length: " + str(len(payload)).encode("ascii")]
                  if framing is DEFAULT else framing)
    fields.extend(extra)
    wire = b"POST " + target.encode("ascii") + b" HTTP/1.1\r\n" + b"\r\n".join(fields) + b"\r\n\r\n" + payload
    cls = boundary.serve.Handler if channel == "local" else boundary.hosted.handler
    request = object.__new__(cls)
    request.rfile, request.wfile = io.BytesIO(wire), io.BytesIO()
    body_start = len(wire) - len(payload)
    if full_request:
        request.close_connection = True
        request.handle_one_request()
    else:
        request.raw_requestline = request.rfile.readline()
        assert request.parse_request(), "Синтаксис тестового запроса отклонён до do_POST"
        assert request.rfile.tell() == body_start
        # Принудительно открыто: проверяем решение framing-кода закрыть соединение,
        # а не наследуем закрытие от HTTP/1.0 по умолчанию в BaseHTTPRequestHandler.
        request.close_connection = False
        request.do_POST()
    headers, separator, response = request.wfile.getvalue().partition(b"\r\n\r\n")
    assert separator, "Обработчик не вернул HTTP-ответ"
    lines = headers.decode("latin-1").split("\r\n")
    return SimpleNamespace(
        status=int(lines[0].split()[1]), body=json.loads(response.decode("utf-8")),
        headers=dict(line.split(": ", 1) for line in lines[1:] if ": " in line),
        closed=request.close_connection, consumed=request.rfile.tell() - body_start,
        defects=request.headers.defects,
    )


def _reset(boundary):
    for call in vars(boundary.calls).values():
        call.reset_mock()


def _refused(boundary, answer, *, status=400, cors=True):
    called = {name: call.call_count for name, call in vars(boundary.calls).items() if call.called}
    assert answer.status == status, (answer.status, answer.body, called, answer.defects)
    assert answer.body["ok"] is False and answer.body["error"]
    assert answer.headers["Content-Type"] == "application/json; charset=utf-8"
    assert answer.headers["Cache-Control"] == "no-store"
    if cors:
        assert answer.headers["Access-Control-Allow-Origin"] == ORIGIN
        assert answer.headers["Vary"] == "Origin"
    else:
        assert "Access-Control-Allow-Origin" not in answer.headers
    assert not called, f"Отказ уже вызвал ядро: {called}"


@pytest.mark.parametrize("fragment", (
    b'"persist":false,"per\\u0073ist":true',
    b'"unused":{"x":[{"\\ud83c\\udfc6":0,"\xf0\x9f\x8f\x86":0}]}',
    b'"unused":{"x":{"\\u0000":0,"\\u0000":1}}',
    b'"unused":[{"a":"\\ud800x\\udc00"}]',
    b'"unused":[{"a":"\\udc00\\ud800"}]',
    b'"unused":[{"\\udfff":true}]',
    b'"unused":"\xf4\x90\x80\x80"',
    b'"unused":"\xc0\x80"',
    b'"unused":"\xed\xbf\xbf"',
    b'"unused":{"a":[1.7976931348623159e308]}',
    b'"unused":{"a":[-1.7976931348623159e308]}',
    b'"unused":{"a":[NaN]}',
    b'"unused":{"a":[Infinity]}',
    b'"unused":{"a":[-Infinity]}',
    b'"unused":' + b"9" * 5000,
))
def test_json_attacks_in_unused_fields_are_rejected_everywhere(boundary, channel, fragment):
    raw = b'{"operation":"publish-request","title":"Review","expect":1,"revision":1,' + fragment + b"}"
    for path in POST_PATHS:
        _reset(boundary)
        _refused(boundary, _ask(boundary, channel, raw=raw, path=path))


@pytest.mark.parametrize("raw", (
    b"\xef\xbb\xbf{}", b"{}\x00", b"{}{}", b'{"x":01}', b'{"x":+1}', b'{"x":.1}',
    b'{"x":1.}', b'{"x":1e}', b'{"x":"\n"}',
))
def test_non_json_documents_return_json_400(boundary, channel, raw):
    _refused(boundary, _ask(boundary, channel, raw=raw, path="/api/locate"))


def test_decoder_recursion_failure_returns_json_400(boundary, channel, monkeypatch):
    """Глубина сама по себе законна; инъекция проверяет обработку именно RecursionError."""
    document = '{"x":[[[0]]]}'
    original = json.loads

    def decode(value, *args, **kwargs):
        if value == document:
            raise RecursionError("Тестовый отказ JSON-декодера по глубине")
        return original(value, *args, **kwargs)

    monkeypatch.setattr(boundary.serve.json, "loads", decode)
    _refused(boundary, _ask(boundary, channel, raw=document.encode("utf-8"), path="/api/locate"))


@pytest.mark.parametrize("framing", (
    (), (b"content-length: 2", b"CONTENT-LENGTH: 2"),
    (b"Content-Length: 2,2",), (b"Content-Length: 2\t",),
    (b"Content-Length: 2\r\n\t2",), (b"Content-Length: 2\x00",),
    (b"Content-Length: \xb2",), (b"Content-Length: " + b"9" * 5000,),
    (b"Content-Length: 2", b"TrAnSfEr-EnCoDiNg: chunked"),
    (b"Content-Length: 2", b"Transfer-Encoding:"),
    (b"Transfer-Encoding: identity",),
))
def test_wire_framing_rejects_without_reading_body(boundary, channel, framing):
    for path in POST_PATHS:
        _reset(boundary)
        answer = _ask(boundary, channel, raw=b"{}", path=path, framing=framing)
        _refused(boundary, answer)
        assert answer.closed is True
        assert answer.consumed == 0


@pytest.mark.parametrize("bad_header", (
    b"Content-Length : 999", b"Content-Length\t: 999",
    b"Transfer-Encoding : chunked", b"Transfer-Encoding\t: chunked",
))
def test_ambiguous_wire_field_names_do_not_hide_framing(boundary, channel, bad_header):
    """RFC 9112: whitespace до двоеточия не должен скрыть второй CL или TE от проверки."""
    raw = b'{"operation":"publish-request","persist":true}'
    answer = _ask(boundary, channel, raw=raw, extra=(bad_header,), full_request=True)
    _refused(boundary, answer)
    assert answer.closed is True
    assert answer.consumed == 0


@pytest.mark.parametrize("raw", (b"", b"{", b'{}', b'{"title":"Review"}'))
def test_truncated_body_closes_every_route_before_core(boundary, channel, raw):
    for path in POST_PATHS:
        _reset(boundary)
        framing = (b"Content-Length: " + str(len(raw) + 1).encode("ascii"),)
        answer = _ask(boundary, channel, raw=raw, path=path, framing=framing)
        _refused(boundary, answer)
        assert answer.closed is True
        assert answer.consumed == len(raw)


def _padded(body, target):
    """Достичь точной байтовой границы, не путая UTF-8-байты с числом символов."""
    document = {**body, "padding": ""}
    available = target - len(json.dumps(document, ensure_ascii=False).encode("utf-8"))
    assert available >= 0
    document["padding"] = "я" * (available // 2) + "x" * (available % 2)
    raw = json.dumps(document, ensure_ascii=False).encode("utf-8")
    assert len(raw) == target
    return raw


def test_byte_limits_include_exact_boundary_and_wiki_router(boundary, channel):
    for path in POST_PATHS:
        limit = boundary.serve.WIKI_MAX_BODY if path.startswith("/api/wiki") else boundary.serve.MAX_BODY
        body = {"operation": "publish-request", "title": "Статья", "revision": 1,
                "expect": 1 if path.startswith("/api/wiki") else None}
        for size, expected in ((limit, 200), (limit + 1, 400)):
            _reset(boundary)
            raw = _padded(body, size)
            answer = _ask(boundary, channel, raw=raw, path=path)
            assert answer.status == expected, (path, size, answer.body)
            if expected == 400:
                _refused(boundary, answer)
                assert answer.closed is True and answer.consumed == 0
            else:
                assert sum(call.call_count for call in vars(boundary.calls).values()) == 1
                assert answer.consumed == limit


@pytest.mark.parametrize("field", ("expect", "revision", "legacy_id"))
def test_wiki_numeric_corner_cases_are_refused_before_mutators(boundary, channel, field):
    for value in ("+", "-", "²", "Ⅰ", "1_0", "0x10", "1\x00", "1\u200b", "-0", "+0",
                  "9" * 5000, str(2**63), -(2**63), True, 1e308):
        for path in POST_PATHS[2:]:
            _reset(boundary)
            body = {"title": "Статья", "expect": 1, "revision": 1, field: value}
            _refused(boundary, _ask(boundary, channel, body, path=path))


@pytest.mark.parametrize("field", (
    "title", "slug", "body_html", "source_format", "legacy_source", "view_url", "note",
    "legacy_metadata", "editor",
))
def test_wiki_present_fields_have_strict_types_on_every_action(boundary, channel, field):
    values = (False, True, 0, 1.5, [], ["текст"], "{}") if field == "legacy_metadata" else (
        False, True, 0, 1.5, [], {}, {"текст": "не строка"})
    if field in ("title", "editor"):
        values = (*values, None)
    for value in values:
        for path in POST_PATHS[2:]:
            _reset(boundary)
            body = {"title": "Статья", "expect": 1, "revision": 1, field: value}
            answer = _ask(boundary, channel, body, path=path)
            _refused(boundary, answer)
            assert field in answer.body["error"]


def test_all_known_scalar_args_are_checked_even_when_unused(boundary, channel):
    """Невалидное известное поле не прячется в операции без обязательных args."""
    integer_fields = ("match_id", "task_id", "player_id", "keep_id", "drop_id", "s1", "s2", "pk1", "pk2")
    text_fields = ("doc_key", "title", "kind", "nick", "season", "tour", "league", "stage",
                   "played_on", "source_date_raw", "source", "source_ref", "source_locator",
                   "source_page", "source_text", "note", "url", "reason", "decision", "outcome",
                   "task_expect", "video_url", "phase")
    for fields, values in ((integer_fields, (True, False, 1.0, "1", 2**63, [], {})),
                           (text_fields, (False, 0, 1.5, [], {})),
                           (("rated", "playoff", "from_report", "confirmed"), ("false", 0, [], {}))):
        for field in fields:
            for value in values:
                _reset(boundary)
                body = {"operation": "publish-request", "persist": True, "args": {field: value}}
                answer = _ask(boundary, channel, body)
                _refused(boundary, answer)
                assert field in answer.body["error"]


def test_late_invalid_review_game_never_reaches_batch_mutator(boundary, channel):
    valid = {"sides": ["А", "Б"], "season": "Сезон 1", "s1": 1, "s2": 0}
    for invalid in ({"pk1": "1"}, {"task_id": False}, {"links": [None]},
                    {"confirmed": None}, {"frame": []}, {"source_text": 0}):
        _reset(boundary)
        body = {"operation": "review-task", "persist": True, "args": {
            "task_id": 1, "decision": "save", "note": "Сверено",
            "games": [valid, valid, {**valid, **invalid}]}}
        _refused(boundary, _ask(boundary, channel, body))


def test_strict_edit_scalars_and_missing_required_args(boundary, channel):
    for field, values in {
        "persist": ("False", "0", "null", 0.0, -1, None, [True]),
        "args": (False, 0.0, "{}", [], None),
        "operation": (True, 1.0, [], {}, None, "unknown"),
        "expect": (True, 1, 1.0, {}, [], "\t\n"),
        "editor": (True, 1, {}, [], None),
    }.items():
        for value in values:
            _reset(boundary)
            body = {"operation": "publish-request", "args": {}, "persist": True, field: value}
            _refused(boundary, _ask(boundary, channel, body))
    for operation, required in boundary.serve.REQUIRED_ARGS.items():
        for field in required:
            _reset(boundary)
            body = {"operation": operation, "args": {key: "placeholder" for key in required if key != field}}
            answer = _ask(boundary, channel, body)
            _refused(boundary, answer)
            assert field in answer.body["error"]


def test_auth_and_origin_reject_before_reading_malformed_body(boundary, channel):
    for authorize, origin, status, cors in ((False, ORIGIN, 401, True),
                                          (True, "https://foreign.example.test", 403, False)):
        answer = _ask(boundary, channel, raw=b"\xff", framing=(), authorize=authorize, origin=origin)
        _refused(boundary, answer, status=status, cors=cors)
        assert answer.consumed == 0


@pytest.mark.parametrize("revision", (2**63 - 1, "9223372036854775807", " +0001 ", "\u0661", "\uff11"))
def test_compatible_wiki_revisions_and_optional_nulls_pass_unchanged(boundary, channel, revision):
    body = {"title": "Статья 🏆", "editor": "Подмена", "slug": None, "body_html": None,
            "source_format": None, "legacy_source": None, "legacy_metadata": None,
            "view_url": None, "note": None, "expect": revision, "revision": revision,
            "legacy_id": revision}
    for path in POST_PATHS[2:]:
        _reset(boundary)
        answer = _ask(boundary, channel, body, path=path)
        assert answer.status == 200, answer.body
        if path.endswith("/articles"):
            boundary.calls.wiki_create.assert_called_once_with(body, EDITOR)
        elif path.endswith("/save"):
            boundary.calls.wiki_save.assert_called_once_with("1", body, EDITOR, expect=revision)
        elif path.endswith("/restore"):
            boundary.calls.wiki_restore.assert_called_once_with("1", revision, EDITOR, expect=revision)
        else:
            getattr(boundary.calls, "wiki_" + path.rsplit("/", 1)[1]).assert_called_once_with(
                "1", EDITOR, expect=revision)


def test_valid_unicode_scalar_boundaries_and_finite_numbers_are_unchanged(boundary, channel):
    metadata = {"\x00\u07ff\u0800\ud7ff\ue000\uffff\U0010ffff🏆": [
        "е\u0308", "ё", None, False, True, 0, -(2**63), 2**63 - 1,
        -0.0, 5e-324, 1.7976931348623157e308, 1e-9999]}
    body = {"operation": "set-doc", "args": {"doc_key": "турнир", "frame": {"metadata": metadata}}}
    for ascii_only in (True, False):
        _reset(boundary)
        raw = json.dumps(body, ensure_ascii=ascii_only).encode("utf-8")
        framing = (b"Content-Length:\t 000" + str(len(raw)).encode("ascii"),)
        answer = _ask(boundary, channel, raw=raw, framing=framing)
        assert answer.status == 200, answer.body
        boundary.calls.mutate.assert_called_once_with("set-doc", body["args"], EDITOR,
                                                     persist=False, expect=None)


def test_all_edit_operations_keep_their_valid_argument_values(boundary, channel):
    """Независимая положительная матрица не допускает запрета операций ради строгих типов."""
    cases = {
        "add-video": {"match_id": 1, "url": "https://example.test/video"},
        "set-score": {"match_id": 1, "s1": 0, "s2": 2**63 - 1},
        "set-players": {"match_id": 1, "sides": ["А", "Б & В"]},
        "set-source": {"match_id": 1, "note": None, "links": [["video", "https://example.test"]]},
        "set-place": {"match_id": 1, "tour": "", "league": None, "stage": "Финал"},
        "set-date": {"match_id": 1, "played_on": None, "source_date_raw": "2026 год"},
        "set-phase": {"match_id": 1, "phase": "overtime_penalties", "playoff": None},
        "set-provenance": {"match_id": 1, "source": "editor", "source_ref": "строка",
                           "source_locator": None, "source_page": "1", "source_text": "Протокол"},
        "set-rating": {"match_id": 1, "rated": False},
        "rate-scope": {"doc_key": "турнир", "rated": True},
        "add-match": {"doc_key": "турнир", "sides": ["А", "Б"], "s1": None, "s2": None,
                      "playoff": False, "links": [], "note": ""},
        "add-tournament": {"doc_key": "турнир", "title": "Турнир", "kind": "team", "frame": {}},
        "set-doc": {"doc_key": "турнир", "title": None, "frame": {"matches": []}},
        "drop-match": {"match_id": 1}, "drop-tournament": {"doc_key": "турнир"},
        "rename-player": {"player_id": 1, "nick": "Игрок"},
        "merge-player": {"keep_id": 1, "drop_id": 2},
        "void": {"match_id": 1, "reason": None}, "unvoid": {"match_id": 1},
        "unhide": {"match_id": 1}, "publish-request": {"note": "Сверено"},
        "undo": {"what": 2**63 - 1},
        "review-task": {"task_id": 1, "decision": "save", "note": "Сверено", "games": [
            {"sides": ["А", "Б"], "s1": 1, "s2": 0, "from_report": True, "confirmed": False}]},
        "review-existing": {"task_id": 1, "match_id": 1, "outcome": "regular", "note": "Сверено",
                            "s1": 0, "s2": 0, "pk1": None, "pk2": None, "task_expect": "версия"},
    }
    assert set(cases) == set(boundary.serve.OPERATIONS)
    for operation, args in cases.items():
        _reset(boundary)
        body = {"operation": operation, "args": args, "persist": True,
                "expect": "ревизия", "editor": "Подмена"}
        answer = _ask(boundary, channel, body)
        assert answer.status == 200, (operation, answer.body)
        boundary.calls.mutate.assert_called_once_with(operation, args, EDITOR,
                                                     persist=True, expect="ревизия")


def test_preview_persist_null_semantics_and_zero_body_remain_compatible(boundary, channel):
    args = {"match_id": 2**63 - 1, "note": None, "links": None}
    for sent, persist in (({}, False), ({"persist": False}, False), ({"persist": True}, True)):
        _reset(boundary)
        body = {"operation": "set-source", "args": args, "editor": "Подмена", "expect": None, **sent}
        answer = _ask(boundary, channel, body)
        assert answer.status == 200, answer.body
        boundary.calls.mutate.assert_called_once_with("set-source", args, EDITOR,
                                                     persist=persist, expect=None)
    _reset(boundary)
    answer = _ask(boundary, channel, raw=b"", path="/api/locate")
    assert answer.status == 200
    boundary.calls.locate.assert_called_once_with("", "", season=None, tour=None, score=None,
                                                 include_hidden=False)
    _reset(boundary)
    answer = _ask(boundary, channel, raw=b"", path="/api/wiki/articles/1/save")
    assert answer.status == 200
    boundary.calls.wiki_save.assert_called_once_with("1", {}, EDITOR, expect=None)

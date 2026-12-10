"""Независимые HTTP-проверки R1: настоящее лицо сервера, заглушки вместо БД и секретов."""

import importlib.util
import io
import json
import math
import sys
from email.message import Message
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock
from urllib.parse import quote

import pytest


ROOT = Path(__file__).resolve().parent.parent
ORIGIN = "https://archive.example.test"
EDITOR = "Серверный проверяющий R1"
DUMMY = "r1-synthetic-not-a-secret"
MISSING = object()


def _load(name, path, monkeypatch):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, module)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def transport(monkeypatch):
    """Не импортировать активное ядро api/edit и не открывать ни одной базы."""
    monkeypatch.setattr(sys, "path", list(sys.path))
    package = ModuleType("db")
    package.__path__ = [str(ROOT / "db")]
    api = ModuleType("db.api")
    api.DB_PATH = ROOT / "__r1_database_access_forbidden__.db"
    edit = ModuleType("db.edit")
    edit.EditError = type("EditError", (ValueError,), {})
    store = ModuleType("db.store")
    store.DB_PATH = api.DB_PATH
    store.is_pg = lambda path: False
    store.connect = Mock(side_effect=AssertionError("R1: доступ к БД запрещён"))
    for name, module in (("db", package), ("db.api", api), ("db.edit", edit), ("db.store", store)):
        monkeypatch.setitem(sys.modules, name, module)
    package.api, package.edit, package.store = api, edit, store
    env = ModuleType("portal.env_file")
    values = {"NST_EDITOR_TOKEN": DUMMY, "NST_EDITOR_NAME": EDITOR, "NST_EDITOR_ORIGINS": ORIGIN}
    env.secret = lambda name, path=None: values.get(name, "")
    monkeypatch.setitem(sys.modules, "portal.env_file", env)
    serve = _load("db.serve", ROOT / "db/serve.py", monkeypatch)
    package.serve = serve
    hosted = _load("_r1_actual_hosted_handler", ROOT / "api/handler.py", monkeypatch)
    calls = SimpleNamespace(
        mutate=Mock(side_effect=lambda *a, **kw: {"ok": True, "persisted": kw["persist"]}),
        locate=Mock(return_value=[]),
        wiki_create=Mock(return_value={}), wiki_save=Mock(return_value={}),
        wiki_publish=Mock(return_value={}), wiki_restore=Mock(return_value={}),
        wiki_delete=Mock(return_value={}), wiki_recover=Mock(return_value={}),
    )
    serve.api = calls
    yield SimpleNamespace(serve=serve, hosted=hosted, calls=calls)
    store.connect.assert_not_called()


@pytest.fixture(params=("local", "vps", "vps-router"))
def channel(request):
    return request.param


def _ask(transport, channel, body=None, *, raw=None, path="/api/edit", length=MISSING, extra=()):
    """Вызвать реальный do_POST с буферами; дубли заголовков намеренно сохраняются."""
    payload = raw if raw is not None else json.dumps(body, ensure_ascii=True).encode("utf-8")
    cls = transport.serve.Handler if channel == "local" else transport.hosted.handler
    request = object.__new__(cls)
    request.command, request.request_version = "POST", "HTTP/1.1"
    request.path = "/api/handler?nst_handle=" + quote(path, safe="") if channel == "vps-router" else path
    request.requestline = f"POST {request.path} HTTP/1.1"
    request.close_connection = True
    request.headers = Message()
    for key, value in (("Host", "archive.example.test"), ("Origin", ORIGIN),
                       ("Authorization", "Bearer " + DUMMY),
                       ("Content-Type", "application/json; charset=utf-8")):
        request.headers[key] = value
    if length is MISSING:
        length = str(len(payload))
    if length is not None:
        request.headers["Content-Length"] = length
    for key, value in extra:
        request.headers[key] = value
    request.rfile, request.wfile = io.BytesIO(payload), io.BytesIO()
    request.do_POST()
    head, _, response = request.wfile.getvalue().partition(b"\r\n\r\n")
    lines = head.decode("latin-1").split("\r\n")
    headers = dict(line.split(": ", 1) for line in lines[1:] if ": " in line)
    return SimpleNamespace(status=int(lines[0].split()[1]), headers=headers,
                           body=json.loads(response.decode("utf-8")))


def _reset(transport):
    for method in vars(transport.calls).values():
        method.reset_mock()


def _refused(transport, answer):
    calls = {name: method.call_count for name, method in vars(transport.calls).items() if method.called}
    assert answer.status == 400, f"HTTP {answer.status}; вызовы ядра: {calls}; ответ: {answer.body}"
    assert answer.body["ok"] is False and answer.body["error"]
    assert answer.headers["Content-Type"] == "application/json; charset=utf-8"
    assert answer.headers["Access-Control-Allow-Origin"] == ORIGIN
    assert not calls, f"Валидационный отказ уже вызвал ядро: {calls}"


def test_r1_shallow_types_refused_before_any_core_call(transport, channel):
    base = {"operation": "publish-request", "args": {}, "persist": True}
    invalid = {
        "persist": ("false", "true", "", 0, 1, None, [], {}, [False]),
        "args": (None, False, 0, "", "{}", [], [{}]),
        "operation": (None, False, 1, [], {}),
        "expect": (False, True, 0, 1.0, [], {}, "", " \t"),
        "editor": (None, True, 1, [], {}),
    }
    for field, values in invalid.items():
        for value in values:
            _reset(transport)
            _refused(transport, _ask(transport, channel, {**base, field: value}))


def test_r1_nested_types_refused_before_any_core_call(transport, channel):
    cases = [
        ("set-score", {"match_id": True, "s1": 1, "s2": 0}),
        ("set-score", {"match_id": 1, "s1": False, "s2": 0}),
        ("set-score", {"match_id": 2**63, "s1": 1, "s2": 0}),
        ("set-source", {"match_id": 1, "links": [["video", ["https://example.test"]]]}),
        ("set-source", {"match_id": 1, "links": {"video": "https://example.test"}}),
        ("set-players", {"match_id": 1, "sides": [["А"], "Б"]}),
        ("set-rating", {"match_id": 1, "rated": "false"}),
        ("set-phase", {"match_id": 1, "playoff": 0}),
        ("set-doc", {"doc_key": "r1", "frame": []}),
        ("undo", {"what": ["last"]}),
    ]
    games = [None, {}, [None], [{"match_id": "1"}], [{"s1": True}],
             [{"confirmed": "true"}], [{"from_report": 1}], [{"links": [["video", {}]]}],
             [{"sides": ["А & Б", {"nick": "В"}]}], [{"frame": []}]]
    for value in games:
        cases.append(("review-task", {"task_id": 1, "decision": "save", "note": "Сверено", "games": value}))
    for operation, args in cases:
        _reset(transport)
        _refused(transport, _ask(transport, channel, {"operation": operation, "args": args, "persist": True}))


def test_r1_bad_json_and_truncated_length_return_cors_400(transport, channel):
    for raw in (b"", b"{} trailing", b"[]", b"null", b"false", b"\xff", b"{\xc0\xaf}",
                b'{"operation":"publish-request","args":{"note":NaN}}',
                b'{"operation":"publish-request","args":{"note":Infinity}}',
                b"[" * 1200 + b"]" * 1200):
        _reset(transport)
        _refused(transport, _ask(transport, channel, raw=raw))
    for length in (None, "", "word", "1.5", "-1", str(transport.serve.MAX_BODY + 1), "100"):
        _reset(transport)
        _refused(transport, _ask(transport, channel, raw=b"{}", length=length))


def test_r1_locate_types_are_strict(transport, channel):
    for value in (None, "false", 0, [], {}):
        _reset(transport)
        _refused(transport, _ask(transport, channel, {"include_hidden": value}, path="/api/locate"))
    for field in ("a", "b", "p1", "p2", "season", "tour", "score"):
        _reset(transport)
        _refused(transport, _ask(transport, channel, {field: {"nested": []}}, path="/api/locate"))


def test_r1_default_preview_and_server_editor_are_preserved(transport, channel):
    for sent, expected in (({}, False), ({"persist": False}, False), ({"persist": True}, True)):
        _reset(transport)
        answer = _ask(transport, channel, {"operation": "publish-request", "editor": "Подмена", **sent})
        assert answer.status == 200 and answer.body["persisted"] is expected
        transport.calls.mutate.assert_called_once_with("publish-request", {}, EDITOR, persist=expected, expect=None)
    for path, name in (("/api/wiki/articles", "wiki_create"),
                       ("/api/wiki/articles/1/save", "wiki_save")):
        _reset(transport)
        _refused(transport, _ask(transport, channel, {"editor": []}, path=path))
        answer = _ask(transport, channel, {"title": "Проверка", "editor": "Подмена"}, path=path)
        assert answer.status == 200
        assert EDITOR in getattr(transport.calls, name).call_args.args


def test_r1_valid_utf8_and_paired_surrogates_remain_supported(transport, channel):
    note = "Сверено с источником ⚽ 🏆"
    for ascii_only in (True, False):
        _reset(transport)
        body = {"operation": "publish-request", "args": {"note": note}, "persist": False}
        answer = _ask(transport, channel, raw=json.dumps(body, ensure_ascii=ascii_only).encode("utf-8"))
        assert answer.status == 200
        transport.calls.mutate.assert_called_once_with("publish-request", {"note": note}, EDITOR,
                                                       persist=False, expect=None)


@pytest.mark.parametrize("encoding", ("utf-16", "utf-16-le", "utf-16-be", "utf-32", "utf-32-le", "utf-32-be"))
def test_r1_non_utf8_json_must_not_reach_mutator(transport, channel, encoding):
    raw = json.dumps({"operation": "publish-request", "persist": True}).encode(encoding)
    _refused(transport, _ask(transport, channel, raw=raw))


@pytest.mark.parametrize("note", (b"\xed\xa0\x80", b"\\ud800", b"\\udfff"),
                         ids=("raw-utf8-surrogate", "escaped-high-surrogate", "escaped-low-surrogate"))
def test_r1_invalid_unicode_must_not_reach_mutator(transport, channel, note):
    raw = b'{"operation":"publish-request","persist":true,"args":{"note":"' + note + b'"}}'
    _refused(transport, _ask(transport, channel, raw=raw))


def test_r1_invalid_unicode_in_nested_keys_must_not_reach_mutator(transport, channel):
    raw = (b'{"operation":"set-doc","persist":true,"args":{"doc_key":"r1",'
           b'"frame":{"matches":[],"metadata":{"\\ud800":"value"}}}}')
    _refused(transport, _ask(transport, channel, raw=raw))


@pytest.mark.parametrize("kind", ("conflicting-length", "transfer-encoding", "plus-length", "underscore-length"))
def test_r1_ambiguous_or_non_decimal_framing_is_refused(transport, channel, kind):
    raw = b'{"operation":"publish-request","persist":true}'
    length, extra = str(len(raw)), ()
    if kind == "conflicting-length":
        extra = (("Content-Length", str(len(raw) + 1)),)
    elif kind == "transfer-encoding":
        extra = (("Transfer-Encoding", "chunked"),)
    elif kind == "plus-length":
        length = "+" + length
    else:
        length = "0_" + length
    _refused(transport, _ask(transport, channel, raw=raw, length=length, extra=extra))


def test_r1_json_exponent_must_not_create_nested_infinity(transport, channel):
    raw = (b'{"operation":"set-doc","persist":true,"args":{"doc_key":"r1",'
           b'"frame":{"matches":[],"metadata":{"value":1e9999}}}}')
    answer = _ask(transport, channel, raw=raw)
    if answer.status == 400:
        _refused(transport, answer)
    else:
        assert answer.status == 200
        forwarded = transport.calls.mutate.call_args.args[1]["frame"]["metadata"]["value"]
        assert not isinstance(forwarded, float) or math.isfinite(forwarded), "В ядро передан Infinity вместо JSON-числа"

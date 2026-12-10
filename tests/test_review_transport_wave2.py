"""Независимая HTTP/1.1 приёмка дефектов framing до маршрутизации POST."""

import email.errors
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
ORIGIN = "https://http-framing-wave2.example.test"
TOKEN = "synthetic-wave2-framing-token"
EDITOR = "Независимый HTTP-проверяющий, волна 2"
CHANNELS = ("local", "hosted", "hosted-router")
POST_PATHS = (
    "/api/edit",
    "/api/locate",
    "/api/wiki/articles",
    "/api/wiki/articles/1/save",
    "/api/wiki/articles/1/publish",
    "/api/wiki/articles/1/restore",
    "/api/wiki/articles/1/delete",
    "/api/wiki/articles/1/recover",
)
BAD_HEADERS = (
    b"Content-Length : 999",
    b"Content-Length\t: 999",
    b"Transfer-Encoding : chunked",
    b"Transfer-Encoding\t: chunked",
)


def _load(name, path, monkeypatch):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, module)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def boundary(monkeypatch):
    """Загрузить реальные HTTP-модули с ловушками вместо БД и доменного ядра."""
    monkeypatch.setattr(sys, "path", list(sys.path))
    package = ModuleType("db")
    package.__path__ = [str(ROOT / "db")]
    api = ModuleType("db.api")
    api.DB_PATH = ROOT / "__wave2_framing_database_forbidden__.db"
    edit = ModuleType("db.edit")
    edit.EditError = type("EditError", (ValueError,), {})
    store = ModuleType("db.store")
    store.DB_PATH = api.DB_PATH
    store.is_pg = lambda _path: False
    store.connect = Mock(side_effect=AssertionError("Независимая проба не открывает БД"))
    for name, module in (("db", package), ("db.api", api), ("db.edit", edit),
                         ("db.store", store)):
        monkeypatch.setitem(sys.modules, name, module)
    package.api, package.edit, package.store = api, edit, store

    env = ModuleType("portal.env_file")
    values = {"NST_EDITOR_TOKEN": TOKEN, "NST_EDITOR_NAME": EDITOR,
              "NST_EDITOR_ORIGINS": ORIGIN}
    env.secret = lambda name, path=None: values.get(name, "")
    monkeypatch.setitem(sys.modules, "portal.env_file", env)

    serve = _load("db.serve", ROOT / "db/serve.py", monkeypatch)
    package.serve = serve
    hosted = _load("_wave2_actual_hosted_handler", ROOT / "api/handler.py", monkeypatch)
    calls = SimpleNamespace(**{
        name: Mock(return_value=[] if name == "locate" else {"ok": True})
        for name in ("mutate", "locate", "wiki_create", "wiki_save", "wiki_publish",
                     "wiki_restore", "wiki_delete", "wiki_recover")
    })
    serve.api = calls
    yield SimpleNamespace(serve=serve, hosted=hosted, calls=calls, store=store)
    store.connect.assert_not_called()


class _Input(io.BytesIO):
    """Отличить чтение тела от штатного чтения строк HTTP-заголовков."""

    def __init__(self, wire):
        super().__init__(wire)
        self.body_reads = []

    def read(self, size=-1):
        self.body_reads.append(size)
        return super().read(size)


def _request(boundary, channel, path, *, raw, content_length=None, extra_headers=(), defect=None):
    """Пройти настоящий handle_one_request и parse_request на HTTP/1.1 байтах."""
    target = ("/api/handler?nst_handle=" + quote(path, safe="")
              if channel == "hosted-router" else path)
    headers = [
        b"Host: " + ORIGIN.removeprefix("https://").encode("ascii"),
        b"Content-Type: application/json",
        b"Origin: " + ORIGIN.encode("ascii"),
        b"Authorization: Bearer " + TOKEN.encode("ascii"),
    ]
    if content_length is None:
        content_length = b"Content-Length: " + str(len(raw)).encode("ascii")
    headers.extend((content_length, *extra_headers))
    wire = (b"POST " + target.encode("ascii") + b" HTTP/1.1\r\n"
            + b"\r\n".join(headers) + b"\r\n\r\n" + raw)

    parent = boundary.serve.Handler if channel == "local" else boundary.hosted.handler
    cls = type("Wave2HTTP11Handler", (parent,), {"protocol_version": "HTTP/1.1"})
    parse_request = cls.parse_request

    def record_parse(request):
        parsed = parse_request(request)
        assert parsed, "Штатный HTTP-парсер должен дойти до POST-обработчика"
        request.parsed_closed = request.close_connection
        request.headers_end = request.rfile.tell()
        if defect is not None:
            request.headers.defects.append(defect)
        return parsed

    cls.parse_request = record_parse

    request = object.__new__(cls)
    request.rfile, request.wfile = _Input(wire), io.BytesIO()
    request.close_connection = True
    body_start = len(wire) - len(raw)
    request.handle_one_request()
    assert request.headers_end == body_start
    assert request.parsed_closed is False, "HTTP/1.1-парсер сам не закрыл соединение"

    head, separator, response_body = request.wfile.getvalue().partition(b"\r\n\r\n")
    assert separator, "Обработчик не вернул HTTP-ответ"
    lines = head.decode("latin-1").split("\r\n")
    return SimpleNamespace(
        status=int(lines[0].split()[1]),
        headers=dict(line.split(": ", 1) for line in lines[1:] if ": " in line),
        body=json.loads(response_body.decode("utf-8")),
        closed=request.close_connection,
        consumed=request.rfile.tell() - body_start,
        body_reads=request.rfile.body_reads,
        defects=request.headers.defects,
        request_version=request.request_version,
    )


def _assert_rejected(boundary, answer):
    called = {name: call.call_count for name, call in vars(boundary.calls).items() if call.called}
    assert answer.request_version == "HTTP/1.1"
    assert answer.defects, "Случай обязан пройти через реально отмеченный дефект парсера"
    assert answer.status == 400, (answer.status, answer.body, called)
    assert answer.body["ok"] is False and answer.body["error"]
    assert answer.headers["Content-Type"] == "application/json; charset=utf-8"
    assert answer.headers["Cache-Control"] == "no-store"
    assert answer.headers["Access-Control-Allow-Origin"] == ORIGIN
    assert answer.headers["Vary"] == "Origin"
    assert answer.closed is True
    assert answer.consumed == 0
    assert answer.body_reads == []
    assert not called, f"Framing-отказ дошёл до доменного ядра: {called}"


@pytest.mark.parametrize("channel", CHANNELS)
@pytest.mark.parametrize("path", POST_PATHS)
@pytest.mark.parametrize("bad_header", BAD_HEADERS)
def test_wire_parser_defects_are_rejected_before_every_post_route(
        boundary, channel, path, bad_header):
    """Дефектные CL/TE отвергаются до тела и ядра для edit, locate и каждой wiki POST-ручки."""
    body = b'{"operation":"publish-request","persist":true}'
    answer = _request(boundary, channel, path, raw=body, extra_headers=(bad_header,))
    assert any(type(item).__name__ == "MissingHeaderBodySeparatorDefect"
               for item in answer.defects)
    _assert_rejected(boundary, answer)


@pytest.mark.parametrize("channel", CHANNELS)
@pytest.mark.parametrize("path", POST_PATHS)
def test_any_email_parser_defect_is_rejected_before_every_post_route(boundary, channel, path):
    """Проверяется общий барьер для другого класса дефекта, а не имя одной ошибки."""
    defect = email.errors.InvalidHeaderDefect("синтетический дополнительный дефект заголовка")
    body = b'{"operation":"publish-request","persist":true}'
    answer = _request(boundary, channel, path, raw=body, defect=defect)
    assert answer.defects == [defect]
    _assert_rejected(boundary, answer)


@pytest.mark.parametrize("channel", CHANNELS)
@pytest.mark.parametrize("content_length", ("обычная", "нижний-регистр", "OWS-и-ноли"))
def test_valid_parsed_content_length_forms_remain_supported(boundary, channel, content_length):
    """Оставляем штатные case-insensitive имена и допустимые OWS/нули без расширения framing."""
    body = b'{"operation":"publish-request","persist":false}'
    size = str(len(body)).encode("ascii")
    if content_length == "обычная":
        header = b"Content-Length: " + size
    elif content_length == "нижний-регистр":
        header = b"content-length: " + size
    else:
        header = b"cOnTeNt-LeNgTh:\t 00" + size

    answer = _request(boundary, channel, "/api/edit", raw=body, content_length=header,
                      extra_headers=(b"Accept: application/json",))
    assert answer.request_version == "HTTP/1.1"
    assert answer.defects == []
    assert answer.status == 200, answer.body
    assert answer.headers["Content-Type"] == "application/json; charset=utf-8"
    assert answer.headers["Cache-Control"] == "no-store"
    assert answer.headers["Access-Control-Allow-Origin"] == ORIGIN
    assert answer.headers["Vary"] == "Origin"
    assert answer.closed is False
    assert answer.consumed == len(body)
    assert answer.body_reads == [len(body)]
    boundary.calls.mutate.assert_called_once_with(
        "publish-request", {}, EDITOR, persist=False, expect=None)
    for name in ("locate", "wiki_create", "wiki_save", "wiki_publish", "wiki_restore",
                 "wiki_delete", "wiki_recover"):
        getattr(boundary.calls, name).assert_not_called()


@pytest.mark.parametrize("channel", CHANNELS)
def test_valid_zero_length_locate_keeps_empty_json_compatibility(boundary, channel):
    """Штатный Content-Length: 0 не спутан с отказом без чтения дефектного тела."""
    answer = _request(boundary, channel, "/api/locate", raw=b"",
                      content_length=b"Content-Length: 0")
    assert answer.request_version == "HTTP/1.1"
    assert answer.defects == []
    assert answer.status == 200, answer.body
    assert answer.closed is False
    assert answer.consumed == 0
    assert answer.body_reads == [0]
    boundary.calls.locate.assert_called_once_with(
        "", "", season=None, tour=None, score=None, include_hidden=False)
    for name in ("mutate", "wiki_create", "wiki_save", "wiki_publish", "wiki_restore",
                 "wiki_delete", "wiki_recover"):
        getattr(boundary.calls, name).assert_not_called()

"""Регрессии HTTP framing: дефектный разбор не должен доходить до тела или ядра."""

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
ORIGIN = "https://framing-regression.example.test"
TOKEN = "synthetic-framing-token"
WIRE_FIELDS = (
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
    """Загрузить локальный и hosted HTTP-код с заглушками вместо доступа к БД."""
    monkeypatch.setattr(sys, "path", list(sys.path))
    package = ModuleType("db")
    package.__path__ = [str(ROOT / "db")]
    api = ModuleType("db.api")
    api.DB_PATH = ROOT / "__framing_regression_no_database__.db"
    edit = ModuleType("db.edit")
    edit.EditError = type("EditError", (ValueError,), {})
    store = ModuleType("db.store")
    store.DB_PATH = api.DB_PATH
    store.is_pg = lambda _path: False
    store.connect = Mock(side_effect=AssertionError("Тест не должен открывать БД"))
    for name, module in (("db", package), ("db.api", api), ("db.edit", edit),
                         ("db.store", store)):
        monkeypatch.setitem(sys.modules, name, module)
    package.api, package.edit, package.store = api, edit, store

    env = ModuleType("portal.env_file")
    values = {"NST_EDITOR_TOKEN": TOKEN, "NST_EDITOR_NAME": "Тест framing",
              "NST_EDITOR_ORIGINS": ORIGIN}
    env.secret = lambda name, path=None: values.get(name, "")
    monkeypatch.setitem(sys.modules, "portal.env_file", env)

    serve = _load("db.serve", ROOT / "db/serve.py", monkeypatch)
    package.serve = serve
    hosted = _load("_framing_regression_hosted", ROOT / "api/handler.py", monkeypatch)
    calls = SimpleNamespace(**{
        name: Mock(return_value=[] if name == "locate" else {"ok": True})
        for name in ("mutate", "locate", "wiki_create", "wiki_save", "wiki_publish",
                     "wiki_restore", "wiki_delete", "wiki_recover")
    })
    serve.api = calls
    yield SimpleNamespace(serve=serve, hosted=hosted, calls=calls, store=store)
    store.connect.assert_not_called()


def _request(boundary, channel, *, extra_header=None, injected_defect=None, monkeypatch=None):
    raw = b'{"operation":"publish-request","persist":true}'
    target = ("/api/handler?nst_handle=" + quote("/api/edit", safe="")
              if channel == "hosted-router" else "/api/edit")
    fields = [
        b"Host: framing-regression.example.test",
        b"Content-Type: application/json",
        b"Origin: " + ORIGIN.encode("ascii"),
        b"Authorization: Bearer " + TOKEN.encode("ascii"),
        b"Content-Length: " + str(len(raw)).encode("ascii"),
    ]
    if extra_header is not None:
        fields.append(extra_header)
    wire = (b"POST " + target.encode("ascii") + b" HTTP/1.1\r\n"
            + b"\r\n".join(fields) + b"\r\n\r\n" + raw)
    cls = boundary.serve.Handler if channel == "local" else boundary.hosted.handler
    # Иначе HTTP/1.0 по умолчанию уже закрывает соединение без участия framing-барьера.
    cls = type("PersistentFramingHandler", (cls,), {"protocol_version": "HTTP/1.1"})
    if injected_defect is not None:
        original = cls.parse_request

        def parse_with_extra_defect(request):
            parsed = original(request)
            if parsed:
                request.headers.defects.append(injected_defect)
            return parsed

        monkeypatch.setattr(cls, "parse_request", parse_with_extra_defect)

    request = object.__new__(cls)
    request.rfile, request.wfile = io.BytesIO(wire), io.BytesIO()
    request.close_connection = True
    body_start = len(wire) - len(raw)
    request.handle_one_request()
    response_headers, separator, response_body = request.wfile.getvalue().partition(b"\r\n\r\n")
    assert separator, "Обработчик должен вернуть HTTP-ответ"
    lines = response_headers.decode("latin-1").split("\r\n")
    headers = dict(line.split(": ", 1) for line in lines[1:] if ": " in line)
    return SimpleNamespace(
        status=int(lines[0].split()[1]),
        body=json.loads(response_body.decode("utf-8")),
        headers=headers,
        closed=request.close_connection,
        consumed=request.rfile.tell() - body_start,
        defects=request.headers.defects,
    )


def _assert_rejected(boundary, answer):
    assert answer.defects, "Wire-форма должна действительно дать дефект парсера"
    assert answer.status == 400, answer.body
    assert answer.body["ok"] is False and answer.body["error"]
    assert answer.headers["Content-Type"] == "application/json; charset=utf-8"
    assert answer.headers["Cache-Control"] == "no-store"
    assert answer.headers["Access-Control-Allow-Origin"] == ORIGIN
    assert answer.headers["Vary"] == "Origin"
    assert answer.closed is True
    assert answer.consumed == 0
    assert all(call.call_count == 0 for call in vars(boundary.calls).values())


@pytest.mark.parametrize("channel", ("local", "hosted", "hosted-router"))
@pytest.mark.parametrize("bad_header", WIRE_FIELDS)
def test_parser_header_defects_refuse_before_body_or_dispatch(boundary, channel, bad_header):
    """Все варианты из wire-отчёта отклоняются во всех трёх HTTP-каналах."""
    _assert_rejected(boundary, _request(boundary, channel, extra_header=bad_header))


@pytest.mark.parametrize("channel", ("local", "hosted", "hosted-router"))
def test_any_parser_defect_class_is_rejected(boundary, channel, monkeypatch):
    """Отказ не привязан к одному классу дефекта из email-парсера."""
    defect = email.errors.InvalidHeaderDefect("синтетический другой defect")
    answer = _request(boundary, channel, injected_defect=defect, monkeypatch=monkeypatch)
    _assert_rejected(boundary, answer)

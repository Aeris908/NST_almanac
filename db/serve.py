"""HTTP-лицо правки базы: то же, что `db/api.py`, но для страницы с карандашами.

Десять ручек, ни одна не работает без токена:

    GET  /api/state                 ревизия базы, сколько строк, сколько живых правок, очередь
    GET  /api/log?limit=20          журнал правок (для панели «откатить»)
    GET  /api/queue                 неразобранные задачи редактуры вместе с их строками
    GET  /api/containers            чем можно принять новую игру: турниры-документы и сезоны
    GET  /api/doc?doc_key=…         рамка турнира для правки
    GET  /api/players?q=…           карточки игроков по нику — для переименования и слияния
    GET  /api/search?season=…       строки по сезону, турниру, туру и игроку — когда кликать некуда
    GET  /api/publish               очередь публикаций: что ждёт выката и сколько правок живо
    POST /api/locate {a, b, ...}    какие строки базы подходят под то, что редактор видит на странице
    POST /api/edit {operation, args, persist, expect}   предпросмотр (persist=false) или запись

`editor` в журнале берётся из `NST_EDITOR_NAME`, а не из запроса: подпись в журнале должна
принадлежать проверенной учётной записи, а не тому, что напечатал клиент. Токен — только из
переменной окружения, в репозитории его нет.

Запускается локально, рядом со статическим сайтом:

    python db/serve.py --port 8090   # секрет берётся из .env (NST_EDITOR_TOKEN) или из окружения
    python -m http.server 8000        # сама страница
    http://127.0.0.1:8000/soccer.html?edit=1

На Vercel этот же `db/api.py` вызовется из функции, а вместе с ним и Neon: менять интерфейс
запросов ради этого не нужно — UI обращается по относительному пути `/api/...`, если сервер
задан в `<meta name="nst-editor-api">`.
"""

import argparse
import hmac
import json
import math
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse, urlsplit

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from db import acme_editor, api, edit, store  # noqa: E402
from portal.env_file import secret  # noqa: E402

TOKEN_ENV = "NST_EDITOR_TOKEN"
NAME_ENV = "NST_EDITOR_NAME"
ORIGINS_ENV = "NST_EDITOR_ORIGINS"
DEFAULT_ORIGINS = "http://127.0.0.1:8000 http://localhost:8000"
LOOPBACK_HOSTS = {"localhost", "127.0.0.1"}
MAX_BODY = 64 * 1024
WIKI_MAX_BODY = 1024 * 1024
OPERATIONS = ("add-video", "set-score", "set-players", "set-source", "set-place", "set-date", "set-phase",
              "set-provenance", "set-rating", "rate-scope", "add-match", "add-tournament",
              "set-doc", "drop-match", "drop-tournament", "rename-player", "merge-player",
              "void", "unvoid", "unhide", "publish-request", "undo", "review-task", "review-existing")
# Что обязано приехать в args: у каждой операции свой идентификатор, и отсутствие match_id у
# правки игрока — это не «забыли», а перепутанная ручка.
class _RouteNotFound(Exception):
    pass


REQUIRED_ARGS = {
    "add-video": ("match_id","url"),
    "review-task": ("task_id", "decision", "note"),
    "review-existing": ("task_id", "match_id", "outcome", "note"),
    "set-score": ("match_id", "s1", "s2"),
    "set-players": ("match_id", "sides"),
    "set-source": ("match_id",),
    "set-place": ("match_id",),
    "set-date": ("match_id",),
    "set-phase": ("match_id",),
    "set-provenance": ("match_id",),
    "set-rating": ("match_id",),
    "add-match": ("sides",),
    "add-tournament": ("doc_key", "title"),
    "set-doc": ("doc_key",),
    "drop-match": ("match_id",),
    "drop-tournament": ("doc_key",),
    "rename-player": ("player_id", "nick"),
    "merge-player": ("keep_id", "drop_id"),
    "void": ("match_id",), "unvoid": ("match_id",), "unhide": ("match_id",),
    # Откат обязан называть, что именно откатывать: `last`, `op:<метка>` или id записи.
    "undo": ("what",),
    # У запроса на выкат обязательных полей нет: `note` — пояснение для человека, его может не быть.
    "publish-request": (),
}


def allowed_origins():
    return set((secret(ORIGINS_ENV) or DEFAULT_ORIGINS).replace(",", " ").split())


def _parse_origin(value):
    """Origin без userinfo, пути, query и fragment; невалидный порт — отказ."""
    try:
        parsed = urlsplit(value)
        hostname = parsed.hostname
        parsed.port
    except ValueError:
        return None
    if (parsed.scheme not in ("http", "https") or not hostname
            or parsed.username is not None or parsed.password is not None
            or parsed.path or parsed.query or parsed.fragment):
        return None
    return parsed


def _loopback_ports(origins):
    """Порты явно заданных HTTP-origin'ов; localhost и 127.0.0.1 — синонимы."""
    ports = set()
    for origin in origins:
        parsed = _parse_origin(origin)
        if parsed and parsed.scheme == "http" and parsed.hostname in LOOPBACK_HOSTS:
            ports.add(parsed.port or 80)
    return ports


def token():
    return secret(TOKEN_ENV) or ""


def editor_name():
    return secret(NAME_ENV) or "Лоровед"


def acme_backend():
    return acme_editor.backend()


class Handler(BaseHTTPRequestHandler):
    server_version = "NSTEditor/1.0"

    def _reply(self, status, payload, *, origin=None):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if origin:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _origin(self):
        """Источник запроса: свой — отдаём CORS-заголовок, чужой — не обслуживаем вовсе.

        Заголовок `Origin` шлют браузеры; запрос без него (тот же хост, curl, следующий билд)
        остаётся легитимным — но страница с другого сайта не сможет ни прочитать ответ, ни
        отправить правку.
        """
        origin = self.headers.get("Origin")
        if origin is None:
            return None
        parsed = _parse_origin(origin)
        if parsed is None:
            return False
        host = self.headers.get("Host") or ""
        # Сам суффикс .vercel.app не является доверием: production и preview должны быть
        # явно перечислены в allowlist, а Vercel origin — всегда HTTPS.
        if ((parsed.hostname == "vercel.app" or parsed.hostname.endswith(".vercel.app"))
                and parsed.scheme != "https"):
            return False
        origins = allowed_origins()
        if origin in origins or (host and parsed.netloc == host):
            return origin
        if parsed.scheme == "http" and parsed.hostname in LOOPBACK_HOSTS:
            if (parsed.port or 80) in _loopback_ports(origins):
                return origin
        return False

    def _authorized(self):
        given = (self.headers.get("Authorization") or "").removeprefix("Bearer ").strip()
        # Сравнение постоянное по времени: ответ «похоже, но не совсем» тут ничего не ускоряет,
        # а по времени ответа токен перебирать удобней.
        return bool(token()) and hmac.compare_digest(given, token())

    def do_OPTIONS(self):  # noqa: N802 — имя метода задаёт http.server
        origin = self._origin()
        if origin is False:
            return self._reply(403, {"ok": False, "error": "источник запроса не разрешён"})
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", origin)
        self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Max-Age", "600")
        self.send_header("Vary", "Origin")
        self.end_headers()

    def do_GET(self):  # noqa: N802
        origin, path = self._origin(), urlparse(self.path).path
        if origin is False:
            return self._reply(403, {"ok": False, "error": "источник запроса не разрешён"})
        if path.startswith("/api/acme/"):
            return self._acme(path, origin)
        if not self._authorized():
            return self._reply(401, {"ok": False, "error": "нужен токен редактора"}, origin=origin)

        try:
            return self._dispatch_get(path, origin)
        except edit.EditError as error:
            return self._reply(404, {"ok": False, "error": str(error)}, origin=origin)
        except (KeyError, TypeError, ValueError) as error:
            return self._reply(400, {"ok": False, "error": f"непонятный запрос: {error}"},
                               origin=origin)
        except Exception as error:  # noqa: BLE001 — ошибка чтения тоже должна вернуть JSON
            sys.stderr.write(f"500 {path}: {type(error).__name__}: {error}\n")
            return self._reply(500, {"ok": False, "error": f"сервер не справился: {error}"},
                               origin=origin)

    def _dispatch_get(self, path, origin):
        if path == "/api/state":
            return self._reply(200, {"ok": True, **api.state()}, origin=origin)
        if path == "/api/log":
            limit = int((parse_qs(urlparse(self.path).query).get("limit") or ["20"])[0])
            return self._reply(200, {"ok": True, "entries": api.journal_entries(max(1, min(limit, 200))),
                                     "operations": api.journal_operations(max(1, min(limit, 20)))},
                               origin=origin)
        if path == "/api/queue":
            asked = (parse_qs(urlparse(self.path).query).get("task_id") or [""])[0]
            return self._reply(200, {"ok": True, "tasks": api.queue(task_id=int(asked)) if asked else api.queue()},
                               origin=origin)
        if path == "/api/containers":
            return self._reply(200, {"ok": True, **api.containers()}, origin=origin)
        if path == "/api/doc":
            key = (parse_qs(urlparse(self.path).query).get("doc_key") or [""])[0]
            return self._reply(200, {"ok": True, "doc": api.doc_frame(key)}, origin=origin)
        if path == "/api/players":
            found = (parse_qs(urlparse(self.path).query).get("q") or [""])[0]
            count = (parse_qs(urlparse(self.path).query).get("limit") or ["30"])[0]
            return self._reply(200, {"ok": True, "players": api.players(found, limit=max(1, min(int(count), 200)))},
                               origin=origin)
        if path == "/api/search":
            asked = parse_qs(urlparse(self.path).query)
            word = {name: (asked.get(name) or [""])[0] for name in
                    ("season", "tournament", "tour", "player")}
            hidden = (asked.get("include_hidden") or [""])[0] in ("1", "true", "yes")
            return self._reply(200, {"ok": True, **api.search(include_hidden=hidden, **word)},
                               origin=origin)
        if path == "/api/publish":
            return self._reply(200, {"ok": True, **api.publish_queue()}, origin=origin)
        if path.startswith("/api/wiki"):
            try:
                return self._wiki_get(path, urlparse(self.path).query, origin)
            except edit.EditError as error:
                return self._reply(400, {"ok": False, "error": str(error)}, origin=origin)
            except (KeyError, TypeError, ValueError) as error:
                return self._reply(400, {"ok": False, "error": f"непонятный запрос: {error}"},
                                   origin=origin)
            except Exception as error:  # noqa: BLE001 — читатель тоже обязан ответить JSON
                sys.stderr.write(f"500 {path}: {type(error).__name__}: {error}\n")
                return self._reply(500, {"ok": False, "error": f"сервер не справился: {error}"},
                                   origin=origin)
        return self._reply(404, {"ok": False, "error": f"нет ручки {path}"}, origin=origin)

    def do_POST(self):  # noqa: N802
        origin, path = self._origin(), urlparse(self.path).path
        if origin is False:
            return self._reply(403, {"ok": False, "error": "источник запроса не разрешён"})
        if path.startswith("/api/acme/"):
            return self._acme(path, origin)
        if not self._authorized():
            return self._reply(401, {"ok": False, "error": "нужен токен редактора"}, origin=origin)
        try:
            body = self._json_body(WIKI_MAX_BODY if path.startswith("/api/wiki") else MAX_BODY,
                                   origin=origin)
            if body is None:
                return
            if path.startswith("/api/wiki"):
                answer = _wiki_post(path, body)
            elif path == "/api/locate":
                answer = _locate(body)
            elif path == "/api/edit":
                answer = _edit(body)
            else:
                return self._reply(404, {"ok": False, "error": f"нет ручки {path}"}, origin=origin)
        except _RouteNotFound:
            return self._reply(404, {"ok": False, "error": f"нет ручки {path}"}, origin=origin)
        except edit.EditError as error:
            return self._reply(400, {"ok": False, "error": str(error)}, origin=origin)
        except (KeyError, TypeError, ValueError) as error:
            return self._reply(400, {"ok": False, "error": f"непонятный запрос: {error}"}, origin=origin)
        except Exception as error:  # noqa: BLE001 — соединение не должно обрываться без ответа
            sys.stderr.write(f"500 {path}: {type(error).__name__}: {error}\n")
            return self._reply(500, {"ok": False, "error": f"сервер не справился: {error}"}, origin=origin)
        self._reply(200, answer, origin=origin)

    def _acme(self, path, origin):
        expected = secret("NST_ACME_EDITOR_TOKEN")
        given = self.headers.get("Authorization", "")
        if not expected or not hmac.compare_digest(given.encode(), f"Bearer {expected}".encode()):
            return self._reply(401, {"ok": False, "error": "нужен токен редактора ACME"}, origin=origin)
        try:
            editor = acme_backend()
            if self.command == "GET":
                query = parse_qs(urlparse(self.path).query)
                kind, key, search = (query.get(name, [""])[0] for name in ("kind", "key", "q"))
                if path == "/api/acme/items":
                    payload = {"items": editor.list_items(kind, search)}
                elif path == "/api/acme/item":
                    payload = editor.detail(kind, key)
                elif path == "/api/acme/catalog":
                    payload = {"players": editor.catalog(search)}
                else:
                    raise acme_editor.Missing("Нет такой ручки ACME")
            elif path == "/api/acme/change":
                body = self._json_body()
                if body is None:
                    return
                payload = editor.change(body, secret("NST_ACME_EDITOR_NAME") or "ACME editor")
            else:
                raise acme_editor.Missing("Нет такой ручки ACME")
        except (acme_editor.Invalid, acme_editor.Conflict, acme_editor.Missing) as error:
            status = {acme_editor.Invalid: 400, acme_editor.Conflict: 409, acme_editor.Missing: 404}[type(error)]
            return self._reply(status, {"ok": False, "error": str(error)}, origin=origin)
        except UnicodeError:
            return self._reply(400, {"ok": False, "error": "Ожидается UTF-8"}, origin=origin)
        except Exception as error:
            sys.stderr.write(f"ACME API {type(error).__name__}\n")
            return self._reply(503, {"ok": False, "error": "Хранилище ACME недоступно; проверьте подключение и миграцию"}, origin=origin)
        return self._reply(200, {"ok": True, **payload}, origin=origin)

    def _wiki_get(self, path, query, origin):
        asked = parse_qs(query)
        if path == "/api/wiki/articles":
            answer = api.wiki_articles(
                query=(asked.get("q") or [""])[0],
                status=(asked.get("status") or [""])[0],
                limit=(asked.get("limit") or ["50"])[0],
                offset=(asked.get("offset") or ["0"])[0],
            )
            return self._reply(200, {"ok": True, **answer}, origin=origin)
        parts = path.strip("/").split("/")
        if len(parts) in (4, 5) and parts[:3] == ["api", "wiki", "articles"] and parts[3]:
            if len(parts) == 4:
                return self._reply(200, {"ok": True, **api.wiki_article(parts[3])}, origin=origin)
            if parts[4] == "revisions":
                return self._reply(200, {"ok": True, "revisions": api.wiki_revisions(parts[3])},
                                   origin=origin)
        return self._reply(404, {"ok": False, "error": f"нет ручки {path}"}, origin=origin)

    def _json_body(self, limit=MAX_BODY, *, origin=None):
        """Тело запроса или None (тогда ответ уже отправлен): размер и формат проверяются здесь."""
        if getattr(self.headers, "defects", ()):
            self.close_connection = True
            self._reply(400, {"ok": False, "error": "ошибка разбора HTTP-заголовков"},
                        origin=origin)
            return None
        lengths = self.headers.get_all("Content-Length", [])
        if (self.headers.get_all("Transfer-Encoding") is not None or len(lengths) != 1
                or not lengths[0].isascii() or not lengths[0].isdecimal()):
            self.close_connection = True
            self._reply(400, {"ok": False, "error": "нужен единственный Content-Length из цифр; "
                         "Transfer-Encoding не поддерживается"}, origin=origin)
            return None
        try:
            length = int(lengths[0])
        except (TypeError, ValueError):
            length = -1
        if length < 0 or length > limit:
            self.close_connection = True
            self._reply(400, {"ok": False, "error": "тело запроса слишком большое или без длины"},
                        origin=origin)
            return None
        raw = self.rfile.read(length)
        if len(raw) != length:
            self.close_connection = True
            self._reply(400, {"ok": False, "error": "длина тела не совпадает с Content-Length"},
                        origin=origin)
            return None
        try:
            body = json.loads(raw.decode("utf-8") or "{}",
                              parse_constant=_invalid_json_constant, object_pairs_hook=_json_object)
            _json_values(body)
        except (ValueError, RecursionError) as error:
            self._reply(400, {"ok": False, "error": f"не JSON: {error}"}, origin=origin)
            return None
        if not isinstance(body, dict):
            self._reply(400, {"ok": False, "error": "ожидался объект JSON"}, origin=origin)
            return None
        return body

    def log_message(self, format, *args):  # noqa: A002 — сигнатура базового класса
        """Один запрос — одна строка в stderr: метод, путь, код. Токены и тела не печатаются."""
        sys.stderr.write(f"{self.command} {urlparse(self.path).path} {args[1] if len(args) > 1 else ''}\n")


def _wiki_post(path, body):
    editor = _request_editor(body)
    _wiki_args(body)
    if path == "/api/wiki/articles":
        return {"ok": True, **api.wiki_create(body, editor)}
    parts = path.strip("/").split("/")
    if len(parts) == 5 and parts[:3] == ["api", "wiki", "articles"] and parts[3]:
        article_id, action = parts[3], parts[4]
        if action == "save":
            return {"ok": True, **api.wiki_save(article_id, body, editor,
                                               expect=body.get("expect"))}
        if action == "publish":
            return {"ok": True, **api.wiki_publish(article_id, editor,
                                                  expect=body.get("expect"))}
        if action == "restore":
            return {"ok": True, **api.wiki_restore(article_id, body.get("revision"), editor,
                                                  expect=body.get("expect"))}
        if action == "delete":
            return {"ok": True, **api.wiki_delete(article_id, editor,
                                                 expect=body.get("expect"))}
        if action == "recover":
            return {"ok": True, **api.wiki_recover(article_id, editor,
                                                  expect=body.get("expect"))}
    raise _RouteNotFound(path)


def _invalid_json_constant(value):
    """NaN и Infinity не входят в JSON, даже если стандартный декодер их понимает."""
    raise ValueError(f"недопустимое значение {value}")


def _json_object(pairs):
    """Повторяющиеся ключи неоднозначны, включая ключи после раскрытия JSON-экранирования."""
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("повторяющееся поле объекта JSON")
        result[key] = value
    return result


def _json_values(body):
    """Проверить Unicode ключей/значений и конечность чисел на любой глубине до вызова ядра."""
    pending = [body]
    while pending:
        value = pending.pop()
        if isinstance(value, str):
            value.encode("utf-8")
        elif isinstance(value, float) and not math.isfinite(value):
            raise ValueError("число JSON должно быть конечным")
        elif isinstance(value, dict):
            pending.extend(value)
            pending.extend(value.values())
        elif isinstance(value, list):
            pending.extend(value)


def _boolean(value, field):
    if type(value) is not bool:
        raise edit.EditError(f"{field} должен быть boolean (true или false)")
    return value


def _integer(value, field, *, minimum=0):
    """JSON boolean и дробные числа нельзя превращать в номера строк или счёт."""
    if type(value) is not int or not minimum <= value <= 2**63 - 1:
        raise edit.EditError(f"{field} должен быть целым числом от {minimum} до {2**63 - 1}")


def _wiki_args(body):
    """Типы wiki-полей проверяются до ядра; integer strings остаются совместимыми."""
    for field in ("title", "slug", "body_html", "source_format", "legacy_source", "view_url", "note"):
        if field in body and (body[field] is not None or field == "title") \
                and not isinstance(body[field], str):
            raise edit.EditError(f"{field} должен быть строкой")
    if body.get("legacy_metadata") is not None and not isinstance(body["legacy_metadata"], dict):
        raise edit.EditError("legacy_metadata должен быть объектом JSON")
    for field in ("expect", "revision", "legacy_id"):
        if field not in body or (field == "legacy_id" and body[field] is None):
            continue
        value = body[field]
        if isinstance(value, str):
            text = value.strip()
            digits = text[1:] if text.startswith(("+", "-")) else text
            if not digits.isdecimal():
                raise edit.EditError(f"{field} должен быть целым числом или строкой целого числа")
            value = int(text)
        _integer(value, field, minimum=1)


def _request_editor(body):
    """Клиентская подпись допустима для совместимости, но не задаёт автора в журнале."""
    if "editor" in body and not isinstance(body["editor"], str):
        raise edit.EditError("editor должен быть строкой; подпись задаёт сервер")
    return editor_name()


def _typed_args(args, prefix="args"):
    """Проверить формы аргументов; допустимость самой правки решает ядро редактора."""
    for field in ("match_id", "task_id", "player_id", "keep_id", "drop_id"):
        if args.get(field) is not None:
            _integer(args[field], f"{prefix}.{field}", minimum=1)
    for field in ("s1", "s2", "pk1", "pk2"):
        if args.get(field) is not None:
            _integer(args[field], f"{prefix}.{field}")
    for field in ("doc_key", "title", "kind", "nick", "season", "tour", "league", "stage",
                  "played_on", "source_date_raw", "source", "source_ref", "source_locator",
                  "source_page", "source_text", "note", "url", "reason", "decision", "outcome",
                  "task_expect", "video_url", "phase"):
        if args.get(field) is not None and not isinstance(args[field], str):
            raise edit.EditError(f"{prefix}.{field} должен быть строкой")
    for field in ("rated", "playoff", "from_report", "confirmed"):
        if field in args and not (field == "playoff" and args[field] is None):
            _boolean(args[field], f"{prefix}.{field}")
    if "sides" in args:
        sides = args["sides"]
        if (not isinstance(sides, list) or len(sides) != 2
                or any(not isinstance(side, str) or not side.strip() for side in sides)):
            raise edit.EditError(f'{prefix}.sides — две непустые подписи сторон, '
                                 'например ["ectoPower", "sokol & PacnyTHuK"]')
    if args.get("links") is not None:
        links = args["links"]
        if (not isinstance(links, list)
                or any(not isinstance(pair, list) or len(pair) != 2
                       or any(not isinstance(part, str) for part in pair) for pair in links)):
            raise edit.EditError(f'{prefix}.links — список пар строк ["vk_post", "https://…"]')
    if args.get("frame") is not None and not isinstance(args["frame"], dict):
        raise edit.EditError(f"{prefix}.frame должен быть объектом JSON")
    if "what" in args:
        what = args["what"]
        if type(what) is int:
            _integer(what, f"{prefix}.what", minimum=1)
        elif not isinstance(what, str) or not what.strip():
            raise edit.EditError(f"{prefix}.what — last, op:<метка> или номер записи")


def _locate(body):
    for field in ("a", "b", "p1", "p2", "season", "tour", "score"):
        if body.get(field) is not None and not isinstance(body[field], str):
            raise edit.EditError(f"{field} должен быть строкой")
    hidden = _boolean(body.get("include_hidden", False), "include_hidden")
    return {"ok": True, "candidates": api.locate(
        body.get("a") or body.get("p1", ""), body.get("b") or body.get("p2", ""),
        season=body.get("season"), tour=body.get("tour"), score=body.get("score"),
        include_hidden=hidden)}


def _edit(body):
    operation = body.get("operation")
    if not isinstance(operation, str):
        raise edit.EditError("operation должен быть строкой с именем операции")
    if operation not in OPERATIONS:
        raise edit.EditError(f"неизвестная операция {operation!r}; бывают {', '.join(OPERATIONS)}")
    persist = _boolean(body.get("persist", False), "persist")
    editor = _request_editor(body)
    expect = body.get("expect")
    if expect is not None and (not isinstance(expect, str) or not expect.strip()):
        raise edit.EditError("expect должен быть непустой строкой ревизии базы или null")
    args = body.get("args", {})
    if not isinstance(args, dict):
        raise edit.EditError("args должен быть объектом JSON")
    for name in REQUIRED_ARGS.get(operation, ()):
        if args.get(name) is None:
            raise edit.EditError(f"в args нет {name}")
    _typed_args(args)
    if operation == "review-task" and "games" in args:
        games = args["games"]
        if not isinstance(games, list) or any(not isinstance(game, dict) for game in games):
            raise edit.EditError("args.games должен быть списком объектов JSON")
        for index, game in enumerate(games):
            _typed_args(game, f"args.games[{index}]")
    if operation == "add-match" and not (args.get("doc_key") or args.get("season")):
        raise edit.EditError("новой игре нужен турнир: doc_key или season")
    if operation == "rate-scope" and not (args.get("season") or args.get("doc_key")):
        raise edit.EditError("для массового флага нужен season или doc_key")
    return api.mutate(operation, args, editor, persist=persist, expect=expect)


def main(argv=None):
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8090)
    args = parser.parse_args(argv)

    if not token():
        sys.exit(f"Нет {TOKEN_ENV}: сервер правки не поднимается без секрета. "
                 f"Задайте его в окружении (см. .env.example), а не в файлах репозитория.")
    if not store.DB_PATH.exists():
        sys.exit("Нет базы data/nst.db — сначала python build_all.py (или db/build_db.py + import_stores).")

    print(f"правка доступна на http://{args.host}:{args.port}  (операции: {', '.join(OPERATIONS)})")
    print(f"разрешённые источники: {' '.join(sorted(allowed_origins()))}")
    print(f"редактор в журнале: {editor_name()}")
    ThreadingHTTPServer((args.host, args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()

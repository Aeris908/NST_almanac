"""Только локальная статика для Playwright; API, токенов и выкладки здесь нет."""

import argparse
import functools
import json
import os
import re
import signal
import sys
import tempfile
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))

from prepare import ROOT, prepare


class Handler(SimpleHTTPRequestHandler):
    """Статика и одноразовый сбой чанка; никаких ручек настоящего API."""

    def send_head(self):
        """Не раздавать БД, исходники, служебные файлы и листинг даже через HEAD."""
        path = Path(self.translate_path(self.path))
        if (not path.is_file() or path.suffix.lower() not in {
            ".html", ".css", ".js", ".json", ".svg", ".png", ".jpg", ".jpeg",
            ".gif", ".webp", ".ico", ".woff", ".woff2",
        } or any(part.startswith(".") for part in Path(unquote(urlsplit(self.path).path)).parts)):
            self.send_error(404)
            return None
        return super().send_head()

    def log_message(self, format, *args):
        """Успешные запросы не засоряют отчёт; отказы остаются видимыми."""
        if len(args) > 1 and str(args[1]) != "200":
            super().log_message(format, *args)

    def nested_winner_fault(self, prefix):
        """Скопировать один настоящий JSON и испортить только names победителя связанной сетки."""
        if not re.fullmatch(r"/site-data/[0-9a-f]{20}\.json", prefix):
            raise ValueError("Разрешён только адрес content-hash JSON из site-data")
        site_data = Path(self.directory).resolve() / "site-data"
        source = site_data / prefix.rsplit("/", 1)[1]
        if source.is_symlink() or source.resolve().parent != site_data or not source.is_file():
            raise ValueError("JSON должен находиться в site-data текущего fixture")
        detail = json.loads(source.read_text(encoding="utf-8"))
        if not isinstance(detail, dict):
            raise TypeError("Выбранный JSON не является турниром")
        series = {row["ref"]: row for row in detail.get("series", [])}
        for bracket in detail.get("brackets", []):
            if bracket.get("mode") != "tree":
                continue
            for link in bracket.get("links", []):
                winner = series.get(link["from"], {}).get("winner")
                if isinstance(winner, dict) and isinstance(winner.get("names"), list):
                    winner["names"] = "не-массив"
                    return json.dumps(detail, ensure_ascii=False)
        raise ValueError("В выбранном JSON нет победителя связанной tree-сетки")

    def broken_leg_fault(self, prefix):
        """Испортить только ref последней игры последней серии настоящего hash-чанка."""
        if not re.fullmatch(r"/site-data/[0-9a-f]{20}\.json", prefix):
            raise ValueError("Разрешён только адрес content-hash JSON из site-data")
        site_data = Path(self.directory).resolve() / "site-data"
        source = site_data / prefix.rsplit("/", 1)[1]
        if source.is_symlink() or source.resolve().parent != site_data or not source.is_file():
            raise ValueError("JSON должен находиться в site-data текущего fixture")
        detail = json.loads(source.read_text(encoding="utf-8"))
        if not isinstance(detail, dict):
            raise TypeError("Выбранный JSON не является турниром")
        series = detail.get("series")
        if not isinstance(series, list) or not series or not series[-1].get("legs"):
            raise ValueError("В выбранном JSON нет последней игры последней серии")
        unknown = "нет-протокола-browser-broken-leg"
        if unknown in detail.get("match_refs", []):
            raise ValueError("Проверочный ref должен отсутствовать в настоящем чанке")
        series[-1]["legs"][-1]["ref"] = unknown
        return json.dumps(detail, ensure_ascii=False)

    def do_GET(self):
        if self.path.partition("?")[0] == "/__ready__":
            self.send_response(200)
            self.end_headers()
            self.wfile.write("Тестовый стенд готов".encode())
            return
        pathname = urlsplit(self.path).path
        with self.server.fault_lock:
            fault = self.server.fault
            if fault and (pathname == fault["prefix"] if fault.get("exact")
                          else pathname.startswith(fault["prefix"])):
                self.server.fault = None
            else:
                fault = None
        if fault:
            body = fault["body"].encode("utf-8")
            self.send_response(fault["status"])
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            return
        super().do_GET()

    def do_POST(self):
        """Только тестовый контроллер: следующий GET чанка отвечает реальным HTTP."""
        if self.path != "/__fault__":
            self.send_error(404)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 4096:
                raise ValueError("Неверная длина команды стенда")
            value = json.loads(self.rfile.read(length))
            prefix, status = value["prefix"], value["status"]
            body = value.get("body", "Проверочный HTTP-отказ")
            if (not isinstance(prefix, str) or not prefix.startswith("/site-data/")
                    or status not in (200, 503) or not isinstance(body, str)):
                raise ValueError("Неверная команда стенда")
            mode = value.get("mode")
            if mode is not None:
                if mode not in {"nested-winner", "broken-leg"} or status != 200 or "body" in value:
                    raise ValueError("Неизвестный фиксированный отказ стенда")
                if mode == "broken-leg":
                    if set(value) != {"prefix", "status", "mode"}:
                        raise ValueError("Фиксированный отказ не принимает поля или произвольные данные")
                    body = self.broken_leg_fault(prefix)
                else:
                    body = self.nested_winner_fault(prefix)
        except (KeyError, TypeError, ValueError, OSError):
            self.send_error(400)
            return
        with self.server.fault_lock:
            self.server.fault = {"prefix": prefix, "status": status, "body": body,
                                 "exact": mode in {"nested-winner", "broken-leg"}}
        self.send_response(200)
        self.end_headers()

    def do_DELETE(self):
        """Снять неиспользованный отказ перед следующим изолированным сценарием."""
        if self.path != "/__fault__":
            self.send_error(404)
            return
        with self.server.fault_lock:
            self.server.fault = None
        self.send_response(200)
        self.end_headers()


def main():
    parser = argparse.ArgumentParser(description="Локальный браузерный стенд из носителей")
    parser.add_argument("--port", type=int, default=4178)
    args = parser.parse_args()
    def stop(signum, frame):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, stop)
    with tempfile.TemporaryDirectory(prefix="nst-browser-", dir=ROOT / "scratch") as temporary:
        directory = prepare(Path(temporary) / "site")
        handler = functools.partial(Handler, directory=str(directory))
        with ThreadingHTTPServer(("127.0.0.1", args.port), handler) as server:
            server.fault_lock = threading.Lock()
            server.fault = None
            print(f"Тестовый стенд: http://127.0.0.1:{args.port}; PID={os.getpid()}", flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass


if __name__ == "__main__":
    main()

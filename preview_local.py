"""Предпросмотр локальной статической сборки NST в браузере без API и базы данных."""
import argparse
import threading
import webbrowser
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.request import ProxyHandler, build_opener


class Preview(SimpleHTTPRequestHandler):
    """Отдаёт только публичные файлы сборки без листинга папок."""

    def list_directory(self, path):
        self.send_error(404)

    def send_head(self):
        path = Path(self.translate_path(self.path)).resolve()
        root = Path(self.directory)
        if not path.is_relative_to(root) or any(
            part.startswith(".") for part in path.relative_to(root).parts
        ):
            self.send_error(404)
            return None
        return super().send_head()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="проверить запуск без браузера")
    parser.add_argument("--site", default="scratch/site6", help="каталог собранного сайта")
    args = parser.parse_args()
    root = (Path(__file__).parent / args.site).resolve()
    if not (root / "index.html").is_file() or not (root / ".nst-release-manifest.json").is_file():
        parser.error("Не найдена готовая сборка в " + str(root))
    with ThreadingHTTPServer(("127.0.0.1", 0), partial(Preview, directory=str(root))) as server:
        url = f"http://127.0.0.1:{server.server_port}/"
        if args.check:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                opener = build_opener(ProxyHandler({}))
                index = next((root / "site-data").glob("search-*.json"))
                for item in ["index.html", "soccer.html", "players.html", "site-data/" + index.name]:
                    with opener.open(url + item, timeout=5) as response:
                        if response.read() != (root / item).read_bytes():
                            raise ValueError(item)
            finally:
                server.shutdown()
                thread.join()
            print("Локальная сборка проверена")
            return
        print("Адрес", url, "\nДля остановки закройте окно или нажмите Ctrl+C.")
        webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()

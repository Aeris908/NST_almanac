"""Локальные аватары: страница не должна ждать внешний сервис заглушек."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from portal.avatars import fallback_avatar

ROOT = Path(__file__).resolve().parents[1]
NAMES = ("Aeris", "ectoPower", "Дядюшка АУ", "BOР95", "")


def test_avatar_is_local_data_uri():
    """Заглушка — встроенный SVG, а не HTTP-запрос при загрузке страницы."""
    for name in NAMES:
        uri = fallback_avatar(name)
        assert uri.startswith("data:image/svg+xml,")
        assert "dicebear" not in uri
        assert "http://" not in uri and "https://" not in uri
        assert "%3Csvg" in uri and "%3E" in uri


def test_avatar_is_stable_and_name_dependent():
    assert fallback_avatar("Aeris") == fallback_avatar("Aeris")
    assert len({fallback_avatar(name) for name in NAMES}) == len(NAMES)


def test_python_and_browser_generators_agree():
    """Один и тот же ник даёт один и тот же аватар в payload и в браузере."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node не установлен")
    script = (
        "globalThis.window = globalThis;\n"
        + (ROOT / "avatars.js").read_text(encoding="utf-8")
        + "\nconsole.log(JSON.stringify("
        + json.dumps(list(NAMES), ensure_ascii=False)
        + ".map((name) => NSTAvatar.of(name))));\n"
    )
    result = subprocess.run([node, "-e", script], capture_output=True, text=True, check=True)
    assert json.loads(result.stdout) == [fallback_avatar(name) for name in NAMES]


def test_generators_have_no_external_avatar_service():
    """Исходники новых страниц не должны возвращать внешний fallback."""
    sources = [ROOT / "soccer.js", ROOT / "players.js", ROOT / "avatars.js"]
    sources += sorted((ROOT / "templates").glob("*.html"))
    sources += sorted((ROOT / "portal").glob("*.py"))
    offenders = [
        str(path.relative_to(ROOT))
        for path in sources
        if "api.dicebear.com" in path.read_text(encoding="utf-8")
    ]
    assert offenders == []

"""Контракты роутера и настоящий bootstrap футбольной страницы в памяти."""

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("group", [
    "exports", "routes", "addresses", "history", "integration", "page_history", "page_routes",
])
def test_soccer_router_module(group):
    """Node проверяет модуль без сборки сайта, сети, секретов и чтения БД."""
    node = shutil.which("node")
    if not node:
        pytest.skip("для проверки клиентских модулей нужен Node.js")
    result = subprocess.run(
        [node, "tests/soccer_modules.cjs", group], cwd=ROOT,
        capture_output=True, text=True, encoding="utf-8", check=False, timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr

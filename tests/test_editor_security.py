"""Проверки адреса редактора и защиты токена на настоящем JS-движке, без сети."""

import shutil
import subprocess
from pathlib import Path

import pytest


def test_editor_api_security():
    node = shutil.which("node")
    if not node:
        pytest.skip("для проверки безопасности редактора нужен Node.js")
    root = Path(__file__).resolve().parent.parent
    result = subprocess.run(
        [node, "--test", "tests/editor_security.cjs"],
        cwd=root, capture_output=True, text=True, encoding="utf-8", check=False, timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr

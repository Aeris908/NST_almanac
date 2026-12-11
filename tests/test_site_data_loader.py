"""Повреждённый JSON не снимает признак ленивой загрузки и не блокирует повтор."""

import shutil
import subprocess
from pathlib import Path

import pytest


def test_invalid_chunks_can_be_retried():
    node = shutil.which("node")
    if not node:
        pytest.skip("Для проверки загрузчика нужен Node.js")
    root = Path(__file__).resolve().parent.parent
    result = subprocess.run(
        [node, "tests/site_data_loader.cjs"], cwd=root, capture_output=True,
        text=True, encoding="utf-8", check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr

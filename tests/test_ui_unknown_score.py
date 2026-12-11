"""Авторская и независимая проверки неизвестного счёта на настоящем JavaScript."""

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("script", ["ui_unknown_score.cjs", "ui_unknown_score_independent.cjs"])
def test_player_history_unknown_score(script):
    """Node исполняет рендер истории без сборки сайта, сети, секретов и чтения БД."""
    node = shutil.which("node")
    if not node:
        pytest.skip("для проверки неизвестного счёта нужен Node.js")
    result = subprocess.run(
        [node, f"tests/{script}"], cwd=ROOT,
        capture_output=True, text=True, encoding="utf-8", check=False, timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr

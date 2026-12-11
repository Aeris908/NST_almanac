"""Настоящий CLI fixture: чистый старт CI и унаследованный sitecustomize."""

import os
import re
import subprocess
import sys

import pytest
from run_offline import ROOT


@pytest.mark.parametrize("inherited", (False, True), ids=("fresh-ci", "inherited-guard"))
def test_fixture_cli_keeps_two_builds_validation_and_guard(inherited):
    """Сравнить два независимых файла и выполнить штатные запреты в обоих режимах запуска."""
    environment = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    assert environment.get("NST_TEST_BOOTSTRAP"), "Тест должен запускаться с offline-защитой"
    if inherited:
        arguments = [str(ROOT / "tests" / "fixture_db.py")]
    else:
        # Как в новом Actions-процессе: runner сам создаёт первый bootstrap.
        for name in ("NST_TEST_BOOTSTRAP", "PYTHONPATH"):
            environment.pop(name, None)
        arguments = [str(ROOT / "tests" / "run_offline.py"), "--script", "tests/fixture_db.py"]

    result = subprocess.run(
        [sys.executable, "-B", *arguments], cwd=ROOT, env=environment,
        capture_output=True, text=True, encoding="utf-8", timeout=120, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    digests = re.findall(r"SHA-256 содержимого: ([0-9a-f]{64})", result.stdout)
    assert len(digests) == 3, result.stdout
    assert len(set(digests)) == 1, result.stdout
    assert result.stdout.count("OK: инварианты матчей") == 2, result.stdout
    assert "Тестовая БД воспроизводится побайтово" in result.stdout
    assert "чтение .env, рабочей БД, внешний DNS и внешние соединения запрещены" in result.stdout
    assert "Унаследованные секреты очищаются в дочернем Python; тестовые подмены доступны" in result.stdout

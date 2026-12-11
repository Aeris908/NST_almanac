"""Локальные детерминированные аватары вместо внешнего сервиса DiceBear.

Раньше заглушка игрока была внешним URL генератора аватаров. На странице
сотен карточек это означало столько же внешних HTTP-запросов: событие ``load``
ждало их и растягивало загрузку на десятки секунд. Здесь аватар собирается как
небольшой SVG ``data:`` URI — без сети, без файлов и без состояния сборки.

Алгоритм намеренно повторён в ``avatars.js`` (FNV-1a по UTF-8, та же палитра):
Python кладёт URI в payload страницы, а JS считает такой же URI для ников,
появившихся уже в браузере. ``tests/test_avatars.py`` проверяет совпадение.
"""

BACKGROUND = ("#183c5c", "#1e293b", "#234568", "#2d1b4e", "#3f2d1c")
ACCENT = ("#ffcb05", "#38bdf8", "#22c55e", "#f8fafc", "#c084fc")


def _hash(name: str) -> int:
    """FNV-1a 32-bit over UTF-8; тот же алгоритм, что в avatars.js."""
    value = 0x811C9DC5
    for byte in str(name).encode("utf-8"):
        value ^= byte
        value = (value * 0x01000193) & 0xFFFFFFFF
    return value


def fallback_avatar(name: str) -> str:
    """Сгенерировать пиксельный аватар по нику: ``data:image/svg+xml,...``."""
    from urllib.parse import quote

    value = _hash(name)
    background = BACKGROUND[value % len(BACKGROUND)]
    accent = ACCENT[(value >> 8) % len(ACCENT)]
    cells = []
    for row in range(5):
        for column in range(3):
            if (value >> ((row * 3 + column) % 24)) & 3:
                for x in (column, 4 - column):
                    cells.append(
                        '<rect x="{}" y="{}" width="8" height="8"/>'.format(x * 8, row * 8 + 8)
                    )
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 40" shape-rendering="crispEdges">'
        '<rect width="40" height="40" fill="{}"/>'
        '<g fill="{}">{}</g></svg>'
    ).format(background, accent, "".join(cells))
    return "data:image/svg+xml," + quote(svg, safe="")

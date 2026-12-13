"""Статическая хронология NST без изменения БД и без общей пересборки.

Интеграция: ``build_page(db_path, output, assets=None)``; output — HTML-файл,
assets — каталог для timeline.css (по умолчанию рядом с HTML). CLI требует
явный --output; --assets позволяет отделить ассеты. Другие страницы не меняются.
"""

import argparse
import hashlib
import os
import re
import sqlite3
import stat
import tempfile
from collections import defaultdict
from html import escape
from pathlib import Path
from urllib.parse import quote

from portal.season_links import season_url, year_spans
from portal.templates import group_thousands, reader_nav, render
from portal.timeline import DEFAULT_DB, build_timeline, safe_source_url

ROOT = Path(__file__).resolve().parent
ASSETS = ("timeline.css",)
OUTPUT_NAME = "timeline.html"
PUBLIC_ORIGIN = "https://almanac.nekketsu.site"
YEAR_FILE = re.compile(r"timeline-([0-9]{4}|undated)(?:-([0-9a-f]{20}))?\.html")
YEAR_PREFIX = b"<!doctype html>\n<!-- nst-timeline-year:v1 "
TYPE_LABELS = {"tournament": "Турнир в БД", "document": "Документ без матчей",
               "archive_records": "Календарные отметки архива"}
PRECISION_LABELS = {"exact": "День поля известен", "year": "Только год",
                    "year_range": "Диапазон лет", "unknown": "Дата неизвестна"}


def _esc(value):
    return escape(str(value), quote=True)


def _links(urls, limit=6):
    allowed = sorted({url for value in urls if (url := safe_source_url(value))})
    if not allowed:
        return "<p>Допустимых внешних ссылок в этой выборке нет.</p>"
    items = "".join(f'<li><a href="{_esc(url)}" rel="noopener noreferrer">{_esc(url)}</a></li>'
                    for url in allowed[:limit])
    return (f'<ul class="source-links">{items}</ul>'
            f'<p class="muted">Показано {min(limit, len(allowed))} из {len(allowed)} сохранённых адресов. '
            'Ссылки относятся к архивным строкам, а не независимо подтверждают год турнира.</p>')


def _row_evidence(item):
    pairs = [("Строка БД", f"matches#{item['id']}")]
    pairs.extend((key, item.get(key)) for key in ("played_on", "date_precision", "source", "source_ref",
                                                "source_locator", "source_page", "source_date_raw"))
    body = "".join(f"<dt>{_esc(key)}</dt><dd>{_esc(value if value is not None else 'не сохранено')}</dd>"
                   for key, value in pairs)
    return f'<dl class="provenance">{body}</dl>'


def _evidence(event):
    parts = [(f'<p>Запись контейнера: <code>{_esc(event["record"])}</code>. '
              'Идентификатор относится только к этому срезу БД.</p>')]
    if event["type"] == "archive_records":
        parts.append("<h4>Граничные строки календарной выборки</h4>")
        parts.extend(_row_evidence(item) for item in event["date"]["evidence"])
    else:
        parts.append("<h4>Явные поля периода</h4>")
        if not event["date"]["evidence"]:
            parts.append("<p>Явный год в полях датировки не сохранён.</p>")
        for item in event["date"]["evidence"]:
            parts.append(f'<p><code>{_esc(item["record"])} · {_esc(item["field"])}</code>: '
                         f'{_esc(item["value"])}</p>')
    for doc in event["documents"]:
        parts.append(f'<p>Документ <code>tournament_docs#{doc["id"]}</code>, '
                     f'ключ <code>{_esc(doc["doc_key"])}</code>: {_esc(doc["title"])}.</p>')
        if doc["metadata"].get("archive_note"):
            parts.append('<p class="carrier-note"><strong>Примечание носителя:</strong> '
                         f'{_esc(doc["metadata"]["archive_note"])}</p>')
    if event["sources"]:
        parts.append("<h4>Источники строк и примеры provenance</h4>")
        for source in event["sources"]:
            parts.append(f'<p><code>{_esc(source["source"])}</code>: {source["rows"]} строк.</p>')
            parts.append(_row_evidence(source["example"]))
    for standing in event["standings"]:
        parts.append(f'<p>Итоговая таблица <code>standings#{standing["id"]}</code>: '
                     f'{_esc(standing["source"])} · {_esc(standing["source_ref"])} · '
                     f'{_esc(standing["source_locator"] or "место не сохранено")}</p>')
    parts.append("<h4>Сохранённые ссылки</h4>")
    parts.append(_links(event["links"]))
    return "".join(parts)


def _time(value):
    label = ".".join(reversed(value.split("-"))) if len(value) == 10 else value
    return f'<time datetime="{_esc(value)}">{_esc(label)}</time>'


def _season_actions(event, nested):
    """Не выдаём кубковую сетку за регулярную таблицу и не меняем ссылки источника."""
    league = event.get("football_league")
    if not league or not season_url(event["season"]):
        return ""
    root = "../" if nested else ""
    knockout = event["kind"] == "cup" or league.casefold() == "плей-офф"
    targets = [("Матчи", "matches"), ("Сетка", "playoff") if knockout else ("Таблица", "tables")]
    links = "".join(
        f'<a href="{root}{_esc(season_url(event["season"], league, view))}" '
        f'aria-label="{label} · {_esc(event["title"])}">{label}</a>' for label, view in targets)
    return f'<div class="season-actions">{links}</div>'


def _card(event, *, detail_url=None, related=None, permalink=None):
    period = event["date"]
    if period["precision"] == "unknown":
        date_html = "Год неизвестен · месяц и день неизвестны"
    else:
        date_html = _time(period["start"])
        if period["end"] != period["start"]:
            date_html += f' — {_time(period["end"])}'
        if period["precision"] in {"year", "year_range"}:
            date_html += " · месяц и день неизвестны"
    if detail_url is not None:
        identity = _esc(event["id"])
        return (f'<li class="timeline-item"><article class="clean-card event-card" id="{identity}" '
                f'aria-labelledby="{identity}-title"><p class="event-date">{date_html}</p>'
                f'<h3 id="{identity}-title"><a href="{_esc(detail_url)}#{identity}">{_esc(event["title"])}</a></h3>'
                f'<p class="event-meta">{TYPE_LABELS[event["type"]]} · {_esc(event["discipline"])}</p>'
                f'{_season_actions(event, False)}</article></li>')
    if related is None:
        related = lambda identity: "#" + identity
    permanent = (f'<p><a rel="bookmark" href="{_esc(permalink)}">Постоянная ссылка на событие</a></p>'
                 if permalink else "")
    coverage = event["coverage"]
    precisions = ", ".join(f"{key}: {value}" for key, value in coverage["precisions"].items()) or "нет строк"
    flags = "".join(f"<li>{_esc(flag)}</li>" for flag in event["flags"])
    parent = (f'<p><a href="{_esc(related(event["parent_id"]))}">К записи турнира и ограничениям</a></p>'
              if event["parent_id"] else "")
    observations = ""
    if event["type"] != "archive_records" and event["dated_record_years"]:
        observations = '<p>Календарные отметки строк: ' + ", ".join(
            f'<a href="{_esc(related(event["id"] + "-records-" + str(year)))}">{year}</a>'
            for year in event["dated_record_years"]) + ". Это не сроки турнира.</p>"
    return f'''<li class="timeline-item">
      <article class="clean-card event-card" id="{_esc(event['id'])}" aria-labelledby="{_esc(event['id'])}-title">
        <div class="event-meta"><span class="event-type">{TYPE_LABELS[event['type']]}</span>
          <span class="precision">{PRECISION_LABELS[period['precision']]}</span></div>
        <p class="event-date">{date_html}</p>
        <h3 id="{_esc(event['id'])}-title">{_esc(event['title'])}</h3>
        <p class="event-season">{_esc(event['discipline'])} · сезон/категория: {_esc(event['season'])}</p>
        {_season_actions(event, bool(permalink))}
        <p>Архивных записей о матчах: {coverage['rows']}. С точной датой: {coverage['dated_rows']}.
          У одной встречи может быть несколько записей.</p>
        {permanent}{observations}{parent}<ul class="uncertainty">{flags}</ul>
        <details><summary>Источники и происхождение дат</summary>
          <p class="muted">date_precision: {_esc(precisions)}. Строк со связью duplicate_of:
            {coverage['duplicate_marked_rows']}; эта связь сама по себе их не скрывает.</p>
          {_evidence(event)}</details>
      </article></li>'''


def build_html(dataset, stylesheet="timeline.css", *, details=None, index_name=OUTPUT_NAME):
    """Серверный HTML: всё видно без JS, пользовательские значения экранируются."""
    details = details or {}
    years, undated = defaultdict(list), []
    for event in dataset["events"]:
        if event["date"]["start"]:
            years[event["date"]["start"][:4]].append(event)
        else:
            undated.append(event)
    nav = "".join(f'<a href="#year-{year}">{year}</a>' for year in sorted(years))
    sections = []
    for year, events in sorted(years.items()):
        title = f'<a href="{_esc(details[year])}">{year}</a>' if year in details else year
        sections.append(f'<section class="year-section" aria-labelledby="year-{year}">'
                        f'<h2 id="year-{year}">{title}</h2><ol class="timeline-list">'
                        + "".join(_card(event, detail_url=details.get(year)) for event in events) + "</ol></section>")
    if not sections:
        sections.append('<p class="empty-state">Подтверждаемых календарных отметок в этой выборке нет.</p>')
    undated_html = "".join(_card(event, detail_url=details.get("undated")) for event in undated)
    if not undated_html:
        undated_html = '<li class="empty-state">Недатированных записей в этой выборке нет.</li>'
    stats = dataset["stats"]
    exclusions = ", ".join(f"{key}: {value}" for key, value in stats["excluded_rows"].items()) or "нет"
    return render("timeline_page.html", {
        "TIMELINE_CANONICAL": _esc(f"{PUBLIC_ORIGIN}/{index_name}"),
        "TIMELINE_YEARS": year_spans(years) or "нет записей с подтверждённым годом",
        "TIMELINE_CSS": _esc(stylesheet), "YEAR_NAV": nav, "TIMELINE_SECTIONS": "".join(sections),
        "UNDATED_EVENTS": undated_html, "TOURNAMENT_COUNT": group_thousands(stats["tournaments"]),
        "DOCUMENT_COUNT": stats["types"].get("document", 0),
        "RECORD_GROUP_COUNT": stats["types"].get("archive_records", 0),
        "UNDATED_COUNT": stats["undated_events"], "ROW_COUNT": group_thousands(stats["rows"]),
        "DATED_ROW_COUNT": group_thousands(stats["dated_rows"]), "EXCLUSIONS": _esc(exclusions),
        "REJECTED_LINKS": stats["rejected_links"], "PENDING_IMPORTS": stats["pending_imports"],
        "UNASSIGNED_IMPORTS": stats["unassigned_imports"],
    })


def _year_prefix(index_name, year):
    return YEAR_PREFIX + f"owner={index_name.encode().hex()} group={year} sha256=".encode("ascii")


def _year_pages(events, index_name, stylesheet):
    """Публичный адрес года не зависит от содержимого; адрес события не зависит даже от года."""
    groups = defaultdict(list)
    for event in events:
        groups[(event["date"]["start"] or "")[:4] or "undated"].append(event)
    pages = {}
    for year, group in groups.items():
        ids = {event["id"] for event in group}
        def related(identity):
            return ("#" if identity in ids else "../" + index_name + "#") + identity
        label = "Без подтверждённой датировки" if year == "undated" else year
        cards = "".join(_card(event, related=related, permalink=f"../{index_name}#{event['id']}")
                        for event in group)
        name = f"timeline-{year}.html"
        canonical = f"{PUBLIC_ORIGIN}/site-data/{name}"
        body = (f'<html lang="ru"><head><meta charset="utf-8">'
                f'<meta name="viewport" content="width=device-width, initial-scale=1">'
                f'<title>Хронология · {_esc(label)} · NST</title>'
                f'<link rel="canonical" href="{_esc(canonical)}"><meta property="og:url" content="{_esc(canonical)}">'
                f'<link rel="stylesheet" href="{_esc(stylesheet)}">'
                f'<link rel="stylesheet" href="../portal-nav.css"></head><body>'
                f'<a class="skip-link" href="#year-main">К событиям года</a>'
                f'<header class="site-header nst-reader-head">{reader_nav("timeline_page.html", nested=True)}</header>'
                f'<main class="timeline-wrap" id="year-main" tabindex="-1"><a href="../{_esc(index_name)}#'
                f'{"undated" if year == "undated" else "year-" + year}">← Все годы</a><h1>{_esc(label)}</h1>'
                f'<ol class="timeline-list">{cards}</ol></main></body></html>').encode("utf-8")
        header = _year_prefix(index_name, year) + hashlib.sha256(body).hexdigest().encode("ascii") + b" -->\n"
        pages[year] = (name, header + body)
    return pages


def _checked_destination(value, *, directory=False):
    """Проверить все компоненты до resolve: ссылки/junction/reparse не разрешены."""
    path = Path(value).absolute()
    if os.name == "nt" and any(":" in part for part in path.parts[1:]):
        raise ValueError("Путь записи не может содержать альтернативный поток NTFS")
    for item in (*reversed(path.parents), path):
        try:
            info = item.lstat()
        except FileNotFoundError:
            continue
        if (stat.S_ISLNK(info.st_mode)
                or getattr(item, "is_junction", lambda: False)()
                or getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)):
            raise ValueError(f"Путь записи содержит ссылку/junction/reparse: {item}")
        is_directory = directory or item != path
        if is_directory and not stat.S_ISDIR(info.st_mode):
            raise ValueError(f"Вместо каталога записи находится файл: {item}")
        if not is_directory and not stat.S_ISREG(info.st_mode):
            raise ValueError(f"Путь записи не является обычным файлом: {item}")
    return path.resolve()


def _same_file(left, right):
    """Учитывать не только имена, но и жёсткие ссылки на один файл."""
    return left == right or (left.exists() and right.exists() and left.samefile(right))


def _check_targets(output, assets, db_path):
    output = _checked_destination(output)
    assets = _checked_destination(assets, directory=True)
    css = _checked_destination(assets / ASSETS[0])
    if output.suffix.lower() != ".html":
        raise ValueError("--output должен указывать на HTML-файл")
    if _same_file(output, css) or output in css.parents or css in output.parents:
        raise ValueError("HTML и CSS не могут занимать один путь или заменять родительский каталог")
    source_css = ROOT / ASSETS[0]
    protected = [db_path, *(Path(str(db_path) + suffix) for suffix in ("-wal", "-shm", "-journal")),
                 source_css, ROOT / "templates" / "timeline_page.html"]
    for target in (output, css):
        for source in protected:
            # Штатная сборка рядом с исходным CSS использует его без перезаписи.
            if target == css == source == source_css:
                continue
            if _same_file(target, source):
                raise ValueError(f"Выходной файл совпадает с БД или исходным ассетом: {target}")
    return output, assets, css


def _publish_file(target, content, check, mode=0o644):
    """Заменить файл целиком: не открывать существующий target для усечения."""
    check()
    descriptor, temporary = tempfile.mkstemp(prefix=".nst-timeline-", suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content)
            if os.name == "posix":
                os.fchmod(handle.fileno(), mode)  # Только наш новый публичный файл, не прежний inode.
        check()
        os.replace(temporary, target)
    finally:
        Path(temporary).unlink(missing_ok=True)


def build_page(db_path, output, assets=None):
    """Записать HTML/CSS в обычные пути, не перезаписывая БД и исходные ассеты.

    Каждый файл заменяется атомарно; цельность общего релиза обеспечивает wrapper.
    Каталог сборки должен принадлежать сборщику, без конкурентной подмены родителей.
    """
    db_path = Path(db_path).resolve(strict=True)
    output = Path(output).absolute()
    assets = Path(assets).absolute() if assets is not None else output.parent
    output, assets, css_path = _check_targets(output, assets, db_path)

    def check():
        _check_targets(output, assets, db_path)

    dataset = build_timeline(db_path)
    stylesheet = quote(os.path.relpath(css_path, output.parent).replace("\\", "/"), safe="/.-")
    # Если выборка уменьшилась, всё ещё существующий год не должен потерять свой URL.
    detail_root = _checked_destination(output.parent / "site-data", directory=True)
    index_name = quote(output.name, safe="")
    detail_css = quote(os.path.relpath(css_path, detail_root).replace(os.sep, "/"), safe="/.-")
    pages = _year_pages(dataset["events"], index_name, detail_css)

    def check_detail(target):
        _check_targets(target, assets, db_path)
        if _same_file(output, target):
            raise ValueError("Индекс и страница года должны иметь разные пути")

    desired = {detail_root / name: body for name, body in pages.values()}
    stale = []
    # Удаляем только собственные страницы: имя недостаточно. В старом формате
    # проверяем содержание генератора, обратную ссылку и digest предыдущего адреса.
    if detail_root.exists():
        for target in sorted(detail_root.iterdir()):
            match = YEAR_FILE.fullmatch(target.name)
            if not match:
                continue
            check_detail(target)
            year, digest = match.groups()
            with target.open("rb") as file:
                owner_prefix = _year_prefix(index_name, year)
                prefix = file.read(max(160, len(owner_prefix) + 70))
                owned = False
                if digest is None and prefix.startswith(owner_prefix):
                    signature, _, body = (prefix[len(owner_prefix):] + file.read()).partition(b" -->\n")
                    owned = signature == hashlib.sha256(body).hexdigest().encode("ascii")
                if digest and prefix.startswith(b'<!doctype html><html lang="ru"><head><meta charset="utf-8">'):
                    body = prefix + file.read()
                    back = f'<main class="timeline-wrap"><a href="../{_esc(index_name)}#'.encode()
                    owned = back in body and hashlib.sha256(body).hexdigest().startswith(digest)
            if target in desired and not owned:
                raise ValueError(f"Страница года не принадлежит генератору: {target}")
            if owned and target not in desired:
                stale.append(target)

    html = build_html(dataset, stylesheet, details={year: "site-data/" + name
                                                     for year, (name, _) in pages.items()}, index_name=index_name)
    css = (ROOT / ASSETS[0]).read_bytes()
    check()
    output.parent.mkdir(parents=True, exist_ok=True)
    assets.mkdir(parents=True, exist_ok=True)
    if desired:
        detail_root.mkdir(exist_ok=True)
    # В production весь набор меняет существующий stage/rollback релиза. При прямом
    # вызове CLI откатываем свои замены при обычном отказе записи в середине сборки.
    changes = []
    if css_path != ROOT / ASSETS[0]:
        changes.append((css_path, css, check))
    changes.extend((path, body, lambda p=path: check_detail(p)) for path, body in desired.items())
    changes.append((output, html.encode("utf-8"), check))
    changes.extend((path, None, lambda p=path: check_detail(p)) for path in stale)
    applied = []
    try:
        for target, content, verify in changes:
            verify()
            previous = target.read_bytes() if target.exists() else None
            mode = stat.S_IMODE(target.stat().st_mode) if previous is not None else None
            if previous == content and (os.name != "posix" or mode == 0o644):
                continue
            if content is None:
                target.unlink()
            else:
                _publish_file(target, content, verify)
            applied.append((target, previous, mode, verify))
    except BaseException:
        for target, previous, mode, verify in reversed(applied):
            verify()
            if previous is None:
                target.unlink()
            else:
                _publish_file(target, previous, verify, mode=mode)
        raise
    return {"output": output, "assets": [css_path], "stats": dataset["stats"]}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Хронология NST из локальной SQLite, только чтение")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB, help="Существующий SQLite-срез")
    parser.add_argument("--output", type=Path, required=True, help="Выходной HTML-файл")
    parser.add_argument("--assets", "--assets-dir", type=Path, help="Каталог CSS; по умолчанию рядом с HTML")
    args = parser.parse_args(argv)
    try:
        result = build_page(args.db, args.output, args.assets)
    except (OSError, ValueError, sqlite3.Error) as exc:
        parser.exit(1, f"Хронология не собрана: {exc}\n")
    stats = result["stats"]
    print(f"Хронология: {result['output']} | турниров: {stats['tournaments']}, "
          f"документов без матчей: {stats['types'].get('document', 0)}, "
          f"групп календарных отметок: {stats['types'].get('archive_records', 0)}, "
          f"без датировки: {stats['undated_events']}")
    return result


if __name__ == "__main__":
    main()

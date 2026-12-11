"""Независимая R4: воспроизводимые носители, SAME-SLICE размеры, readonly и DOM/Node."""

import copy
import hashlib
import json
import re
import sqlite3
import subprocess
import uuid
from contextlib import closing
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CANONICAL_KEY = ("acme_basketball", "a49cd26cc30d4695ad2d:5")


def embedded(page):
    return json.loads(re.search(r"const ACME\s*=\s*(\{.*?\});\s*</script>", page, re.DOTALL)[1])


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def legacy_fulltext(connection):
    """Прежняя полная проекция из ревизий, независимо от нового catalog writer.

    Формат соответствует build_wiki.py в HEAD 64dc063. Никакие ignored baseline
    не нужны: ожидаемые байты получаются из тех же опубликованных ревизий.
    """
    from db import wiki_render

    rows = connection.execute(
        "select a.slug, r.title, r.body_html, r.published_at, r.revision "
        "from wiki_articles a join wiki_revisions r on r.article_id=a.id "
        "where a.deleted_at is null and r.published_at is not null "
        "and r.revision=(select max(p.revision) from wiki_revisions p "
        "where p.article_id=a.id and p.published_at is not null)"
    ).fetchall()
    result = []
    for slug, title, body, published, revision in rows:
        rendered = wiki_render.render_html(body)
        excerpt = " ".join(rendered.body_text.split())
        if len(excerpt) > 220:
            excerpt = excerpt[:220].rsplit(" ", 1)[0].rstrip(" ,;:.—-") + "…"
        hashed = json.dumps([title, rendered.body_html], ensure_ascii=False, separators=(",", ":"))
        result.append({"slug": slug, "title": title, "url": f"/wiki/{slug}.html",
                       "excerpt": excerpt, "text": rendered.body_text, "published_at": published,
                       "revision": revision, "hash": hashlib.sha256(hashed.encode()).hexdigest()})
    result.sort(key=lambda item: (item["title"].casefold(), item["slug"]))
    return (json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode()


@pytest.fixture(scope="module")
def reviewed(tmp_path_factory):
    """Один новый срез из Git-носителей; после подготовки только mode=ro + query_only."""
    from fixture_db import FIXED_TIME, build_fixture, close_connections, logical_digest

    import build_acme_basketball_page as acme
    import build_wiki
    from db import edit, store, validate, wiki_import

    target = tmp_path_factory.mktemp("r4-task10")
    snapshot = build_fixture(target / "source.db")
    # Только синтетическая fixture: не факт о production и не чтение прежней БД.
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(edit, "_now", lambda: FIXED_TIME)
        patch.setattr(edit.uuid, "uuid4", lambda: uuid.UUID("00000000-0000-4000-8000-000000000010"))
        with closing(edit.connect(snapshot)) as connection:
            games = connection.execute("select id, phase from matches where source=? and source_ref=?",
                                       CANONICAL_KEY).fetchall()
            assert len(games) == 1 and games[0]["phase"] == "overtime"
            edit.set_score(connection, games[0]["id"], 78, 78, "Синтетическая fixture R4")
        imported = wiki_import.import_archive(db_path=snapshot, apply=True, editor="Тестовый архив R4")
        assert imported["new"] == imported["total"] == 749
        # DEFAULT datetime('now') журнала не использует edit._now. Нормализуем
        # только служебные часы синтетической операции; VACUUM убирает старые байты.
        with closing(edit.connect(snapshot)) as connection:
            connection.execute("update corrections set created_at=? where editor=?",
                               (FIXED_TIME, "Синтетическая fixture R4"))
            connection.commit()
            connection.execute("vacuum")

    guarded = [snapshot, ROOT / "acme-basketball.html", ROOT / "wiki/index.html",
               ROOT / "wiki/search-index.json", ROOT / "deploy/acme-basketball.html"]
    guarded = [path for path in guarded if path.is_file()]
    before = {path: digest(path) for path in guarded}
    connections = []

    def readonly(path=None):
        assert Path(path).resolve() == snapshot.resolve(), "Ревью не читает рабочую БД"
        connection = sqlite3.connect(snapshot.as_uri() + "?mode=ro&immutable=1", uri=True)
        connection.create_function("fold", 1, store.fold, deterministic=True)
        connection.execute("PRAGMA query_only=ON")
        assert connection.execute("PRAGMA query_only").fetchone()[0] == 1
        connections.append(str(path))
        return connection

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(store, "connect", readonly)
        # Читатель вызывается один раз. Обе HTML-проекции получают один и тот же
        # снимок и один шаблон, поэтому размер не смешивает reader/statistics drift.
        carrier = acme.load_data(snapshot)
        carrier_before = copy.deepcopy(carrier)
        full_page = acme.build_html(carrier)
        lazy_page = acme.build_html(carrier, chunk_dir=target / "site-data")
        assert carrier == carrier_before, "Измерение не должно менять исходный payload"
        with closing(readonly(snapshot)) as connection:
            expected_wiki = legacy_fulltext(connection)
            counts = {name: connection.execute(f"select count(*) from {name}").fetchone()[0]
                      for name in ["matches", "wiki_articles", "wiki_revisions"]}
        with close_connections():
            assert validate.run(snapshot) == 0
        wiki_result = build_wiki.main(snapshot, target / "wiki")
    full = embedded(full_page)
    for name, text in [("acme-basketball.html", lazy_page), ("acme-full.html", full_page),
                       ("acme-full.json", json.dumps(full, ensure_ascii=False))]:
        (target / name).write_text(text, encoding="utf-8", newline="\n")
    (target / "wiki-fulltext-before.json").write_bytes(expected_wiki)
    for name in ["site-data.js", "acme-basketball.js", "wiki/assets/wiki.js"]:
        destination = target / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes((ROOT / name).read_bytes())

    # SAME-SLICE вики: одинаковые HTML/JS/CSS, меняется только eager fulltext → catalog.
    # Это контролируемое сравнение bootstrap-байтов, не старый релиз и не HTTP timing.
    common_wiki = (target / "wiki/index.html").stat().st_size
    common_wiki += sum((ROOT / name).stat().st_size for name in ["wiki/assets/wiki.js", "wiki/assets/wiki.css"])
    metrics = {
        "same_slice_acme_html_before": len(full_page.encode()),
        "same_slice_acme_html_after": len(lazy_page.encode()),
        "same_slice_acme_json_before": len(json.dumps(full, ensure_ascii=False).encode()),
        "same_slice_acme_json_after": len(json.dumps(embedded(lazy_page), ensure_ascii=False).encode()),
        "canonical_acme_html": len(lazy_page.encode()),
        "canonical_matches": len(full["matches"]),
        "wiki_bootstrap_before": common_wiki + len(expected_wiki),
        "wiki_bootstrap_after": common_wiki + (target / "wiki/catalog-index.json").stat().st_size,
        "wiki_fulltext_bytes": (target / "wiki/search-index.json").stat().st_size,
        "snapshot_sha256": before[snapshot], "fixture_logical_sha256": logical_digest(snapshot),
        "fixture_counts": counts,
        "canonical_override": {"source": CANONICAL_KEY[0], "source_ref": CANONICAL_KEY[1], "scores": [78, 78]},
        "readonly_connections": len(connections),
        "measurement": "SAME-SLICE; UTF-8 LF; общие шаблоны/ассеты; не HTTP-время",
    }
    (target / "r4-metrics.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    assert {path: digest(path) for path in guarded} == before
    print("R4 sandbox:", target)
    print("R4 метрики:", json.dumps(metrics, ensure_ascii=False))
    yield {"path": target, "full": full, "bootstrap": embedded(lazy_page),
           "wiki": wiki_result, "metrics": metrics}
    assert {path: digest(path) for path in guarded} == before


def test_readonly_slice_reconstructs_all_742_canonical_matches(reviewed):
    full, bootstrap, target = reviewed["full"], reviewed["bootstrap"], reviewed["path"]
    assert len(full["matches"]) == 742
    assert len(full["archive"]["tournaments"]) == 14
    assert len(full["archive"]["players"]) == 108
    index = json.loads((target / bootstrap["match_index"]["lazy_url"]).read_text(encoding="utf-8"))
    recovered = [json.loads((target / row["lazy_url"]).read_text(encoding="utf-8")) for row in index["matches"]]
    assert recovered == full["matches"]
    assert len({(game["source"], game["source_ref"]) for game in recovered}) == 742
    carrier = json.loads((ROOT / "data/acme_basketball.json").read_text(encoding="utf-8"))
    expected_keys = {("acme_basketball", game["ref"]) for game in carrier["matches"] if not game.get("review")}
    assert {(game["source"], game["source_ref"]) for game in recovered} == expected_keys
    assert any(game["scores_final"] and game["scores"] == [78, 78] and game["phase"] == "overtime"
               for game in recovered)
    canonical = [game for game in recovered if (game["source"], game["source_ref"]) == CANONICAL_KEY]
    assert len(canonical) == 1 and canonical[0]["scores"] == [78, 78] and canonical[0]["scores_final"] is True


def test_bootstrap_has_no_protocols_histories_or_raw_sources(reviewed):
    data = reviewed["bootstrap"]
    assert data["matches"] == [] and data["archive"]["series"] == []
    # Parity — небольшое открытое доказательство расхождения, а не полный протокол.
    text = json.dumps({key: value for key, value in data.items() if key != "parity"}, ensure_ascii=False)
    for field in ['"source_text"', '"source_locator"', '"source_page"', '"match_refs"', '"rivals"']:
        assert field not in text
    assert data["parity"] == reviewed["full"]["parity"]


def test_generated_chunks_have_content_hash_and_no_missing_local_links(reviewed):
    target = reviewed["path"]

    def links(value):
        if isinstance(value, dict):
            for key, child in value.items():
                if key == "lazy_url":
                    yield child
                else:
                    yield from links(child)
        elif isinstance(value, list):
            for child in value:
                yield from links(child)

    objects = [reviewed["bootstrap"]]
    for file in (target / "site-data").glob("*.json"):
        assert file.name == digest(file)[:20] + ".json"
        objects.append(json.loads(file.read_text(encoding="utf-8")))
    for value in objects:
        for url in links(value):
            assert re.fullmatch(r"site-data/[a-f0-9]{20}\.json", url)
            assert (target / url).is_file()


def test_wiki_keeps_identical_fulltext_and_catalog_projection(reviewed):
    target = reviewed["path"] / "wiki"
    assert reviewed["wiki"] == {"articles": 749, "empty": 140}
    assert digest(target / "search-index.json") == digest(reviewed["path"] / "wiki-fulltext-before.json")
    full = json.loads((target / "search-index.json").read_text(encoding="utf-8"))
    catalog = json.loads((target / "catalog-index.json").read_text(encoding="utf-8"))
    assert catalog == [{key: value for key, value in row.items() if key != "text"} for row in full]
    manifest = json.loads((target / ".nst-wiki-manifest.json").read_text(encoding="utf-8"))
    assert {"catalog-index.json", "search-index.json"} <= set(manifest["files"])


def test_comparable_payload_size_reduction_not_network_timing(reviewed):
    metrics = reviewed["metrics"]
    # Не абсолютные байты ignored исторической копии: каждый знаменатель проверен
    # по сохранённому full-файлу с теми же 742 матчами, 14 турнирами и 108 досье.
    assert metrics["canonical_matches"] == 742
    assert metrics["same_slice_acme_html_before"] == (reviewed["path"] / "acme-full.html").stat().st_size
    assert metrics["same_slice_acme_html_after"] == (reviewed["path"] / "acme-basketball.html").stat().st_size
    assert metrics["same_slice_acme_html_before"] > metrics["same_slice_acme_json_before"] > 0
    assert metrics["same_slice_acme_html_after"] < metrics["same_slice_acme_html_before"] / 10
    assert metrics["same_slice_acme_json_after"] < metrics["same_slice_acme_json_before"] / 10
    assert metrics["wiki_fulltext_bytes"] == (reviewed["path"] / "wiki-fulltext-before.json").stat().st_size
    assert metrics["wiki_bootstrap_after"] < metrics["wiki_bootstrap_before"] * 0.3


def test_independent_dom_adversarial_loading_retry_and_deep_links(reviewed):
    run = subprocess.run(["node", str(ROOT / "tests/review_frontend.cjs"),
                          str(reviewed["path"]), "--task10", "--strict"],
                         cwd=ROOT, capture_output=True, text=True, encoding="utf-8", check=False,
                         timeout=180)
    (reviewed["path"] / "r4-dom-report.txt").write_text(run.stdout + run.stderr, encoding="utf-8")
    records = [json.loads(line) for line in run.stdout.splitlines() if line.startswith("{")]
    gaps = [row for row in records if row.get("result") == "GAP"]
    print(run.stdout)
    assert len([row for row in records if row.get("result") == "PASS"]) == 40, run.stdout
    assert run.returncode == 0, json.dumps(gaps, ensure_ascii=False, indent=2) + run.stderr

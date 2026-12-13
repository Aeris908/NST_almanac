"""Контракт ACME-чанков проверяется на носителях, без сборки сайта и рабочей БД."""

import copy
import hashlib
import json
import re
import subprocess
from pathlib import Path

import pytest

from portal.acme_archive import build_archive
from portal.acme_chunks import acme_summary
from portal.acme_stats import build_statistics
from portal.templates import json_for_script

ROOT = Path(__file__).resolve().parents[1]


def sample_payload():
    """Два турнира, алиасы, исходная таблица и овертайм с исходным текстом."""
    matches = []
    for ref, tournament, sides, score in (
        ("m1", "Кубок & ACME", [["A"], ["B"]], [78, 78]),
        ("m2", "Кубок & ACME", [["a"], ["B"]], [90, 80]),
        ("m3", "Командный", [["A", "B"], ["a", "Игрок / Я"]], [60, 50]),
    ):
        matches.append({
            "ref": ref, "tournament": tournament, "season": "Сезон 1",
            "kind": "team" if ref == "m3" else "cup",
            "format": "2x2" if ref == "m3" else "1x1", "stage": "Финал",
            "league": "Лига", "tour": None, "sides": sides, "scores": score,
            "phase": "overtime" if ref == "m1" else "regular", "technical": False,
            "overtime_score": [12, 24] if ref == "m1" else None,
            "series_ref": None, "game_index": None, "played_on": None,
            "source_text": f"Полный исходник {ref}: </script><img src=x onerror=alert(1)>",
            "source_page": "topic-1", "source_locator": f"topic-1#{ref}",
            "note": "заметка-игла" if ref == "m1" else "",
            "links": [["vk_post", "https://vk.com/topic-66162180_1"]],
        })
    carrier = {
        "matches": matches, "report": [], "player_aliases": {"Альфа": ["A", "a"]},
        "standings": [{
            "ref": "table1", "tournament": "Кубок & ACME", "season": "Сезон 1",
            "kind": "cup", "stage": "Финал", "league": "Лига", "source_page": "p1",
            "source_locator": "Top", "source_text": "Исходная таблица, а не пересчёт",
            "rows": [{"rank": "1", "label": "B", "points": "4"}],
        }],
    }
    return {**build_statistics(carrier), "archive": build_archive(carrier), "matches": matches}


def read_chunk(directory, item):
    return json.loads((directory / Path(item["lazy_url"]).name).read_text(encoding="utf-8"))


def add_synthetic_linked_bracket(payload):
    """Добавляет к тестовому архиву связанную сетку с победителем из источника серии."""
    tournament = next(row for row in payload["archive"]["tournaments"]
                      if row["name"] == "Кубок & ACME")
    series = [row for row in payload["archive"]["series"]
              if row["tournament_id"] == tournament["id"]]
    source = next(row for row in series if row["winner"])
    target = next((row, side) for row in series if row["ref"] != source["ref"]
                  for side, names in enumerate(row["sides"])
                  if names == source["winner"]["names"])
    target, side = target
    tournament["brackets"] = [{
        "name": "Тестовая сетка", "mode": "tree", "note": "Синтетическая связанная сетка",
        "rounds": [
            {"name": "Полуфинал", "order": 1, "series": [source["ref"]]},
            {"name": "Финал", "order": 2, "series": [target["ref"]]},
        ],
        "links": [{"from": source["ref"], "to": target["ref"], "side": side}],
    }]


def urls(value):
    if isinstance(value, dict):
        for key, child in value.items():
            if key == "lazy_url":
                yield child
            else:
                yield from urls(child)
    elif isinstance(value, list):
        for child in value:
            yield from urls(child)


def test_bootstrap_keeps_catalogs_but_not_protocols_or_histories(tmp_path):
    payload = sample_payload()
    before = copy.deepcopy(payload)
    summary = acme_summary(payload, tmp_path)
    assert payload == before
    assert summary["summary"] == payload["summary"]
    assert summary["matches"] == []
    assert summary["archive"]["series"] == []
    assert [row["id"] for row in summary["archive"]["tournaments"]] == [
        row["id"] for row in payload["archive"]["tournaments"]
    ]
    assert [row["player"] for row in summary["archive"]["players"]] == [
        row["player"] for row in payload["archive"]["players"]
    ]
    assert all(row["stats"] == source["stats"] for row, source in zip(
        summary["archive"]["players"], payload["archive"]["players"]
    ))
    for field in ('"source_text"', '"source_locator"', '"match_refs"', '"rivals"', "заметка-игла"):
        assert field not in json.dumps(summary, ensure_ascii=False)
    assert summary["featured"]["display_scores"] == [90, 102]
    assert summary["featured"]["scores"] == [78, 78]


def test_search_index_and_single_protocol_reconstruct_exact_source(tmp_path):
    payload = sample_payload()
    summary = acme_summary(payload, tmp_path)
    index = read_chunk(tmp_path, summary["match_index"])
    assert [row["ref"] for row in index["matches"]] == ["m1", "m2", "m3"]
    assert index["matches"][0]["search_note"] == "заметка-игла"
    assert "source_text" not in json.dumps(index)
    assert [read_chunk(tmp_path, row) for row in index["matches"]] == payload["matches"]


def test_tournament_player_standing_details_keep_every_reference(tmp_path):
    payload = sample_payload()
    summary = acme_summary(payload, tmp_path)
    for brief, full in zip(summary["archive"]["tournaments"], payload["archive"]["tournaments"]):
        detail = read_chunk(tmp_path, brief)
        assert {key: detail[key] for key in full} == full
        assert [row["ref"] for row in detail["matches"]] == full["match_refs"]
        assert [row["ref"] for row in detail["series"]] == full["series_refs"]
        assert all("source_text" not in row for row in detail["matches"])
    for brief, full in zip(summary["archive"]["players"], payload["archive"]["players"]):
        detail = read_chunk(tmp_path, brief)
        assert {key: detail[key] for key in full} == full
        assert [row["ref"] for row in detail["matches"]] == full["match_refs"]
        assert sum(detail["tournament_counts"].values()) == full["stats"]["matches"]
    assert [read_chunk(tmp_path, row) for row in summary["standings"]] == payload["standings"]


def test_chunk_addresses_are_content_hashes_deterministic_and_complete(tmp_path):
    payload = sample_payload()
    first = acme_summary(payload, tmp_path)
    before = {path.name: path.read_bytes() for path in tmp_path.glob("*.json")}
    assert first == acme_summary(payload, tmp_path)
    assert before == {path.name: path.read_bytes() for path in tmp_path.glob("*.json")}
    for name, encoded in before.items():
        assert name == hashlib.sha256(encoded).hexdigest()[:20] + ".json"
        for url in urls(json.loads(encoded)):
            assert re.fullmatch(r"site-data/[0-9a-f]{20}\.json", url)
            assert Path(url).name in before
    assert all(Path(url).name in before for url in urls(first))
    changed = copy.deepcopy(payload)
    changed["matches"][0]["source_text"] += " Правка источника"
    second = acme_summary(changed, tmp_path)
    assert second["featured"]["lazy_url"] != first["featured"]["lazy_url"]
    untouched = next(row for row in first["archive"]["tournaments"] if row["name"] == "Командный")
    assert next(row for row in second["archive"]["tournaments"] if row["id"] == untouched["id"]) == untouched


def test_empty_archive_and_safe_embedded_bootstrap(tmp_path):
    summary = acme_summary({"matches": [], "archive": {}, "featured": None}, tmp_path)
    assert read_chunk(tmp_path, summary["match_index"]) == {"matches": []}
    assert summary["archive"] == {"tournaments": [], "players": [], "series": []}
    summary = acme_summary(sample_payload(), tmp_path)
    assert "</script>" not in json_for_script(summary)


@pytest.mark.parametrize("source_text", ["", None])
def test_confirmed_missing_source_stays_explicit_in_full_chunks(tmp_path, source_text):
    """Пустой исходник допустим; отсутствие поля в повреждённом чанке — другое состояние."""
    payload = sample_payload()
    payload["matches"][0]["source_text"] = source_text
    payload["standings"][0]["source_text"] = source_text
    summary = acme_summary(payload, tmp_path)
    for brief in [summary["featured"], summary["standings"][0]]:
        detail = read_chunk(tmp_path, brief)
        assert "source_text" in detail and detail["source_text"] == source_text
        assert detail["ref"] == brief["ref"]


def test_broken_or_ambiguous_references_fail_instead_of_losing_matches(tmp_path):
    payload = sample_payload()
    payload["matches"].append(copy.deepcopy(payload["matches"][0]))
    with pytest.raises(ValueError, match="повтор ref"):
        acme_summary(payload, tmp_path)
    payload = sample_payload()
    payload["archive"]["players"][0]["match_refs"].append("потерянный")
    with pytest.raises(ValueError, match="нет матчей потерянный"):
        acme_summary(payload, tmp_path)


def test_template_uses_common_loader_and_has_unique_ids():
    from portal.templates import load_template
    template = load_template("acme_compact.html")
    assert template.index('src="site-data.js"') < template.index('src="acme-compact.js"')
    assert 'href="search.html"' in template and 'href="timeline.html"' in template
    identifiers = re.findall(r'\bid="([^"]+)"', template)
    assert len(identifiers) == len(set(identifiers))


def test_client_scenarios_with_actual_generated_chunks(tmp_path):
    full = sample_payload()
    add_synthetic_linked_bracket(full)
    summary = acme_summary(full, tmp_path)
    tournament = next(row for row in summary["archive"]["tournaments"]
                      if row["name"] == "Кубок & ACME")
    detail = read_chunk(tmp_path, tournament)
    assert detail["brackets"][0]["mode"] == "tree"
    assert detail["brackets"][0]["links"][0]["side"] == 1
    fixture = tmp_path / "client-fixture.json"
    fixture.write_text(json.dumps({
        "bootstrap": summary, "full": full,
        "chunks": {"site-data/" + path.name: json.loads(path.read_text(encoding="utf-8"))
                   for path in tmp_path.glob("*.json")},
    }, ensure_ascii=False), encoding="utf-8")
    run = subprocess.run(["node", str(ROOT / "tests/acme_lazy.cjs"), str(fixture)],
                          check=False, cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
    (tmp_path / "client-run.log").write_text(run.stdout + run.stderr, encoding="utf-8")
    assert run.returncode == 0, run.stdout + run.stderr
    assert re.search(r"ACME malformed: [1-9]\d* проверок формы", run.stdout), run.stdout
    assert "ACME leg refs: 4 отказа до слияния с retry/исходником, 3 допустимых неполных/пустых сетки: OK" in run.stdout


def canonical_snapshot():
    """Контракт читателя с известным видом расхождения, но без чтения базы."""
    full = sample_payload()
    first = full["matches"][0]
    first.update(source="acme_basketball", source_ref="a49cd26cc30d4695ad2d:5",
                 scores_final=True, score_origin="db_sides", outcomes=["draw", "draw"],
                 note="78:78 (12:24 ОТ)")
    return {
        "matches": full["matches"], "standings": full["standings"],
        "player_aliases": {"Альфа": ["A", "a"]},
        "report": [{"source": "vk", "status": "unavailable", "ref": "невосстановленный"}],
        "review_matches": [{"ref": "спорный", "review": "source_conflict"}],
        "parity": {"matched_keys": 3, "score_discrepancies": [{
            "source": first["source"], "source_ref": first["source_ref"],
            "database_scores": [78, 78], "database_outcomes": ["draw", "draw"],
            "source_effective_scores": [90, 102], "source_note": first["note"],
        }]},
    }


def embedded_data(html):
    return json.loads(re.search(r"const ACME = (.+);", html).group(1))


def test_build_html_optional_chunks_keep_full_mode_and_authoritative_scores(tmp_path, monkeypatch):
    import build_acme_basketball_page as builder

    def no_database(*_args, **_kwargs):
        raise AssertionError("Готовому снимку не нужна БД")

    monkeypatch.setattr(builder, "load_data", no_database)
    snapshot = canonical_snapshot()
    before = copy.deepcopy(snapshot)
    full_html = builder.build_html(snapshot)
    assert not list(tmp_path.iterdir())
    full = embedded_data(full_html)
    directory = tmp_path / "site-data"
    lazy_html = builder.build_html(snapshot, chunk_dir=directory)
    summary = embedded_data(lazy_html)
    assert '<div class="score"><b>78</b><i>:</i><b>78</b></div>' in lazy_html
    assert summary["summary"] == full["summary"]
    assert summary["parity"] == full["parity"] == snapshot["parity"]
    assert summary["sources"]["report"] == snapshot["report"]
    assert summary["review"]["source_conflicts"] == 1
    game = summary["featured"]
    assert game["scores_final"] is True and game["display_scores"] == [78, 78]
    assert game["source_ref"] == "a49cd26cc30d4695ad2d:5"
    assert game["source"] == "acme_basketball"
    assert read_chunk(directory, game) == full["matches"][0] == snapshot["matches"][0]
    assert snapshot == before


def test_build_html_db_path_still_uses_reader_before_making_chunks(tmp_path, monkeypatch):
    import build_acme_basketball_page as builder

    calls = []
    snapshot = canonical_snapshot()
    metadata = {"matches": [{"scores": [999, 0]}]}

    def reader(path, carrier):
        calls.append((path, carrier))
        return snapshot

    monkeypatch.setattr(builder, "load_data", reader)
    page = builder.build_html(metadata, db_path="только-тестовый-путь", chunk_dir=tmp_path)
    assert calls == [("только-тестовый-путь", metadata)]
    assert embedded_data(page)["featured"]["scores"] == [78, 78]


def test_main_uses_sibling_site_data_and_preserves_parity_warning(tmp_path, monkeypatch, capsys):
    import build_acme_basketball_page as builder

    snapshot = canonical_snapshot()
    monkeypatch.setattr(builder, "load_data", lambda _path: snapshot)
    monkeypatch.setattr(builder, "player_alias_urls", lambda _path: {"a": "player/alpha.html"})
    monkeypatch.setattr(builder, "OUTPUT_PATH", tmp_path / "acme-basketball.html")
    builder.main("только-тестовый-путь")
    output = capsys.readouterr()
    assert "a49cd26cc30d4695ad2d:5" in output.err
    assert "Автоматически не исправлено" in output.err
    summary = embedded_data((tmp_path / "acme-basketball.html").read_text(encoding="utf-8"))
    assert (tmp_path / summary["featured"]["lazy_url"]).is_file()
    assert summary["parity"] == snapshot["parity"]
    player = next(row for row in summary["archive"]["players"] if row["player"].casefold() == "a")
    assert player["archive_profile"] == "player/alpha.html"


def test_canonical_fixture_round_trip_preserves_all_742_source_keys(tmp_path, source_db):
    import build_acme_basketball_page as builder

    before = hashlib.sha256(source_db.read_bytes()).hexdigest()
    snapshot = builder.load_data(source_db)
    directory = tmp_path / "site-data"
    summary = embedded_data(builder.build_html(snapshot, chunk_dir=directory))
    assert summary["parity"]["matched_keys"] == 742
    assert summary["parity"]["missing_keys"] == summary["parity"]["extra_keys"] == []
    index = read_chunk(directory, summary["match_index"])
    restored = [read_chunk(directory, item) for item in index["matches"]]
    assert restored == snapshot["matches"]
    assert len(restored) == len({(row["source"], row["source_ref"]) for row in restored}) == 742
    assert all(item["scores_final"] is True and item["scores"] == item["display_scores"]
               for item in index["matches"])
    assert hashlib.sha256(source_db.read_bytes()).hexdigest() == before


@pytest.mark.parametrize("source", ["source_text", "note", "links", "source_locator", "source_page"])
def test_protocol_keeps_additional_source_fields(tmp_path, source):
    payload = sample_payload()
    summary = acme_summary(payload, tmp_path)
    assert read_chunk(tmp_path, summary["featured"])[source] == payload["matches"][0][source]

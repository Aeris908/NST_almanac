import copy
import json
import re
import subprocess
from pathlib import Path

import build_all
from db import build_db, edit
from db.acme import acme_from_db
from db.import_acme_basketball import import_carrier
from portal.acme_stats import build_statistics

ROOT = Path(__file__).resolve().parent.parent


def match(ref, tournament, season, sides, scores, **extra):
    value = {
        "ref": ref, "tournament": tournament, "season": season, "kind": "league",
        "format": f"{len(sides[0])}x{len(sides[0])}", "stage": "Регулярный сезон",
        "league": "Top", "tour": None, "sides": sides, "scores": scores,
        "phase": "regular", "technical": False, "overtime_score": None,
        "series_ref": None, "game_index": None, "source_page": "topic-1",
        "source_locator": f"topic-1#{ref}", "source_text": "protocol",
        "note": "", "played_on": None, "links": [("vk_post", "https://vk.com/topic-66162180_1")],
    }
    value.update(extra)
    return value


def carrier():
    return {
        "version": 1,
        "matches": [
            match("g1", "ACME Season 2", "Season 2", [["A"], ["B"]], (100, 90),
                  phase="overtime", overtime_score=(90, 90)),
            match("g2", "ACME Season 2", "Season 2", [["A"], ["C"]], (80, 70)),
            match("g3", "ACME Team Cup", "Team Season", [["A", "B"], ["C", "D"]], (60, 50),
                  format="2x2", kind="team", source_page="p1.html",
                  links=[("wiki", "https://vk.com/page-66162180_p1")]),
            match("conflict", "ACME Season 2", "Season 2", [["X"], ["Y"]], (99, 1),
                  review="source_conflict"),
        ],
        "standings": [{
            "ref": "s1", "tournament": "ACME Season 2", "season": "Season 2",
            "kind": "league", "stage": "Регулярный сезон", "league": "Top",
            "source_page": "p1.html", "source_locator": "Top", "source_text": "table",
            "rows": [{"rank": "1", "label": "A", "games": "2", "wins": "2", "points": "4"}],
        }],
        "report": [
            {"source": "vk", "ref": "1", "tournament": "ACME Season 2", "status": "imported", "matches": 2},
            {"source": "wiki", "ref": "p1.html", "tournament": "ACME Team Cup", "status": "imported", "matches": 1},
            {"source": "vk", "ref": "2", "tournament": "ACMEMANIA", "status": "unavailable"},
        ],
    }


def test_statistics_excludes_conflicts_and_counts_real_dimensions():
    data = carrier()
    original = copy.deepcopy(data)
    stats = build_statistics(data)
    assert stats["summary"] == {
        "matches": 3, "tournaments": 2, "seasons": 2, "series": 0,
        "total_points": 450, "overtime": 1, "technical": 0,
    }
    assert stats["formats"] == [{"value": "1x1", "label": "1×1", "count": 2},
                                {"value": "2x2", "label": "2×2", "count": 1}]
    assert [row["name"] for row in stats["tournaments"]] == ["ACME Season 2", "ACME Team Cup"]
    assert data == original


def test_player_statistics_credit_every_team_member_and_rank_by_points():
    stats = build_statistics(carrier())
    leaders = stats["leaders"]
    assert leaders[0] == {"player": "A", "matches": 3, "wins": 3, "losses": 0,
                          "points_for": 240, "points_against": 210, "point_diff": 30}
    assert leaders[1]["player"] == "B"
    assert leaders[1]["matches"] == 2 and leaders[1]["points_for"] == 150
    assert all(row["player"] not in ("X", "Y") for row in leaders)


def test_statistics_keep_standings_sources_and_featured_protocol():
    stats = build_statistics(carrier())
    assert stats["standings"] == carrier()["standings"]
    assert stats["featured"]["ref"] == "g1"
    assert stats["featured"]["sides"] == [["A"], ["B"]]
    assert stats["featured"]["scores"] == (100, 90)
    assert stats["sources"]["available"] == 2
    assert stats["sources"]["unavailable"] == 1
    assert stats["sources"]["groups"] == [
        {"name": "VK-обсуждения", "kind": "vk", "matches": 2},
        {"name": "VK-вики", "kind": "wiki", "matches": 1},
    ]
    assert stats["review"]["matches"] == 1


def embedded_data(html):
    match = re.search(r"const ACME = (.+);", html)
    assert match, "const ACME не встроен"
    return json.loads(match.group(1))


def imported_carrier_db(tmp_path):
    """Небольшая независимая БД страницы, без рабочей nst.db."""
    path = tmp_path / "acme-page.db"
    con = build_db.open_db(path)
    con.execute("insert into disciplines(id,slug,name) values (2,'basketball','Баскетбол')")
    for index, name in enumerate(("A", "B", "C", "D")):
        con.execute("insert into players(slug,nick) values (?,?)", (f"test-{index}", name))
    data = carrier()
    import_carrier(con, data)
    con.commit()
    con.close()
    return path, data


def test_editor_score_is_visible_in_build_html_even_with_stale_json(tmp_path):
    from build_acme_basketball_page import build_html

    path, metadata = imported_carrier_db(tmp_path)
    first = acme_from_db(path, metadata)["matches"][0]
    con = edit.connect(path)
    edit.set_score(con, first["id"], 77, 111, "тест")
    con.close()
    metadata["matches"][0]["scores"] = [999, 0]
    metadata["matches"].append(match("ghost", "Чужой", "Season X", [["Ghost"], ["Other"]], [999, 999]))
    page = build_html(metadata, db_path=path)
    data = embedded_data(page)
    assert data["featured"]["scores"] == [77, 111]
    assert data["summary"]["matches"] == 3
    assert data["summary"]["total_points"] == 448
    assert data["matches"][0]["source"] == "acme_basketball"
    assert data["matches"][0]["source_ref"] == "g1"
    assert '<div class="score"><b>77</b><i>:</i><b>111</b></div>' in page


def test_main_reads_current_database_and_writes_edited_score(tmp_path, monkeypatch, capsys):
    import build_acme_basketball_page as builder

    path, metadata = imported_carrier_db(tmp_path)
    first = acme_from_db(path, metadata)["matches"][0]
    con = edit.connect(path)
    edit.set_score(con, first["id"], 40, 90, "тест")
    con.close()
    carrier_path = tmp_path / "carrier.json"
    carrier_path.write_text(json.dumps(metadata), encoding="utf-8")
    output = tmp_path / "acme-basketball.html"
    monkeypatch.setattr(builder, "CARRIER_PATH", carrier_path)
    monkeypatch.setattr(builder, "REPORT_PATH", tmp_path / "no-report.json")
    monkeypatch.setattr(builder, "OUTPUT_PATH", output)
    builder.main(path)
    data = embedded_data(output.read_text(encoding="utf-8"))
    assert data["featured"]["scores"] == [40, 90]
    assert data["summary"]["total_points"] == 390
    assert data["review"]["matches"] == 1
    assert data["standings"][0]["rows"] == metadata["standings"][0]["rows"]
    assert metadata["matches"][0]["scores"] == (100, 90)
    assert data["parity"]["score_discrepancies"][0]["database_scores"] == [40, 90]
    warning = capsys.readouterr().err
    assert "ACME parity acme_basketball / g1" in warning
    assert "Автоматически не исправлено" in warning


def test_build_html_without_snapshot_uses_store_path_and_does_not_require_json(tmp_path, monkeypatch):
    import build_acme_basketball_page as builder

    path, _ = imported_carrier_db(tmp_path)
    monkeypatch.setattr(builder.store, "DB_PATH", path)
    monkeypatch.setattr(builder, "CARRIER_PATH", tmp_path / "absent.json")
    monkeypatch.setattr(builder, "REPORT_PATH", tmp_path / "absent-report.json")
    data = embedded_data(builder.build_html())
    assert data["summary"]["matches"] == 3
    assert data["featured"]["scores"] == [100, 90]
    assert data["sources"]["report"] == []


def test_acme_page_renders_protocol_archive_and_filter_controls():
    from build_acme_basketball_page import build_html

    html = build_html(carrier())
    assert not re.findall(r"@@[A-Z0-9_]+@@", html)
    data = embedded_data(html)
    assert data["summary"]["matches"] == 3
    assert [game["ref"] for game in data["matches"]] == ["g1", "g2", "g3"]
    assert data["featured"]["sides"] == [["A"], ["B"]]
    for marker in (
        'href="archive-shell.css"', 'href="acme-basketball.css"', 'src="acme-basketball.js"',
        'class="skip-link" href="#mainContent"',
        'id="acmeSearch"', 'id="tournamentFilter"', 'id="seasonFilter"',
        'id="formatFilter"', 'id="matchCount"', 'id="matchFeed"',
        'id="standings"', 'id="sources"', 'id="reviewQueue"',
        'id="tournamentHub"', 'id="tournamentView"', 'id="tournamentTabs"',
        'id="tournamentMatches"', 'id="tournamentTables"', 'id="tournamentBracket"',
        'id="tournamentPlayers"', 'id="playersGrid"', 'id="playerView"',
        'id="playerModal"', 'id="protocolModal"',
    ):
        assert marker in html, f"нет элемента архива: {marker}"
    assert data["archive"]["tournaments"][0]["description"]
    assert len(data["archive"]["players"]) == 4
    assert "prefers-reduced-motion" in (ROOT / "acme-basketball.css").read_text(encoding="utf-8")
    assert "focus-visible" in (ROOT / "acme-basketball.css").read_text(encoding="utf-8")
    script = (ROOT / "acme-basketball.js").read_text(encoding="utf-8")
    assert 'typeof ACME !== "undefined"' in script
    assert "#/tournament/" in script
    assert "#/player/" in script
    assert "protocolModal" in script


def test_external_source_urls_allow_only_http_links():
    script = (ROOT / "acme-basketball.js").read_text(encoding="utf-8")
    helper = re.search(r"const safeExternalUrl = ([\s\S]*?);\s*const primaryLink", script)
    assert helper, "нет проверки схемы URL источника"
    values = [
        "https://vk.com/topic-66162180_1",
        "http://example.com/protocol",
        "javascript:alert(1)",
        "data:text/html,<script>alert(1)</script>",
        "file:///C:/protocol.html",
        "/relative",
    ]
    program = (
        f"const safeExternalUrl = {helper.group(1)};"
        f"process.stdout.write(JSON.stringify({json.dumps(values)}.map(safeExternalUrl)));"
    )
    run = subprocess.run(["node", "-e", program], capture_output=True, text=True, encoding="utf-8")
    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout) == values[:2] + [""] * 4
    assert ".href = url" not in script


def test_global_player_catalog_links_basketball_to_acme_player_route():
    script = (ROOT / "players.js").read_text(encoding="utf-8")
    assert "basketball: { page: 'acme-basketball.html', label: 'ACME Basketball' }" in script


def test_featured_score_uses_effective_overtime_result():
    from build_acme_basketball_page import build_html

    data = carrier()
    data["matches"][0].update(
        scores=(78, 78), overtime_score=None, phase="overtime", note="78:78 (12:24 ОТ)"
    )
    page = build_html(data)
    assert '<div class="score"><b>90</b><i>:</i><b>102</b></div>' in page
    assert embedded_data(page)["featured"]["scores"] == [78, 78]


def test_acme_page_escapes_source_text_inside_json():
    from build_acme_basketball_page import build_html

    data = carrier()
    hostile = "</script><img src=x onerror=alert(1)>"
    data["matches"][0]["source_text"] = hostile
    page = build_html(data)
    payload = re.search(r"const ACME = (.+);", page).group(1)
    assert "</script>" not in payload
    assert embedded_data(page)["matches"][0]["source_text"] == hostile


def test_acme_page_and_assets_are_in_build_bundle(tmp_path, monkeypatch):
    assert "build_acme_basketball_page.py" in dict(build_all.BUILDERS).values()
    assert "acme-basketball.html" in build_all.PAGES
    assert {"archive-shell.css", "acme-basketball.css", "acme-basketball.js"} <= set(build_all.ASSETS)
    source, output = tmp_path / "source", tmp_path / "output"
    source.mkdir()
    assets = ("tournament-views.js", "tournament-views.css")
    for asset in assets:
        (source / asset).write_bytes((ROOT / asset).read_bytes())
    monkeypatch.setattr(build_all, "ROOT", source)
    monkeypatch.setattr(build_all, "DEPLOY_DIR", output)
    build_all.copy_to_deploy()
    for asset in assets:
        assert (output / asset).read_bytes() == (ROOT / asset).read_bytes()


def test_landing_promotes_acme_and_removes_coming_soon_placeholder():
    from build_landing_page import build_html

    html = build_html({
        "matches": 10, "league_matches": 10, "goals": 20, "players": 8,
        "seasons": 2, "videos": 0, "quotes": 1, "quote_authors": 1,
    }, build_statistics(carrier()))
    assert not re.findall(r"@@[A-Z0-9_]+@@", html)
    assert 'href="acme-basketball.html"' in html
    assert "ACME Basketball" in html
    assert "Баскетбол 2x2" not in html
    assert "3" in html


def test_research_is_joined_by_tournament_id_and_script_escaped():
    from build_acme_basketball_page import build_html
    from portal.acme_archive import build_archive

    data = carrier()
    tid = build_archive(data)["tournaments"][0]["id"]
    text = "</script><em>plain text</em>"
    citation = {"url": "https://example.com/report", "type": "archived_wiki",
                "archive_path": "wiki/example.html", "locator": "Final"}
    note = {"summary_ru": text, "summary_sources": ["report"], "sources": {"report": citation},
            "placements": [], "coverage_note_ru": "Итоги не подтверждены"}
    html = build_html(data, research={tid: note, "orphan": note})
    assert text not in html
    annotations = embedded_data(html)["research"]
    assert set(annotations) == {tid}
    assert annotations[tid]["summary_ru"] == text
    assert annotations[tid]["sources"]["report"]["url"] == citation["url"]
    assert 'id="tournamentResearch"' in html


def test_checked_in_research_covers_every_tournament_and_resolves_citations():
    from urllib.parse import urlsplit

    data = embedded_data((ROOT / "acme-basketball.html").read_text(encoding="utf-8"))
    research = json.loads((ROOT / "data/acme_tournament_research.json").read_text(encoding="utf-8"))["tournaments"]
    assert data["research"] == research
    assert set(research) == {row["id"] for row in data["archive"]["tournaments"]}
    for note in research.values():
        groups = [note["summary_sources"], *(row["sources"] for row in note["placements"])]
        assert all(groups)
        for source_id in [*note.get("coverage_sources", []), *(item for group in groups for item in group)]:
            target = urlsplit(note["sources"][source_id]["url"])
            assert target.scheme in {"http", "https"} and target.netloc


def test_acme_editor_is_discoverable_and_bundled():
    import build_all
    from pathlib import Path
    for path in ('templates/acme_basketball_page.html', 'acme-basketball.html', 'deploy/acme-basketball.html'):
        assert 'href="acme-editor.html"' in Path(path).read_text(encoding='utf-8')
    assert 'acme-editor.html' in build_all.PAGES
    for path in ('acme-editor.js', 'acme-editor.css'):
        assert path in build_all.ASSETS
        assert Path(path).read_bytes() == Path('deploy', path).read_bytes()

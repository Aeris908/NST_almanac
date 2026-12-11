"""Главная и подробная ACME-страница не расходятся после редакторской правки."""

import json

import build_landing_page as landing
from db import edit


def test_landing_uses_database_with_optional_archive_metadata(monkeypatch, tmp_path):
    carrier = tmp_path / "carrier.json"
    carrier.write_text(json.dumps({"matches": [{"scores": [999, 999]}]}), encoding="utf-8")
    monkeypatch.setattr(landing, "ACME_PATH", carrier)
    monkeypatch.setattr(landing, "ACME_REPORT_PATH", tmp_path / "no-report.json")
    calls = []

    def read_database(db_path, metadata):
        calls.append((db_path, metadata))
        return {"matches": [], "standings": [], "report": {}}

    monkeypatch.setattr(landing, "acme_from_db", read_database)
    assert landing.load_acme_statistics("protected.db")["summary"]["matches"] == 0
    assert calls[0][0] == "protected.db"
    assert calls[0][1]["matches"][0]["scores"] == [999, 999]


def test_landing_reflects_score_edit_without_changing_carrier(db_path, con):
    row = con.execute("""
        select m.id, a.score, b.score from matches m
        join match_sides a on a.match_id=m.id and a.side_index=0
        join match_sides b on b.match_id=m.id and b.side_index=1
        where m.source='acme_basketball' and m.status='played' and m.phase='regular'
          and m.hidden_by is null and a.score is not null and b.score is not null
        order by m.id limit 1
    """).fetchone()
    assert row is not None, "Воспроизводимый срез должен содержать ACME"
    before = landing.load_acme_statistics(db_path)["summary"]
    edit.set_score(con, row[0], row[1] + 17, row[2] + 9, editor="Проверка главной")
    after = landing.load_acme_statistics(db_path)["summary"]
    assert after["matches"] == before["matches"]
    assert after["total_points"] == before["total_points"] + 26

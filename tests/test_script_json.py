"""Генераторы не позволяют данным завершить HTML-элемент script."""

import json
import re

from portal import build_soccer

HOSTILE = '</script><img src=x onerror="alert(1)">&\u2028\u2029'


def test_soccer_json_cannot_close_script(tmp_path, monkeypatch):
    output = tmp_path / "soccer.html"
    monkeypatch.setattr(build_soccer, "OUTPUT_PATH", output)
    headline = dict.fromkeys(("matches", "league_matches", "goals", "players", "seasons",
                              "videos", "quotes", "quote_authors"), 0)
    history = [{"opponent": "B", "note": "Архивная строка"}]
    monkeypatch.setattr(build_soccer, "HEADLINE_STATS_PATH", tmp_path / "data/headline_stats.json")
    monkeypatch.setattr(build_soccer, "compose_payload", lambda: {
        "headline": headline, "profiles": [{"player": "A", "match_history": history}], "quote": HOSTILE,
    })
    monkeypatch.setattr(build_soccer, "editor_api", lambda: '" onload="alert(1)')
    build_soccer.main()
    html = output.read_text(encoding="utf-8")
    encoded = re.search(r"^\s*const DATA = (.+);$", html, re.MULTILINE)[1]
    assert "<" not in encoded
    summary = json.loads(encoded)
    assert summary["quote"] == HOSTILE
    assert "Годы не указаны" in html
    profile = summary["profiles"][0]
    assert "match_history" not in profile
    assert json.loads((tmp_path / profile["lazy_url"]).read_text(encoding="utf-8")) == {"match_history": history}
    assert 'content="&quot; onload=&quot;alert(1)"' in html


def test_quotes_and_avatars_cannot_close_script(tmp_path, monkeypatch):
    import build_quotes_page as quotes

    output = tmp_path / "quotes.html"
    monkeypatch.setattr(quotes, "OUTPUT_PATH", output)
    monkeypatch.setattr(quotes, "load_json", lambda path:
                        [HOSTILE] if path == quotes.QUOTES_PATH else {"Player": HOSTILE})
    monkeypatch.setattr(quotes, "render", lambda _, values:
                        values["QUOTES_JSON"] + "\n" + values["AVATARS_JSON"])
    quotes.main()
    encoded_quotes, encoded_avatars = output.read_text(encoding="utf-8").splitlines()
    assert "<" not in encoded_quotes + encoded_avatars
    assert json.loads(encoded_quotes) == [HOSTILE]
    assert json.loads(encoded_avatars) == {"player": HOSTILE}

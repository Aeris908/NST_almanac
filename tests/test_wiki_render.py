"""Безопасный перенос VK-разметки и HTML редактора в статическую вики."""

import json
import re
from pathlib import Path

from db import wiki_render


def issue_count(result, kind):
    return sum(item["count"] for item in result.issues if item["kind"] == kind)


def test_empty_vk_article_is_valid_and_stays_empty():
    result = wiki_render.render_vk("")
    assert result.body_html == ""
    assert result.body_text == ""
    assert result.media == {"photos": {}, "videos": {}}
    assert result.issues == []


def test_nul_bytes_are_removed_from_rendered_text():
    for result in (wiki_render.render_vk("<br>\x00H0\x00"),
                   wiki_render.render_html("<p>до\x00H0\x00после</p>")):
        assert "\x00" not in result.body_html
        assert "\x00" not in result.body_text
        assert "H0" in result.body_html and "H0" in result.body_text


def test_vk_headings_lists_and_inline_formatting_render_as_safe_html():
    result = wiki_render.render_vk("""== Заголовок ==
'''жирный''' и ''курсив''
* первый
** вложенный
# номер
""")
    assert "<h2>Заголовок</h2>" in result.body_html
    assert "<strong>жирный</strong>" in result.body_html
    assert "<em>курсив</em>" in result.body_html
    assert "<ul>" in result.body_html and "<ol>" in result.body_html
    assert "вложенный" in result.body_text


def test_vk_alignment_line_breaks_strike_and_superscript_are_preserved():
    result = wiki_render.render_vk("""<center>по центру</center>
<left>слева<br>дальше</left>
<s>зачёркнуто</s> x<sup>2</sup> H<sub>2</sub>O
<gray>серый</gray>
""")
    assert 'class="wiki-align-center"' in result.body_html
    assert 'class="wiki-align-left"' in result.body_html
    assert "<br>" in result.body_html
    assert "<s>зачёркнуто</s>" in result.body_html
    assert "<sup>2</sup>" in result.body_html and "<sub>2</sub>" in result.body_html
    assert 'class="wiki-color-gray"' in result.body_html


def test_vk_external_links_and_bare_urls_are_escaped_and_safe():
    result = wiki_render.render_vk("""[https://example.org/a?x=1&y=2|Сайт]
[https://example.org/plain]
<center>https://example.org/bare</center>
[javascript:alert(1)|опасно]
""")
    assert 'href="https://example.org/a?x=1&amp;y=2"' in result.body_html
    assert 'href="https://example.org/plain"' in result.body_html
    assert 'href="https://example.org/bare"' in result.body_html
    assert "javascript:" not in result.body_html.lower()
    assert "опасно" in result.body_text


def test_vk_user_and_community_mentions_link_to_profiles_not_empty_search():
    result = wiki_render.render_vk("[[id505081745|Sokol]] [[club66162180|NST]]")
    assert '<a href="https://vk.ru/id505081745">Sokol</a>' in result.body_html
    assert '<a href="https://vk.ru/club66162180">NST</a>' in result.body_html
    assert "/wiki/index.html?q=" not in result.body_html
    assert result.issues == []


def test_vk_title_links_use_article_search_when_missing_or_ambiguous():
    articles = {"1": "p1", "2": "p2"}
    titles = {"единственная": ["p1"], "повтор": ["p1", "p2"]}
    result = wiki_render.render_vk("""[[единственная|Открыть]]
[[повтор|Несколько]]
[[нет такой|Поиск]]
""", articles=articles, titles=titles)
    assert 'href="/wiki/p1.html"' in result.body_html
    assert 'href="/wiki/index.html?q=%D0%BF%D0%BE%D0%B2%D1%82%D0%BE%D1%80"' in result.body_html
    assert 'href="/wiki/index.html?q=%D0%BD%D0%B5%D1%82+%D1%82%D0%B0%D0%BA%D0%BE%D0%B9"' in result.body_html
    assert issue_count(result, "ambiguous_article_link") == 1


def test_vk_page_links_known_and_missing_are_not_left_as_raw_tokens():
    result = wiki_render.render_vk("[[page-66162180_49265990|Статья]]", articles={"49265990": "p49265990"})
    assert 'href="/wiki/p49265990.html"' in result.body_html
    missing = wiki_render.render_vk("[[page-5961078_50283007|Старая]]", articles={"49265990": "p49265990"})
    assert 'href="https://vk.ru/page-5961078_50283007"' in missing.body_html
    assert issue_count(missing, "missing_article_link") == 1
    assert "[[" not in missing.body_html


def test_vk_photo_uses_saved_url_dimensions_and_media_map():
    result = wiki_render.render_vk(
        "[[photo-66162180_456239287|510x83px;nopadding| ]]",
        photos={"-66162180_456239287": "https://images.example/photo.jpg"},
    )
    assert 'src="https://images.example/photo.jpg"' in result.body_html
    assert 'width="510"' in result.body_html and 'height="83"' in result.body_html
    assert 'loading="lazy"' in result.body_html
    assert result.media["photos"] == {"-66162180_456239287": "https://images.example/photo.jpg"}


def test_vk_photo_without_url_falls_back_to_safe_link_and_report():
    result = wiki_render.render_vk("[[photo-66162180_456239287|200x100px| ]]")
    assert "<img" not in result.body_html
    assert 'href="https://vk.com/photo-66162180_456239287"' in result.body_html
    assert issue_count(result, "unresolved_photo") == 1


def test_vk_photo_accepts_https_caption_as_image_url():
    result = wiki_render.render_vk("[[photo1_2|100x50px|https://images.example/a.png]]")
    assert 'src="https://images.example/a.png"' in result.body_html
    assert result.media["photos"] == {"1_2": "https://images.example/a.png"}


def test_vk_video_embed_requires_player_and_allowlisted_url():
    source = "[[video-66162180_456241061|550x309px;player| ]]"
    result = wiki_render.render_vk(
        source, videos={"-66162180_456241061": "https://www.youtube.com/embed/abc?__ref=vk.api"})
    assert "<iframe" in result.body_html
    assert 'src="https://www.youtube.com/embed/abc?__ref=vk.api"' in result.body_html
    assert 'sandbox=' in result.body_html
    assert result.media["videos"] == {"-66162180_456241061": "https://www.youtube.com/embed/abc?__ref=vk.api"}
    linked = wiki_render.render_vk("[[video84022691_171276892|Видео]]")
    assert "<iframe" not in linked.body_html
    assert 'href="https://vk.com/video84022691_171276892"' in linked.body_html


def test_vk_video_rejects_untrusted_embed_host():
    result = wiki_render.render_vk(
        "[[video1_2|550x309px;player| ]]",
        videos={"1_2": "https://evil.example/embed"},
    )
    assert "<iframe" not in result.body_html
    assert 'href="https://vk.com/video1_2"' in result.body_html
    assert issue_count(result, "unsafe_video_url") == 1


def test_vk_table_caption_headers_cells_and_unclosed_recovery():
    result = wiki_render.render_vk("""{|nomargin
|+ '''1 тур'''
|-
! Имя !! Счёт
|-
| Aeros || 3:1
|}
""")
    assert "<table" in result.body_html and "<caption>" in result.body_html
    assert "<th>Имя</th>" in result.body_html and "<td>Aeros</td>" in result.body_html
    broken = wiki_render.render_vk("{|\n|-\n| один || два\n| три")
    assert "<table" in broken.body_html and "три" in broken.body_text
    assert issue_count(broken, "unclosed_table") == 1


def test_vk_hider_renders_details_and_allows_empty_body():
    result = wiki_render.render_vk("{{Hider|English description\n\n}}\n{{Hider|Пусто}}")
    assert result.body_html.count("<details") == 2
    assert "<summary>English description</summary>" in result.body_html
    assert "<summary>Пусто</summary>" in result.body_html
    assert "{{Hider" not in result.body_html


def test_html_sanitizer_removes_scripts_events_and_dangerous_urls():
    source = """<p onclick="alert(1)"><strong>safe</strong><script>alert(2)</script></p>
<a href="java&#x73;cript:alert(3)">bad</a>
<img src="data:image/svg+xml,<svg onload=alert(4)>" onerror="alert(5)">
<iframe src="https://evil.example/embed"></iframe>
<svg><script>alert(6)</script></svg>"""
    result = wiki_render.render_html(source)
    assert "<strong>safe</strong>" in result.body_html
    for forbidden in ("<script", "onclick", "onerror", "javascript:", "data:image", "<iframe", "<svg"):
        assert forbidden not in result.body_html.lower()
    assert "bad" in result.body_text


def test_html_sanitizer_keeps_text_after_dropped_void_input():
    result = wiki_render.render_html('<p>before<input type="text">after</p>')
    assert result.body_html == "<p>beforeafter</p>"
    assert result.body_text == "beforeafter"
    assert "<input" not in result.body_html.lower()


def test_html_sanitizer_keeps_text_after_dropped_void_embed():
    result = wiki_render.render_html(
        '<p>before<embed src="https://evil.example/plugin">after</p>')
    assert result.body_html == "<p>beforeafter</p>"
    assert result.body_text == "beforeafter"
    assert "<embed" not in result.body_html.lower()


def test_html_sanitizer_recovers_after_void_elements_nested_in_dropped_form():
    result = wiki_render.render_html(
        '<p>before</p><form><input><embed src="https://evil.example/plugin">'
        'hidden</form><p>after</p>')
    assert result.body_html == "<p>before</p><p>after</p>"
    assert result.body_text == "before after"
    for forbidden in ("<form", "<input", "<embed", "hidden"):
        assert forbidden not in result.body_html.lower()


def test_html_sanitizer_keeps_editor_tables_alignment_and_safe_images():
    source = """<h2>Заголовок</h2><p style="text-align: center; color: #123456">Текст</p>
<table><tbody><tr><th colspan="2">H</th></tr><tr><td rowspan="2">X</td><td>Y</td></tr></tbody></table>
<img src="https://images.example/a.png" alt="A" width="320" height="200">"""
    result = wiki_render.render_html(source)
    assert "<h2>Заголовок</h2>" in result.body_html
    assert 'style="text-align: center; color: #123456"' in result.body_html
    assert 'colspan="2"' in result.body_html and 'rowspan="2"' in result.body_html
    assert 'src="https://images.example/a.png"' in result.body_html
    assert "A" in result.body_text
    assert result.media["photos"] == {"https://images.example/a.png": ""}


def test_html_sanitizer_allows_only_known_embed_hosts_and_relative_links():
    source = """<a href="/wiki/p1.html">internal</a>
<a href="//evil.example">protocol relative</a>
<iframe src="https://player.vk.com/video_ext.php?oid=1&amp;vid=2" title="VK"></iframe>"""
    result = wiki_render.render_html(source)
    assert 'href="/wiki/p1.html"' in result.body_html
    assert 'href="//evil.example"' not in result.body_html
    assert "<iframe" in result.body_html and "player.vk.com" in result.body_html
    assert result.media["videos"] == {
        "https://player.vk.com/video_ext.php?oid=1&vid=2": ""
    }
    assert 'rel="noopener noreferrer"' not in result.body_html or "<iframe" in result.body_html


def test_plain_text_ignores_markup_and_normalizes_whitespace():
    result = wiki_render.render_html("<h2>Один</h2><p>Два<br>три</p><img alt='Четыре'>")
    assert result.body_text == "Один Два три Четыре"


def test_complete_archive_renders_without_executable_html_or_lost_empty_articles():
    path = Path("archive/wiki-pages-2026-11-28/export/articles.jsonl")
    items = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    articles = {str(item["article"]["id"]): f'p{item["article"]["id"]}' for item in items}
    titles = {}
    for item in items:
        title = " ".join((item["article"].get("title") or "").replace("_", " ").split()).casefold()
        titles.setdefault(title, []).append(f'p{item["article"]["id"]}')
    empty = 0
    unresolved_photos = 0
    unclosed_tables = 0
    for item in items:
        article = item["article"]
        source = article.get("source") or ""
        source_format = "html" if article.get("editorSystem") == 1 else "vk"
        result = (wiki_render.render_html(source) if source_format == "html" else
                  wiki_render.render_vk(source, photos=article.get("photos") or {},
                                        videos=article.get("videos") or {}, articles=articles, titles=titles))
        if not source:
            empty += 1
            assert result.body_html == ""
        lowered = result.body_html.lower()
        assert "<script" not in lowered
        assert "javascript:" not in lowered
        assert not re.search(r"\son[a-z]+\s*=", lowered)
        unresolved_photos += issue_count(result, "unresolved_photo")
        unclosed_tables += issue_count(result, "unclosed_table")
    assert len(items) == 749 and empty == 139
    assert unresolved_photos > 0
    assert unclosed_tables >= 70

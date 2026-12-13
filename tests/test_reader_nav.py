"""Публичные разделы должны работать как HTML-ссылки без клиентского роутера."""
from html.parser import HTMLParser

from portal.templates import load_template


class _Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.in_nav = False
        self.targets = []
        self.editors = []

    def handle_starttag(self, tag, attrs):
        element = dict(attrs)
        if tag == "nav":
            self.in_nav = element.get("class") == "nst-links"
        elif tag == "a":
            if self.in_nav:
                self.targets.append(element["href"])
            if element.get("class") == "nst-editor":
                self.editors.append(element["href"])

    def handle_endtag(self, tag):
        if tag == "nav":
            self.in_nav = False


def test_действующие_шаблоны_имеют_одинаковые_разделы_и_правильную_глубину():
    names = ("soccer_page", "players_page", "quotes_page", "landing_page", "acme_compact",
             "search_page", "timeline_page", "wiki_index", "wiki_article", "player_page")
    for name in names:
        prefix = "../" if name in ("wiki_article", "wiki_index", "player_page") else ""
        links = _Links()
        links.feed(load_template(name+".html"))
        assert links.targets == [prefix + path for path in
                                 ("index.html#tournaments", "players.html", "timeline.html", "search.html")]
        editor = {"soccer_page": "soccer.html?edit=1", "acme_compact": "acme-editor.html"}.get(
            name, prefix + "wiki/admin/index.html")
        assert links.editors == [editor]
    assert 'id="tournaments"' in load_template("landing_page.html")

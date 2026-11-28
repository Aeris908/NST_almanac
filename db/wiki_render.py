"""Безопасный рендер архива VK и HTML редактора для статической вики."""

import html
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from urllib.parse import quote_plus, urlsplit


@dataclass
class Rendered:
    body_html: str = ""
    body_text: str = ""
    media: dict = field(default_factory=lambda: {"photos": {}, "videos": {}})
    issues: list = field(default_factory=list)


_ALLOWED_TAGS = {
    "a", "img", "p", "br", "strong", "b", "em", "i", "u", "s", "sub", "sup",
    "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li", "table", "thead", "tbody",
    "tfoot", "tr", "th", "td", "caption", "colgroup", "col", "blockquote", "pre",
    "code", "details", "summary", "div", "span", "hr", "iframe",
}
_VOID_TAGS = {
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta",
    "param", "source", "track", "wbr",
}
_BLOCK_TAGS = {
    "p", "div", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li", "table",
    "thead", "tbody", "tfoot", "tr", "th", "td", "caption", "blockquote", "pre",
    "details", "summary", "hr",
}
_DROP_CONTENT = {
    "script", "style", "svg", "math", "form", "object", "embed", "textarea",
    "select", "button", "input", "template", "noscript",
}
_ALLOWED_CLASSES = {
    "wiki-align-center", "wiki-align-left", "wiki-align-right", "wiki-color-gray",
    "wiki-video", "wiki-photo", "wiki-caption", "hider", "hider-body",
    "wiki-table-compact", "wiki-table-fixed",
}
_COLOR_NAMES = {
    "aliceblue", "antiquewhite", "aqua", "aquamarine", "azure", "beige", "bisque",
    "black", "blanchedalmond", "blue", "blueviolet", "brown", "burlywood",
    "cadetblue", "chartreuse", "chocolate", "coral", "cornflowerblue", "cornsilk",
    "crimson", "cyan", "darkblue", "darkcyan", "darkgoldenrod", "darkgray",
    "darkgreen", "darkgrey", "darkkhaki", "darkmagenta", "darkolivegreen",
    "darkorange", "darkorchid", "darkred", "darksalmon", "darkseagreen",
    "darkslateblue", "darkslategray", "darkslategrey", "darkturquoise", "darkviolet",
    "deeppink", "deepskyblue", "dimgray", "dimgrey", "dodgerblue", "firebrick",
    "floralwhite", "forestgreen", "fuchsia", "gainsboro", "ghostwhite", "gold",
    "goldenrod", "gray", "green", "greenyellow", "grey", "honeydew", "hotpink",
    "indianred", "indigo", "ivory", "khaki", "lavender", "lavenderblush",
    "lawngreen", "lemonchiffon", "lightblue", "lightcoral", "lightcyan",
    "lightgoldenrodyellow", "lightgray", "lightgreen", "lightgrey", "lightpink",
    "lightsalmon", "lightseagreen", "lightskyblue", "lightslategray",
    "lightslategrey", "lightsteelblue", "lightyellow", "lime", "limegreen", "linen",
    "magenta", "maroon", "mediumaquamarine", "mediumblue", "mediumorchid",
    "mediumpurple", "mediumseagreen", "mediumslateblue", "mediumspringgreen",
    "mediumturquoise", "mediumvioletred", "midnightblue", "mintcream", "mistyrose",
    "moccasin", "navajowhite", "navy", "oldlace", "olive", "olivedrab", "orange",
    "orangered", "orchid", "palegoldenrod", "palegreen", "paleturquoise",
    "palevioletred", "papayawhip", "peachpuff", "peru", "pink", "plum", "powderblue",
    "purple", "rebeccapurple", "red", "rosybrown", "royalblue", "saddlebrown",
    "salmon", "sandybrown", "seagreen", "seashell", "sienna", "silver", "skyblue",
    "slateblue", "slategray", "slategrey", "snow", "springgreen", "steelblue",
    "tan", "teal", "thistle", "tomato", "turquoise", "violet", "wheat", "white",
    "whitesmoke", "yellow", "yellowgreen",
}
_EMBED_HOSTS = {
    "youtube.com", "www.youtube.com", "youtube-nocookie.com",
    "www.youtube-nocookie.com", "player.vk.com", "vk.com", "vk.ru",
    "player.vimeo.com", "rutube.ru",
}
_OBJECT_LINK = re.compile(
    r"^(?:id|topic|doc|club|event|wall|album|note|audio)-?\d+(?:_\d+)?", re.I)
_PHOTO = re.compile(r"photo(-?\d+_\d+)$", re.I)
_VIDEO = re.compile(r"video(-?\d+_\d+)$", re.I)
_PAGE = re.compile(r"page-?\d+_(\d+)$", re.I)
_HIDER = re.compile(r"\{\{Hider\|", re.I)
_TAG = re.compile(r"<\s*(/?)\s*([A-Za-z][A-Za-z0-9-]*)\b[^>]*>")
_SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


class _Context:
    def __init__(self, photos=None, videos=None, articles=None, titles=None):
        self.photos = photos or {}
        self.videos = videos or {}
        self.articles = articles or {}
        self.titles = titles or {}
        self.media = {"photos": {}, "videos": {}}
        self.issues = {}
        self.hiders = {}

    def issue(self, kind, token=""):
        key = (kind, token[:240])
        self.issues[key] = self.issues.get(key, 0) + 1

    def result(self, body_html):
        clean = sanitize_html(body_html)
        return Rendered(
            body_html=clean,
            body_text=html_to_text(clean),
            media=self.media,
            issues=[{"kind": kind, "token": token, "count": count}
                    for (kind, token), count in sorted(self.issues.items())],
        )


def _safe_url(value, internal=False, embed=False):
    if not isinstance(value, str):
        return None
    value = html.unescape(value).strip()
    if not value or any(ord(char) < 32 or char.isspace() for char in value):
        return None
    if internal and value.startswith("/wiki/") and "\\" not in value:
        return value
    try:
        parsed = urlsplit(value)
    except ValueError:
        return None
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        return None
    if parsed.username or parsed.password:
        return None
    if not embed:
        return value
    host = parsed.hostname.lower().rstrip(".")
    path = parsed.path.lower()
    allowed = host in _EMBED_HOSTS
    if host in {"youtube.com", "www.youtube.com", "youtube-nocookie.com",
                "www.youtube-nocookie.com"}:
        allowed = path.startswith("/embed/")
    elif host in {"player.vk.com", "vk.com", "vk.ru"}:
        allowed = path == "/video_ext.php"
    elif host == "player.vimeo.com":
        allowed = path.startswith("/video/")
    elif host == "rutube.ru":
        allowed = path.startswith("/play/embed/")
    return value if allowed else None


def _safe_color(value):
    value = (value or "").strip().lower()
    if value in _COLOR_NAMES:
        return value
    if re.fullmatch(r"#[0-9a-f]{3,4}|#[0-9a-f]{6}|#[0-9a-f]{8}", value):
        return value
    return ""


def _safe_style(value):
    styles = []
    for declaration in (value or "").split(";"):
        if ":" not in declaration:
            continue
        name, raw = declaration.split(":", 1)
        name = name.strip().lower()
        raw = raw.strip()
        if name == "text-align" and raw.lower() in {"left", "right", "center", "justify"}:
            styles.append(f"text-align: {raw.lower()}")
        elif name == "color":
            color = _safe_color(raw)
            if color:
                styles.append(f"color: {color}")
    return "; ".join(styles)


def _positive_int(value, default=None, maximum=10000):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return number if 0 < number <= maximum else default


class _Sanitizer(HTMLParser):
    def __init__(self, media=None):
        super().__init__(convert_charrefs=True)
        self.output = []
        self.stack = []
        self.skip = []
        self.media = media if media is not None else {"photos": {}, "videos": {}}

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if self.skip:
            if tag in _DROP_CONTENT and tag not in _VOID_TAGS:
                self.skip.append(tag)
            return
        if tag in _DROP_CONTENT:
            if tag not in _VOID_TAGS:
                self.skip.append(tag)
            return
        if tag not in _ALLOWED_TAGS:
            return
        values = {key.lower(): value or "" for key, value in attrs}
        rendered = self._attributes(tag, values)
        if rendered is None:
            return
        self.output.append(f"<{tag}{rendered}>")
        if tag not in _VOID_TAGS:
            self.stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag.lower() not in _VOID_TAGS:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        tag = tag.lower()
        if self.skip:
            if tag == self.skip[-1]:
                self.skip.pop()
            return
        if tag in _VOID_TAGS or tag not in self.stack:
            return
        while self.stack:
            opened = self.stack.pop()
            self.output.append(f"</{opened}>")
            if opened == tag:
                break

    def handle_data(self, data):
        if not self.skip:
            self.output.append(html.escape(data, quote=False))

    def handle_comment(self, data):
        pass

    def handle_decl(self, decl):
        pass

    def unknown_decl(self, data):
        pass

    def _attributes(self, tag, values):
        attrs = []
        classes = [name for name in values.get("class", "").split()
                   if name in _ALLOWED_CLASSES]
        if classes:
            attrs.append(('class', ' '.join(classes)))
        if tag == "a":
            href = _safe_url(values.get("href"), internal=True)
            if not href:
                return None
            attrs.append(("href", href))
        elif tag == "img":
            src = _safe_url(values.get("src"))
            if not src:
                alt = values.get("alt", "")
                if alt:
                    self.output.append(html.escape(alt, quote=False))
                return None
            self.media["photos"][src] = ""
            attrs.append(("src", src))
            attrs.append(("alt", values.get("alt", "")))
            attrs.append(("loading", "lazy"))
            for name in ("width", "height"):
                size = _positive_int(values.get(name))
                if size:
                    attrs.append((name, str(size)))
        elif tag == "iframe":
            src = _safe_url(values.get("src"), embed=True)
            if not src:
                return None
            self.media["videos"][src] = ""
            attrs.extend([
                ("src", src), ("title", values.get("title") or "Видео"),
                ("width", str(_positive_int(values.get("width"), 550))),
                ("height", str(_positive_int(values.get("height"), 309))),
                ("sandbox", "allow-scripts allow-same-origin allow-presentation"),
                ("allow", "autoplay; encrypted-media; fullscreen; picture-in-picture"),
                ("allowfullscreen", None),
                ("referrerpolicy", "strict-origin-when-cross-origin"),
            ])
        else:
            style = _safe_style(values.get("style"))
            if style:
                attrs.append(("style", style))
            for name in ("colspan", "rowspan"):
                if tag in {"td", "th"}:
                    number = _positive_int(values.get(name), maximum=1000)
                    if number:
                        attrs.append((name, str(number)))
            if tag == "ol":
                start = _positive_int(values.get("start"))
                if start:
                    attrs.append(("start", str(start)))
            if tag == "details" and "open" in values:
                attrs.append(("open", None))
        return "".join(f' {name}="{html.escape(value, quote=True)}"'
                       if value is not None else f" {name}" for name, value in attrs)


def _sanitize(source, media):
    if not source:
        return ""
    parser = _Sanitizer(media)
    parser.feed(source)
    parser.close()
    return "".join(parser.output).replace("\x00", "")


def sanitize_html(source):
    return _sanitize(source, {"photos": {}, "videos": {}})


class _TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in _BLOCK_TAGS or tag == "br":
            self.parts.append(" ")
        if tag == "img":
            alt = dict(attrs).get("alt", "")
            if alt:
                self.parts.extend([" ", alt, " "])

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if tag in _BLOCK_TAGS:
            self.parts.append(" ")

    def handle_data(self, data):
        self.parts.append(data)


def html_to_text(source):
    parser = _TextExtractor()
    parser.feed(source)
    parser.close()
    return " ".join("".join(parser.parts).split())


def render_html(source):
    context = _Context()
    clean = _sanitize(source or "", context.media)
    return Rendered(body_html=clean, body_text=html_to_text(clean), media=context.media)


def _media_url(mapping, raw):
    for key in (raw, f"photo{raw}", raw.lstrip("-")):
        value = mapping.get(key)
        safe = _safe_url(value)
        if safe:
            return safe
    return ""


def _video_url(mapping, raw):
    for key in (raw, f"video{raw}", raw.lstrip("-")):
        value = mapping.get(key)
        safe = _safe_url(value)
        if safe:
            return safe
    return ""


def _inline_text(value):
    return " ".join(html.unescape(value or "").replace("_", " ").split())


def _title_key(value):
    return _inline_text(value).casefold()


def _wiki_href(slug):
    return f"/wiki/{slug}.html" if isinstance(slug, str) and _SLUG.fullmatch(slug) else ""


def _search_href(title):
    return f"/wiki/index.html?q={quote_plus(_inline_text(title))}"


def _external_link(target, label, context):
    href = _safe_url(target)
    if not href:
        context.issue("unsafe_url", target)
        return _render_inline(label or target, context)
    text = _render_inline(label, context) if label else html.escape(href, quote=False)
    return f'<a href="{html.escape(href, quote=True)}">{text}</a>'


def _render_photo(target, options, caption, context):
    raw = target[5:]
    image_url = _media_url(context.photos, raw)
    caption_url = _safe_url(caption)
    if not image_url and caption_url:
        image_url = caption_url
    if not image_url:
        context.issue("unresolved_photo", raw)
        label = _inline_text(caption) or f"photo{raw}"
        return f'<a href="https://vk.com/photo{raw}">{html.escape(label)}</a>'
    context.media["photos"][raw] = image_url
    size = re.search(r"(\d+)x(\d+)px", options, re.I)
    attrs = [('src', image_url), ('alt', _inline_text(caption)), ('loading', 'lazy')]
    if size:
        attrs.extend([('width', str(_positive_int(size[1], maximum=4096) or size[1])),
                      ('height', str(_positive_int(size[2], maximum=4096) or size[2]))])
    image = "<img" + "".join(f' {name}="{html.escape(value, quote=True)}"'
                              for name, value in attrs) + ">"
    if re.search(r"(?:^|;)nolink(?:;|$)", options, re.I):
        return f'<span class="wiki-photo">{image}</span>'
    href = caption_url or f"https://vk.com/photo{raw}"
    linked = f'<a href="{html.escape(href, quote=True)}">{image}</a>'
    if caption and not caption_url and not re.match(r"^(?:page|topic|doc|club|event|wall|album|note|audio)-", caption, re.I):
        linked += f'<span class="wiki-caption">{_render_inline(caption, context)}</span>'
    return f'<span class="wiki-photo">{linked}</span>'


def _render_video(target, options, caption, context):
    raw = target[5:]
    fallback = f'<a href="https://vk.com/video{raw}">{_render_inline(caption or target, context)}</a>'
    if not re.search(r"(?:^|;)player(?:;|$)", options, re.I):
        return fallback
    src = _video_url(context.videos, raw)
    if not src:
        context.issue("unresolved_video", raw)
        return fallback
    if not _safe_url(src, embed=True):
        context.issue("unsafe_video_url", raw)
        return fallback
    context.media["videos"][raw] = src
    size = re.search(r"(\d+)x(\d+)px", options, re.I)
    width = str(_positive_int(size[1], 550) if size else 550)
    height = str(_positive_int(size[2], 309) if size else 309)
    return (f'<iframe class="wiki-video" src="{html.escape(src, quote=True)}" title="Видео" '
            f'width="{width}" height="{height}" sandbox="allow-scripts allow-same-origin allow-presentation" '
            'allow="autoplay; encrypted-media; fullscreen; picture-in-picture" allowfullscreen '
            'referrerpolicy="strict-origin-when-cross-origin"></iframe>')


def _render_wiki_link(inner, context):
    parts = inner.split("|")
    target = parts[0].strip()
    label = "|".join(parts[1:]).strip()
    photo = _PHOTO.fullmatch(target)
    if photo:
        options = parts[1].strip() if len(parts) > 1 else ""
        caption = "|".join(parts[2:]).strip() if len(parts) > 2 else ""
        return _render_photo(target, options, caption, context)
    video = _VIDEO.fullmatch(target)
    if video:
        options = parts[1].strip() if len(parts) > 1 else ""
        caption = "|".join(parts[2:]).strip() if len(parts) > 2 else ""
        return _render_video(target, options, caption, context)
    page = _PAGE.fullmatch(target)
    if page:
        article_id = page[1]
        slug = context.articles.get(str(article_id))
        href = _wiki_href(slug)
        if not href:
            context.issue("missing_article_link", target)
            href = f"https://vk.ru/{target}"
        return f'<a href="{html.escape(href, quote=True)}">{_render_inline(label or target, context)}</a>'
    if _OBJECT_LINK.match(target):
        href = f"https://vk.ru/{target}"
        return f'<a href="{html.escape(href, quote=True)}">{_render_inline(label or target, context)}</a>'
    title = _inline_text(target)
    if not title:
        context.issue("unresolved_link", inner)
        return _render_inline(label, context)
    slugs = context.titles.get(_title_key(title), [])
    href = _wiki_href(slugs[0]) if len(slugs) == 1 else ""
    if not href:
        if len(slugs) > 1:
            context.issue("ambiguous_article_link", title)
        else:
            context.issue("missing_title_link", title)
        href = _search_href(title)
    return f'<a href="{html.escape(href, quote=True)}">{_render_inline(label or title, context)}</a>'


def _render_inline(source, context):
    output = []
    plain = []
    index = 0

    def flush():
        if plain:
            output.append(html.escape(html.unescape("".join(plain)), quote=False))
            plain.clear()

    while index < len(source):
        if source.startswith("[[", index):
            flush()
            end = source.find("]]", index + 2)
            if end < 0:
                context.issue("unclosed_link", source[index:])
                output.append(html.escape(source[index:], quote=False))
                break
            output.append(_render_wiki_link(source[index + 2:end], context))
            index = end + 2
            continue
        if source[index] == "[":
            end = source.find("]", index + 1)
            if end >= 0:
                inner = source[index + 1:end]
                if "|" in inner or re.match(r"https?://", inner, re.I):
                    flush()
                    target, _, label = inner.partition("|")
                    output.append(_external_link(target.strip(), label.strip(), context))
                    index = end + 1
                    continue
        if source.startswith("'''", index):
            end = source.find("'''", index + 3)
            if end >= 0:
                flush()
                output.append("<strong>" + _render_inline(source[index + 3:end], context) + "</strong>")
                index = end + 3
                continue
        if source.startswith("''", index):
            end = source.find("''", index + 2)
            if end >= 0:
                flush()
                output.append("<em>" + _render_inline(source[index + 2:end], context) + "</em>")
                index = end + 2
                continue
        if source[index] == "<":
            match = _TAG.match(source, index)
            if match:
                closing, name = match.groups()
                name = name.lower()
                if name in {"br", "s", "sup", "sub", "u", "blockquote", "pre", "code"}:
                    flush()
                    if name == "br":
                        output.append("<br>")
                    elif closing:
                        output.append(f"</{name}>")
                    else:
                        output.append(f"<{name}>")
                    index = match.end()
                    continue
                if name in {"center", "left", "right"}:
                    flush()
                    output.append("</span>" if closing else
                                  f'<span class="wiki-align-{name}">')
                    index = match.end()
                    continue
                if name in _COLOR_NAMES:
                    flush()
                    output.append("</span>" if closing else
                                  f'<span class="wiki-color-{name}">')
                    index = match.end()
                    continue
        if source[index:index + 7].lower() == "http://" or source[index:index + 8].lower() == "https://":
            match = re.match(r"https?://[^\s<>\[\]|\"]+", source[index:], re.I)
            if match:
                raw = match.group(0)
                url = raw.rstrip(".,;:!?)")
                flush()
                output.append(_external_link(url, "", context))
                index += len(url)
                continue
        plain.append(source[index])
        index += 1
    flush()
    return "".join(output)


def _render_list(items, context):
    def level(position, depth):
        kind = "ol" if items[position][0][depth - 1] == "#" else "ul"
        output = [f"<{kind}>"]
        while position < len(items):
            marks, text = items[position]
            if len(marks) < depth or (marks[depth - 1] == "#") != (kind == "ol"):
                break
            if len(marks) == depth:
                position += 1
                inner = _render_inline(text, context)
                if position < len(items) and len(items[position][0]) > depth:
                    nested, position = level(position, depth + 1)
                    inner += nested
                output.append(f"<li>{inner}</li>")
            else:
                nested, position = level(position, depth + 1)
                output.append(f"<li>{nested}</li>")
        output.append(f"</{kind}>")
        return "".join(output), position

    output = []
    position = 0
    while position < len(items):
        rendered, position = level(position, 1)
        output.append(rendered)
    return "".join(output)


def _split_cells(line):
    cells = []
    start = 0
    index = 0
    linked = False
    while index < len(line):
        if line.startswith("[[", index):
            linked = True
            index += 2
            continue
        if linked and line.startswith("]]", index):
            linked = False
            index += 2
            continue
        if not linked and (line.startswith("||", index) or line.startswith("!!", index)):
            cells.append(line[start:index].strip())
            index += 2
            start = index
            continue
        index += 1
    cells.append(line[start:].strip())
    return cells


def _render_table(lines, options, context):
    caption = ""
    rows = []
    cells = []
    cell_headers = []

    def flush():
        nonlocal cells, cell_headers
        if cells:
            rendered = "".join(
                f'<{"th" if header else "td"}>{_render_inline(value, context)}'
                f'</{"th" if header else "td"}>'
                for value, header in zip(cells, cell_headers))
            rows.append(f"<tr>{rendered}</tr>")
            cells = []
            cell_headers = []

    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("|~"):
            continue
        if stripped.startswith("|-"):
            flush()
            continue
        if stripped.startswith("|+"):
            flush()
            caption = stripped[2:].strip()
            continue
        if stripped.startswith("|") or stripped.startswith("!"):
            header = stripped.startswith("!")
            body = re.sub(r"^[!|]+", "", stripped)
            for value in _split_cells(body):
                cells.append(value)
                cell_headers.append(header)
            continue
        if cells:
            cells[-1] += "<br>" + stripped
    flush()
    classes = []
    if re.search(r"(?:^|\s|\|)nomargin(?:\s|\||$)", options, re.I):
        classes.append("wiki-table-compact")
    if re.search(r"(?:^|\s|\|)fixed(?:\s|\||$)", options, re.I):
        classes.append("wiki-table-fixed")
    attr = f' class="{" ".join(classes)}"' if classes else ""
    caption_html = f"<caption>{_render_inline(caption, context)}</caption>" if caption else ""
    return f"<table{attr}>{caption_html}{''.join(rows)}</table>"


def _extract_hiders(source, context):
    output = []
    cursor = 0
    while cursor < len(source):
        match = _HIDER.search(source, cursor)
        if not match:
            output.append(source[cursor:])
            break
        output.append(source[cursor:match.start()])
        depth = 1
        index = match.end()
        while index < len(source) and depth:
            if source.startswith("{{", index):
                depth += 1
                index += 2
            elif source.startswith("}}", index):
                depth -= 1
                index += 2
            else:
                index += 1
        if depth:
            context.issue("unclosed_hider", source[match.start():match.start() + 80])
        inner = source[match.end():index - 2 if depth == 0 else index]
        title, separator, body = inner.partition("\n")
        title = title.strip() or "Спойлер"
        content = _render_blocks(body, context) if separator and body.strip() else ""
        marker = f"\x00H{len(context.hiders)}\x00"
        context.hiders[marker] = (f'<details class="hider"><summary>{_render_inline(title, context)}</summary>'
                                  f'<div class="hider-body">{content}</div></details>')
        output.append("\n" + marker + "\n")
        cursor = index
    return "".join(output)


def _render_blocks(source, context):
    lines = source.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    output = []
    prose = []
    lists = []

    def flush_prose():
        if prose:
            output.extend(f"<p>{_render_inline(line, context)}</p>" for line in prose if line.strip())
            prose.clear()

    def flush_lists():
        if lists:
            output.append(_render_list(lists, context))
            lists.clear()

    index = 0
    while index < len(lines):
        stripped = lines[index].strip()
        if stripped in context.hiders:
            flush_prose()
            flush_lists()
            output.append(context.hiders[stripped])
            index += 1
            continue
        if stripped.startswith("{|"):
            flush_prose()
            flush_lists()
            options = stripped[2:].strip()
            table = []
            index += 1
            closed = False
            while index < len(lines):
                current = lines[index].strip()
                if current.startswith("|}"):
                    closed = True
                    index += 1
                    break
                if current.startswith("{|"):
                    break
                table.append(lines[index])
                index += 1
            if not closed:
                context.issue("unclosed_table", options or "{|")
            output.append(_render_table(table, options, context))
            continue
        item = re.match(r"^([*#]+)(.*)$", stripped)
        if item:
            flush_prose()
            lists.append((item[1], item[2].strip()))
            index += 1
            continue
        flush_lists()
        heading = re.match(r"^(={1,6})\s*(.*?)\s*\1$", stripped)
        if heading:
            flush_prose()
            level = min(6, max(2, len(heading[1])))
            output.append(f"<h{level}>{_render_inline(heading[2].strip(), context)}</h{level}>")
        elif stripped:
            prose.append(lines[index])
        else:
            flush_prose()
        index += 1
    flush_prose()
    flush_lists()
    return "\n".join(output)


def render_vk(source, photos=None, videos=None, articles=None, titles=None):
    context = _Context(photos, videos, articles, titles)
    if not source:
        return context.result("")
    extracted = _extract_hiders(source, context)
    return context.result(_render_blocks(extracted, context))

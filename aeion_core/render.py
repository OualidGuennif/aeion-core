"""Markdown to the HTML BookStack keeps. A page can be hostile, so nothing of its own HTML survives but a few bare tags, and every
address passes through the caller, who says where it leads or refuses it. BookStack filters the result once more."""
from html import escape
import re

from markdown_it import MarkdownIt
from markdown_it.rules_core import StateCore
from markdown_it.token import Token

ID = re.compile(r"\b[A-Z][A-Z0-9_]*-[0-9]{3,6}\b")
LONG = 200_000  # Characters. A longer page is shown as plain text: reading the costliest Markdown takes 4 seconds for so many.
MOST = 20_000  # Parts: the tags of a page, and the texts of its blocks. BookStack takes a few seconds to write so many, and fails at about three times as many.
LINE = 500  # A title longer than this is cut: no expression here reads a line of a megabyte again and again.
TAG = re.compile(r"<!--.*?(?:-->|$)|</?([a-zA-Z][\w-]*+)[^<>]*+>", re.S)
KEPT = {"br", "kbd", "sub", "sup", "details", "summary"}
DROPPED = {"a", "img", "p", "div", "span", "picture", "source", "center", "script", "style", "iframe"}
FOUND = re.compile(rf"({ID.pattern})|(https?://[^\s<>\"'`|\\]*[^\s<>\"'`|\\.,;:!?)\]*_])")
CALLOUTS = {"NOTE": "info", "TIP": "success", "IMPORTANT": "info", "WARNING": "warning", "CAUTION": "danger"}
CALLOUT = re.compile(rf"\[!({'|'.join(CALLOUTS)})\]\s*")
MARKS = re.compile(r"!?\[([^\[\]]*)\]\([^()]*\)|[`*]+|(?<!\w)_|_(?!\w)")


def plain(text):
    """One line of Markdown without its marks."""
    return " ".join(MARKS.sub(r"\1", text[:LINE]).split())


def slug(title, used):
    """The anchor GitHub gives a heading. `used` counts the ones of this page."""
    name = re.sub(r"[^\w\- ]", "", title.strip().lower()).replace(" ", "-")
    used[name] = used.get(name, -1) + 1
    return f"{name}-{used[name]}" if used[name] else name


def still(html):
    """This HTML, of a whole page. BookStack reads {{@12}} in its text as `put page 12 here`: in a page of Git these are words."""
    return re.sub(r"<[^>]*>|\{\{@", lambda found: "{{<span>@</span>" if found[0] == "{{@" else found[0], html)


def raw(content):
    return Token("raw", "", 0, content=content)


def anchor(href, inside):
    return f'<a href="{escape(href)}">{inside}</a>'


def bare(html):
    """The HTML of a page: a few tags without their attributes, the usual ones of layout dropped, and any other shown as text."""
    out, last = [], 0
    for tag in TAG.finditer(html):
        out.append(escape(html[last:tag.start()]))
        last, name = tag.end(), (tag[1] or "").lower()
        if name in KEPT:
            out.append(f"<{'/' if tag[0][1] == '/' else ''}{name}>")
        elif name and name not in DROPPED:
            out.append(escape(tag[0]))
    return "".join([*out, escape(html[last:])])


def code(text, language=""):
    language = re.sub(r"[^\w+#-]", "", language.lower())[:30]
    return f"<pre><code{f' class="language-{language}"' if language else ''}>{escape(text)}</code></pre>\n"


def rule(action):
    return lambda self, tokens, at, options, env: action(tokens[at])


MARKDOWN = MarkdownIt("commonmark").enable(["table", "strikethrough"])
MARKDOWN.add_render_rule("raw", rule(lambda token: token.content))
MARKDOWN.add_render_rule("text", rule(lambda token: escape(token.content)))
MARKDOWN.add_render_rule("code_inline", rule(lambda token: f"<code>{escape(token.content)}</code>"))
MARKDOWN.add_render_rule("fence", rule(lambda token: code(token.content, (token.info.split() or [""])[0])))
MARKDOWN.add_render_rule("code_block", rule(lambda token: code(token.content)))
MARKDOWN.add_render_rule("html_inline", rule(lambda token: bare(token.content)))
MARKDOWN.add_render_rule("html_block", rule(lambda token: bare(token.content)))


def words(text, number, link):
    """Plain text with its requirement IDs and its addresses made links. `PROJECT-001 REQ-004` names the program of the ID."""
    out, last, named = [], 0, None
    for found in FOUND.finditer(text):
        between = text[last:found.start()]
        named = named if not between.strip(" /:") else None
        href = number(found[1], named) if found[1] else link(found[2])
        out += [escape(between), anchor(href, escape(found[0])) if href else escape(found[0])]
        last, named = found.end(), found[1]
    return "".join([*out, escape(text[last:])])


def inline(children, link, number):
    out, closing = [], []
    for child in children:
        if child.type == "link_open":
            href = link(child.attrs["href"])
            out.append(raw(anchor(href, "").removesuffix("</a>") if href else f'<span title="{escape(child.attrs["href"])}">'))
            closing.append("</a>" if href else "</span>")
        elif child.type == "link_close":
            out.append(raw(closing.pop()))
        elif child.type == "image":
            href, alt = link(child.attrs["src"], True), escape(child.content)
            # A picture of another site would tell that site who reads this page: it is a link.
            here = href and (href.startswith("/") or not child.attrs["src"].lower().startswith(("http:", "https:", "//")))
            out.append(raw(f'<img src="{escape(href)}" alt="{escape(child.content)}">' if here else anchor(href, alt or "image") if href and not closing else alt))
        elif child.type == "text" and not closing:
            out.append(raw(words(child.content, number, link)))
        elif child.type == "code_inline" and not closing and ID.fullmatch(child.content) and (href := number(child.content, None)):
            out.append(raw(anchor(href, f"<code>{escape(child.content)}</code>")))
        else:
            out.append(child)
    return out


class Full(Exception):
    """More than MOST parts."""


class Parts(list):
    def append(self, token):
        if len(self) >= MOST:
            raise Full
        super().append(token)


def parsed(text):
    """The parts of a page, or None when they are more than MOST. Markdown fills a short row up to the width of its header, and writes an
    address again at each use, so a few letters can make many: the first are counted while they are made, a long address as several."""
    state = StateCore(text, MARKDOWN, {})
    state.tokens = Parts()
    try:
        MARKDOWN.core.process(state)
    except Full:
        return None
    addresses = sum(len(child.attrs.get("href") or child.attrs.get("src") or "") // 100 for token in state.tokens for child in token.children or ())
    return state.tokens if len(state.tokens) + addresses <= MOST else None


# @req REQ-006
def render(text, link, number=lambda *_: None, ids=False):
    """The HTML of a page. `link(address, image)` turns an address into the one to use, or None; `number` does it for an ID of a
    specification, given the program named just before it. A heading has the anchor of GitHub, after BookStack's own prefix, or
    with `ids` the ID it begins with. A page of more than LONG characters or MOST parts is shown whole, as plain text."""
    tokens, used, inside = parsed(text) if len(text) <= LONG else None, {}, []
    if tokens is None:
        return still(code(text))
    for at, token in enumerate(tokens):
        if token.type == "heading_open":
            title = plain(tokens[at + 1].content)
            token.attrs["id"] = f"bkmrk-{slug(title.split(' ')[0] if ids else title, used)}"
        elif token.type == "blockquote_open":
            callout = tokens[at + 1].type == "paragraph_open" and CALLOUT.match(tokens[at + 2].content)
            inside.append(bool(callout))
            if callout:
                token.tag, token.attrs["class"] = "div", f"callout {CALLOUTS[callout[1]]}"
        elif token.type == "blockquote_close" and inside.pop():
            token.tag = "div"
        elif token.type == "inline":
            before = tokens[at - 2] if at > 1 else token
            mark = before.type == "blockquote_open" and before.tag == "div" and CALLOUT.match(token.content)
            box = before.type == "list_item_open" and re.match(r"\[([ xX])\]\s", token.content)
            if mark or box:
                token.children = MARKDOWN.parseInline(token.content[(mark or box).end():])[0].children
            token.children = inline(token.children, link, (lambda *_: None) if tokens[at - 1].type == "heading_open" else number)
            if box:
                before.attrs["class"] = "task-list-item"
                token.children.insert(0, raw(f'<input type="checkbox" disabled="disabled"{"" if box[1] == " " else ' checked="checked"'}> '))
    html = still(MARKDOWN.renderer.render(tokens, MARKDOWN.options, {}))
    return html if html.count("<") <= MOST else still(code(text))

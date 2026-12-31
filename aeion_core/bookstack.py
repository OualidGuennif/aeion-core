"""Keeps BookStack equal to the folders: a shelf per project, a book per folder, a chapter per folder below, a page per file.

The folders are the only source and BookStack is the only memory: each thing written here carries a tag `Source` with its path, and each
page ends with a line that holds its version. So a restart in the middle, a rename or a page changed by hand ends in the same
state, without duplicates. What left the folders is removed once it has been away for a few looks, and never while it cannot be read.
What people write in BookStack has no such tag, and is never changed."""
from dataclasses import dataclass, field
import hashlib
from html import escape
import itertools
import logging
import posixpath
import re
import time

import httpx

from .library import GONE, MAX_IMAGE, Folder, Page, read, within
from .render import LONG, MOST, code, render, still
from .search import SPECS
from .specs import book as book_of

log = logging.getLogger("aeion-core")
KINDS = ("shelves", "books", "chapters", "pages")
TYPES = {"bookshelf": "shelves", "book": "books", "chapter": "chapters", "page": "pages"}
PICTURES = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif")  # BookStack keeps these; Core serves the others itself.
VERSION = re.compile(r'.*id="bkmrk-git-([0-9a-f]{12})"', re.S)  # The last one: a paragraph that begins with "Git" has such an address too.
LIST = 500


class BookStack:
    """Its API, as the account that writes the pages of Git."""

    def __init__(self, url, token_id, token_secret, http=None):
        self.http = http or httpx.Client(base_url=url.rstrip("/") + "/api/", timeout=60, headers={"Authorization": f"Token {token_id}:{token_secret}"})

    def call(self, method, path, **more):
        while (answer := self.http.request(method, path, **more)).status_code == 429:
            time.sleep(min(int(answer.headers.get("Retry-After", 5)), 60))
        answer.raise_for_status()
        return answer.json() if answer.content else None

    def all(self, kind):
        """Every row of a list. One that is not whole raises, so nothing is deleted because BookStack failed to name it."""
        found, total = {}, None
        while total is None or len(found) < total:
            part, before = self.call("GET", kind, params={"count": LIST, "offset": len(found), "sort": "+id"}), len(found)
            total = part["total"]
            found.update({row["id"]: row for row in part["data"]})
            if len(found) == before and total:
                raise ValueError(f"BookStack names {before} {kind} of {total}")
        return list(found.values())

    def me(self):
        """The number of this account, from something it made, or None when it made nothing yet."""
        found = self.call("GET", "search", params={"query": "{created_by:me}", "count": 1})["data"]
        return self.call("GET", f"{TYPES[found[0]['type']]}/{found[0]['id']}")["created_by"]["id"] if found else None


@dataclass
class Want:
    """One thing BookStack must hold."""
    kind: str
    key: str  # Its path, the value of its tag Source.
    name: str
    parent: str = ""
    about: str = ""
    place: int = 0
    page: Page | None = None
    text: str = ""  # The Markdown of a page made from a specification.
    tags: dict = field(default_factory=dict)


def plan(view):
    """[Want] in the order they are made: whoever holds a thing comes before it."""
    wanted = []

    def fill(folder, book, chapter="", above=(), places=None):
        places = itertools.count() if places is None else places
        for one in folder.inside:
            if isinstance(one, Page):
                tags = {name: value for name, value in (("Type", one.kind), ("Status", one.status), ("Stale after", one.stale)) if value}
                wanted.append(Want("pages", one.key, one.title, chapter or book, place=next(places), page=one, tags=tags))
            else:
                key, titles = f"{project}/{one.path}", (*above, one.title)
                wanted.append(Want("chapters", key, " › ".join(titles), book, one.description, next(places)))
                fill(one, book, key, titles, places)
    for project, root in view.projects.items():
        wanted.append(Want("shelves", project, project, about=root.description))
        loose = [one for one in root.inside if isinstance(one, Page)]
        for folder in [*([Folder(root.path, root.title, root.description, loose)] if loose else []), *(one for one in root.inside if isinstance(one, Folder))]:
            key = f"{project}/{folder.path}"
            wanted.append(Want("books", key, folder.title, project, folder.description))
            fill(folder, key)
    if view.programs:
        wanted.append(Want("shelves", SPECS, "Specifications", about="What each program must do, from the folder specs/."))
    for program, one in sorted(view.programs.items()):
        wanted.append(Want("books", f"{SPECS}{program}", f"{program} {one.spec['project']['name']}", SPECS, one.spec["project"]["description"]))
        wanted += [Want("pages", f"{SPECS}{program}/{key}", title, f"{SPECS}{program}", place=at, text=text)
                   for at, (key, title, text) in enumerate(book_of(one, view.waiting.get(program)))]
    return wanted


def stands(key, closed):
    """Is this in a place that cannot be read now, or around one? Then nobody knows that it left."""
    return any(within(key, place) or within(place, key.rstrip("/")) for place in closed)


class Addresses:
    """Where everything opens: the page of a file at the anchor of a heading, the page of a requirement, a picture."""

    def __init__(self, view, held, pictures):
        self.view, self.held, self.pictures = view, held, pictures
        self.books = {row["id"]: row["slug"] for row in held["books"].values()}

    def page(self, key, anchor=""):
        row = self.held["pages"].get(key)
        if row is None or row["book_id"] not in self.books:
            return None
        return f"/docs/books/{self.books[row['book_id']]}/page/{row['slug']}" + (f"#bkmrk-{anchor}" if anchor else "")

    def number(self, program=None):
        """What gives an ID its address: the program named before it, else the page's own, else the only one that holds it."""
        def link(number, named=None):
            programs = self.view.programs
            if number in programs:
                return self.page(f"{SPECS}{number}/overview")
            own = next((name for name in (named, program) if name in programs), None)
            if own and named == own and not programs[own].holds(number):
                return None
            holding = [own] if own and programs[own].holds(number) else [name for name, one in programs.items() if one.holds(number)]
            return self.object(holding[0], number) if len(holding) == 1 else None
        return link

    def object(self, program, number):
        node = self.view.programs[program].nodes.get(number)
        return self.page(f"{SPECS}{program}/{node['kind'].lower()}", number.lower()) if node else self.page(f"{SPECS}{program}/overview")

    def links(self, page):
        """What turns an address written in this page of Git into the one to open, or None when it leads to nothing here."""
        def link(href, image=False):
            if href.startswith("#"):
                return f"#bkmrk-{href[1:]}" if len(href) > 1 else None
            if re.match(r"(?:https?:|mailto:)", href, re.I):
                return href
            to = self.view.target(page, href)
            if not to:
                return None
            return self.pictures.get(to[0]) or f"/library/file/{to[0]}" if to[0] in self.view.images else None if image else self.page(*to)
        return link


# @req REQ-008
class Shelves:
    def __init__(self, api):
        self.api, self.me, self.seen, self.wanted, self.done, self.total = api, None, {}, [], 0, 0
        self.pictures, self.known, self.away, self.waiting = {}, {}, {}, set()

    def leaving(self, kind, things):
        """Those of these things that have been away for GONE seconds. One that comes back before starts anew. While others are to
        follow, `waiting` holds their kind."""
        now = time.monotonic()
        self.away[kind] = {one: self.away.get(kind, {}).get(one, now) for one in things}
        given = [one for one, since in self.away[kind].items() if now - since >= GONE]
        (self.waiting.discard if len(given) == len(self.away[kind]) else self.waiting.add)(kind)
        return given

    def held(self):
        """({kind: {key: row}} of what comes from Git, the rows of the pages people wrote, what nobody claims)."""
        self.me = self.me or self.api.me()
        ours, people, lost, seen = {kind: {} for kind in KINDS}, [], [], {}  # Read once, then again when its date changes.
        for kind in KINDS:
            for row in self.api.all(kind):
                if row["created_by"] != self.me:
                    people.append(row | {"kind": kind})
                    continue
                at = kind, row["id"]
                if at not in self.seen or self.seen[at][0] != row["updated_at"]:
                    whole = self.api.call("GET", f"{kind}/{row['id']}")
                    source = next((tag["value"] for tag in whole["tags"] if tag["name"] == "Source"), None)
                    found = VERSION.search(whole.get("raw_html") or "")
                    seen[at] = row["updated_at"], source, found and found[1], [book["id"] for book in whole.get("books", ())]
                else:
                    seen[at] = self.seen[at]
                _, source, version, books = seen[at]
                row |= {"kind": kind, "version": version if row["updated_by"] == self.me else None, "books": books}
                if source and source not in ours[kind]:
                    ours[kind][source] = row
                else:  # Made by an older aeion-core, or twice because a start was cut short.
                    lost.append(row)
        self.seen = seen
        return ours, people, lost

    def keep(self, row, kind, key, books=()):
        """What BookStack answered to a write, kept like a row of its list."""
        maker, found = row["created_by"], VERSION.search(row.get("raw_html") or "")
        self.me = self.me or (maker["id"] if isinstance(maker, dict) else maker)
        self.seen[kind, row["id"]] = row["updated_at"], key, found and found[1], list(books)
        return {name: row.get(name) for name in ("id", "slug", "name", "book_id", "chapter_id", "priority", "description")} | {
            "kind": kind, "version": found and found[1], "books": list(books)}

    def write(self, view):
        """Make BookStack equal to this view. (addresses, the rows of people's pages, how many things failed)"""
        wanted, (ours, people, lost) = plan(view), self.held()
        failed, late, self.wanted, self.done, self.total = 0, False, wanted, 0, len(wanted)
        self.renamed(wanted, ours, view.closed)
        for want in wanted:
            try:
                self.shell(want, ours)
            except (httpx.HTTPStatusError, KeyError) as error:
                failed += 1
                log.warning("%s not made in BookStack: %s", want.key, error)
        self.photograph(view, ours)
        addresses = Addresses(view, ours, self.pictures)
        for want in wanted:
            try:
                if want.kind == "pages" and want.key in ours["pages"]:
                    self.fill(want, ours, addresses)
            except (httpx.HTTPStatusError, httpx.ReadTimeout) as error:  # This page alone: the next turn tries again.
                if late and isinstance(error, httpx.ReadTimeout):  # Two pages in one turn: it is BookStack that does not answer.
                    raise
                late, failed = late or isinstance(error, httpx.ReadTimeout), failed + 1
                log.warning("%s not written in BookStack: %s", want.key, error)
            self.done += 1
        self.arrange(wanted, ours)
        self.remove(wanted, ours, people, lost, view.closed)
        return addresses, [row for row in people if row["kind"] == "pages" and not row["draft"] and not row["template"]], failed

    def renamed(self, wanted, ours, closed):
        """A file that vanished and a new one with the same title are one page: its address, its history and its comments stay. So
        are the pages of a project whose folder has another name."""
        asked = {kind: {want.key: want for want in wanted if want.kind == kind} for kind in KINDS}
        for kind in KINDS:
            gone = {key: row for key, row in ours[kind].items() if key not in asked[kind] and not stands(key, closed)}
            for key, want in asked[kind].items():
                if key not in ours[kind]:
                    like = [old for old, row in gone.items() if row["name"] == want.name]
                    same = [old for old in like if re.split("[/:]", old)[0] == re.split("[/:]", key)[0]] or [
                        old for old in like if old.partition("/")[2] == key.partition("/")[2] and old.partition("/")[0] not in asked["shelves"] and not old.startswith(SPECS)]
                    same = same if len(same) == 1 else [old for old in same if posixpath.basename(old) == posixpath.basename(key)]
                    if len(same) == 1:
                        ours[kind][key] = ours[kind].pop(same[0]) | {"moved": True}
                        gone.pop(same[0])

    def body(self, want):
        return {"name": want.name[:255], "tags": [{"name": "Source", "value": want.key[:255]}, *({"name": name, "value": value[:255]} for name, value in want.tags.items())]}

    def shell(self, want, ours):
        """This thing with its name and its place. The text of a new page waits until every page has an address."""
        held, body = ours[want.kind].get(want.key), self.body(want)
        if want.kind in ("chapters", "pages"):
            chapter = ours["chapters"].get(want.parent)
            body |= {"priority": want.place} | ({"chapter_id": chapter["id"]} if chapter else {"book_id": ours["books"][want.parent]["id"]})
        if want.kind != "pages":
            body["description"] = want.about[:1000]
        if held is None:
            row = self.api.call("POST", want.kind, json=body | ({"html": "<p>…</p>"} if want.kind == "pages" else {}))
            ours[want.kind][want.key] = self.keep(row, want.kind, want.key)
        elif held.get("moved") or "book_id" in body and held["chapter_id"] or any((held[name] or "") != (body[name] or "") for name in body if name != "tags"):
            row = self.api.call("PUT", f"{want.kind}/{held['id']}", json=body)
            ours[want.kind][want.key] = self.keep(row, want.kind, want.key, held["books"]) | {"books": held["books"]}

    def fill(self, want, ours, addresses):
        """The text of a page, when it is another one than BookStack holds."""
        page, text = want.page, want.page.text if want.page else want.text
        why = f"More than {LONG:,} characters or {MOST:,} parts"
        if page:
            how = addresses.links(page), addresses.number(addresses.view.bound.get(page.project))
            origin = still(f"From Git: <code>{escape(page.key, quote=False)}</code>")
        else:
            program = want.key.removeprefix(SPECS).partition("/")[0]
            how = lambda href, image=False: None, addresses.number(program), not want.key.endswith("/overview")
            origin = f"From the specification of {program}"
        try:
            html = render(text, *how)
        except Exception as error:  # Nothing here asks a tool: it is this page alone.
            log.warning("%s is shown as plain text: %s: %s", want.key, type(error).__name__, str(error)[:200])
            html, why = still(code(text)), "Its Markdown cannot be laid out"
        stale = f". To check again since {page.stale}" if page and re.fullmatch(r"\d{4}-\d\d-\d\d", page.stale) and page.stale < time.strftime("%Y-%m-%d") else ""
        plain = f". {why}: shown as plain text" if html == still(code(text)) else ""
        version = hashlib.sha256(f"1 {want.name} {want.tags} {origin}{stale}{plain} {html}".encode()).hexdigest()[:12]
        held = ours["pages"][want.key]
        if held["version"] != version:
            row = self.api.call("PUT", f"pages/{held['id']}", json=self.body(want) | {"html": f'{html}<p id="bkmrk-git-{version}">{origin}{stale}{plain}</p>'})
            ours["pages"][want.key] = self.keep(row, "pages", want.key)

    def photograph(self, view, ours):
        """The pictures of the pages, each once in BookStack's gallery, under a name that holds what it is."""
        held = {row["name"][:12]: row for row in self.api.all("image-gallery") if row["created_by"] == self.me} if view.images or self.pictures or self.away.get("pictures") else {}
        first = next(iter(ours["pages"].values()), None)
        last, whole, self.pictures, known = self.pictures, not view.closed, {}, {}
        for key, (path, state) in view.images.items():
            if not key.lower().endswith(PICTURES) or not first:
                continue
            try:
                if key in self.known and self.known[key][0] == state:
                    known[key] = self.known[key]
                if key not in known or known[key][1] not in held:
                    content = read(path, MAX_IMAGE)
                    known[key] = state, hashlib.sha256(content).hexdigest()[:12]
                name = known[key][1]
                if name not in held:
                    held[name] = self.api.call("POST", "image-gallery", data={"type": "gallery", "uploaded_to": first["id"], "name": f"{name} {posixpath.basename(key)}"[:180]},
                                               files={"image": (posixpath.basename(key).lower(), content)})
                self.pictures[key] = "/docs/" + held[name]["url"].partition("/docs/")[2]
            except (OSError, httpx.HTTPStatusError) as error:
                log.warning("%s not copied: %s", key, error)
                whole = whole and not isinstance(error, OSError)
                if key in last and key in self.known:
                    self.pictures[key], known[key] = last[key], self.known[key]
        self.known = known
        for name in self.leaving("pictures", held.keys() - {name for _, name in known.values()} if whole else ()):
            self.api.call("DELETE", f"image-gallery/{held[name]['id']}")

    def arrange(self, wanted, ours):
        """The books of each shelf, in order. Books people put there stay, after them."""
        for shelf in (want for want in wanted if want.kind == "shelves" and want.key in ours["shelves"]):
            row, mine = ours["shelves"][shelf.key], {one["id"] for one in ours["books"].values()}
            books = [ours["books"][want.key]["id"] for want in wanted if want.kind == "books" and want.parent == shelf.key and want.key in ours["books"]]
            if [number for number in row["books"] if number in mine] != books:
                try:  # The date of a shelf does not change when somebody adds a book, so its books are read now.
                    held = [book["id"] for book in self.api.call("GET", f"shelves/{row['id']}")["books"]]
                    books += [number for number in held if number not in mine]
                    self.keep(self.api.call("PUT", f"shelves/{row['id']}", json={"books": books}), "shelves", shelf.key, books)
                except httpx.HTTPStatusError as error:
                    log.warning("%s not arranged in BookStack: %s", shelf.key, error)

    def remove(self, wanted, ours, people, lost, closed):
        """What has left the folders goes to the recycle bin. A book or a chapter that still holds a page stays."""
        asked = {(want.kind, want.key) for want in wanted}
        away = self.leaving("pages", [(kind, key) for kind in KINDS for key in ours[kind] if (kind, key) not in asked and not stands(key, closed)])
        gone = [*((row, None) for row in lost), *((ours[kind][key], key) for kind, key in away)]
        for row, key in sorted(gone, key=lambda one: -KINDS.index(one[0]["kind"])):
            inside = {"books": "book_id", "chapters": "chapter_id"}.get(row["kind"])
            if inside and any(one.get(inside) == row["id"] for one in (*people, *ours["chapters"].values(), *ours["pages"].values())):
                continue
            try:
                self.api.call("DELETE", f"{row['kind']}/{row['id']}")
            except httpx.HTTPStatusError as error:
                if error.response.status_code != 404:  # Already gone with the book that held it.
                    log.warning("%s %s not removed: %s", row["kind"], row["id"], error)
                    continue
            if key:
                ours[row["kind"]].pop(key)

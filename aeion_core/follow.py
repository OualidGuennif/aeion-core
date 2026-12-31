"""Keeps BookStack and the search equal to the folders, from one thread, for as long as Core runs."""
import logging
import threading
import time

import httpx

from .search import PASSAGE_CHARS, SPECS, WRITTEN, Passage, cut, passages, written
from .specs import about

log = logging.getLogger("aeion-core")
LOOK, AGAIN, RETRY = 10, 60, 5  # Seconds between two looks at the folders, at BookStack, and after a tool that was away.


def sections(source, read, text):
    """What `read` finds in the text of a page, or this text cut by its length alone when it fails: the other pages go on."""
    try:
        return read(text)
    except Exception as error:  # Nothing here asks a tool: it is this page alone.
        log.warning("%s is searched as plain text: %s: %s", source, type(error).__name__, str(error)[:200])
        return [("", "", text[at:at + PASSAGE_CHARS]) for at in range(0, len(text), PASSAGE_CHARS)]


def of_pages(view, addresses):
    """(source, its passages) for each page of Git that has its address. Its description comes first: it says what the page is about.
    It ends with an empty line, for the text before the first heading has the same address."""
    for key, page in view.pages.items():
        if link := addresses.page(key):
            found = [Passage(key, f"{link}#{anchor}" if anchor else link, page.title, where, text) for where, anchor, text in sections(key, passages, page.text)]
            yield key, [Passage(key, link, page.title, "", f"{page.description or page.title}\n\n")] * bool(page.description or not found) + found


def of_programs(view, addresses):
    """(source, its passages) for each page of a specification: what the program is, then a passage per requirement."""
    for program, one in view.programs.items():
        project, kinds, first = one.spec["project"], {}, f"{SPECS}{program}/overview"
        if link := addresses.page(first):
            yield first, [Passage(first, link, f"{program} {project['name']}", "", part) for _, _, part in cut([("", "", project["description"])])]
        for number, node in sorted(one.nodes.items()):
            kinds.setdefault(node["kind"].lower(), []).append(number)
        for kind, numbers in kinds.items():
            source, found = f"{SPECS}{program}/{kind}", []
            for number in numbers:
                title, _, said, links = about(one, number)
                text = "\n\n".join(filter(None, [said, "\n".join(f"{relation}: {', '.join(ids)}" for relation, ids in links.items())]))
                found += [Passage(source, addresses.object(program, number), f"{program} {number} {title}", "", part)
                          for _, _, part in cut([("", "", text or title)])]
            if addresses.page(source):
                yield source, found


class Follower(threading.Thread):
    def __init__(self, library, shelves, index):
        super().__init__(name="follower", daemon=True)
        self.library, self.shelves, self.index = library, shelves, index
        self.addresses, self.whole, self.indexed, self.theirs, self.halted = None, False, 0, {}, threading.Event()

    def run(self):
        view, last, away = None, float("-inf"), None
        while True:
            pause = LOOK
            try:
                now = self.library.now()
                if now is not view or self.shelves.waiting or time.monotonic() - last >= AGAIN:
                    self.turn(now)
                    view, last, away = now, time.monotonic(), None
            except Exception as error:  # A tool that starts, or is away: the next turn begins again from what is there.
                said = f"{type(error).__name__}: {str(error)[:200]}"
                if said != away:
                    log.warning("following the folders: %s", said)
                away, pause, self.index.held = said, RETRY, None
            if self.halted.wait(pause):
                return

    def loading(self):
        """How far the first loading is, in words, or nothing once everything is there."""
        return "" if self.whole else f"{100 * (self.shelves.done + self.indexed) // max(2 * self.shelves.total, 1)}%"

    def turn(self, view):
        started, changed = time.monotonic(), 0
        try:
            self.index.open()  # First of all: a question asked during the first loading finds what is already there.
        except httpx.HTTPError:  # Without the search, the pages go on. It is asked again after them.
            pass
        self.addresses, people, failed = self.shelves.write(view)
        # What BookStack still holds can still be found.
        self.indexed, sources = 0, {*view.pages, *(want.key for want in self.shelves.wanted if want.kind == "pages"), *self.addresses.held["pages"]}
        for part in (of_pages(view, self.addresses), of_programs(view, self.addresses), self.of_people(people)):
            for source, found in part:
                sources.add(source)
                try:
                    changed += self.index.put(source, found)
                except ValueError as error:  # This page alone: what the index holds of it stays, and the next turn tries again.
                    failed += 1
                    log.warning("%s not written in the search: %s", source, str(error)[:200])
                self.indexed += 1
        self.index.keep(sources)
        if not self.whole or changed:
            log.info("BookStack and the search are up to date in %.0f s: %s pages changed%s", time.monotonic() - started, changed, f", {failed} failed" if failed else "")
        self.whole = True

    def of_people(self, rows):
        """(source, its passages) for each page people wrote in BookStack, read again when its date changes."""
        held = {}
        for row in rows:
            source, link = f"{WRITTEN}{row['id']}", f"/docs/link/{row['id']}"
            if self.theirs.get(source, ("",))[0] == row["updated_at"]:
                held[source] = self.theirs[source]
            else:
                try:
                    html = self.shelves.api.call("GET", f"pages/{row['id']}")["html"]
                except httpx.HTTPStatusError:  # Gone since it was listed, or closed to this account.
                    continue
                held[source] = row["updated_at"], [Passage(source, f"{link}#{anchor}" if anchor else link, row["name"], where, text) for where, anchor, text in sections(source, written, html)]
        self.theirs = held
        for source, (_, found) in held.items():
            yield source, found

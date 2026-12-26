"""BookStack pages in Weaviate, cut by heading. BookStack is the only source: this index can be deleted and is rebuilt.

One function keeps it right: `sync` lists the pages the token may read and makes the index match. A webhook only runs it
sooner, so a lost webhook, a forged one, or a page the reader may no longer see costs minutes and never a wrong index."""
import hashlib
import logging
import re
import threading
import time

import httpx
import weaviate
from weaviate.classes.config import Configure, DataType, Property, Tokenization
from weaviate.classes.query import Filter, HybridFusion, MetadataQuery
from weaviate.util import generate_uuid5

log = logging.getLogger("aeion-docs")
COLLECTION = "Passage"
PASSAGE_CHARS = 1200  # About one idea. After a change of this or of the embedding model, remove the weaviate volume: see the README.
PAGE_LIST = 500
BOOK = "Specifications"
RETRY = 20
# Measured in eval/: 0 is words alone, 1 is meaning alone, and both together find more. Heavier titles found nothing more.
ALPHA = 0.75
HEADING = re.compile(r"(#{1,6})\s+(.+?)\s*#*$")


class SearchFailed(Exception):
    """Weaviate or the embedding model is away."""


class BookStack:
    """`url` is where this process reaches BookStack, `public` the address people open."""

    def __init__(self, url, public, token_id, token_secret):
        self.public = public.rstrip("/")
        self.http = httpx.Client(base_url=url.rstrip("/") + "/api/", timeout=20, headers={"Authorization": f"Token {token_id}:{token_secret}"})

    def call(self, method, path, **more):
        while (answer := self.http.request(method, path, **more)).status_code == 429:
            # BookStack takes 180 requests a minute: a first index of many pages waits its turn.
            time.sleep(min(int(answer.headers.get("Retry-After", 5)), 60))
        answer.raise_for_status()
        return answer

    def get(self, path, **query):
        return self.call("GET", path, params=query)

    def pages(self):
        """{page id: (title, last change)} of every page the token may read. A list that is not whole raises, so nothing is
        deleted because of a page BookStack failed to name."""
        found, total = {}, None
        while total is None or len(found) < total:
            part = self.get("pages", count=PAGE_LIST, offset=len(found), sort="+id").json()
            total, before = part["total"], len(found)
            found.update({page["id"]: page for page in part["data"]})
            if len(found) == before and total:
                raise ValueError(f"BookStack names {before} pages of {total}")
        return {number: (page["name"], page["updated_at"]) for number, page in found.items() if not (page["draft"] or page["template"])}

    def markdown(self, number):
        return self.get(f"pages/{number}/export/markdown").text

    def link(self, number):
        return f"{self.public}/link/{number}"

    def publish(self, written, kept=()):
        """Keep one page per program in the book Specifications: {program: (title, Markdown)}. A page changed by hand is written
        again. The page of a program that is neither written nor `kept` goes to BookStack's recycle bin."""
        books = self.get("books", **{"filter[name]": BOOK}).json()["data"]
        if not books and not written:
            return
        book = books[0]["id"] if books else self.call("POST", "books", json={
            "name": BOOK, "description": "Written from the specs folder. Change a specification there, not here."}).json()["id"]
        held = {page["name"].split(" ")[0]: page["id"] for page in self.get("pages", count=PAGE_LIST, **{"filter[book_id]": book}).json()["data"]}
        for program, (title, markdown) in written.items():
            page = {"name": title[:255], "markdown": markdown}
            if program not in held:
                self.call("POST", "pages", json=page | {"book_id": book})
            elif self.get(f"pages/{held[program]}").json()["markdown"].strip() != markdown.strip():
                self.call("PUT", f"pages/{held[program]}", json=page)
        for program in sorted(set(held) - set(written) - set(kept)):
            self.call("DELETE", f"pages/{held[program]}")


def passages(markdown):
    """[(heading path, text)] of a page: one per section, a long one cut between paragraphs. A # inside a code block is code."""
    path, sections, lines, fence = [], [], [], None
    for line in [*markdown.splitlines(), None]:
        mark = line is not None and re.match(r"\s*(`{3,}|~{3,})", line)
        if mark:
            fence = None if fence and mark[1].startswith(fence) else fence or mark[1]
        heading = line is not None and not fence and not mark and HEADING.match(line)
        if line is None or heading:
            sections.append((" › ".join(title for _, title in path), "\n".join(lines).strip()))
            lines = []
            if heading:
                level = len(heading[1])
                path = [part for part in path if part[0] < level] + [(level, heading[2])]
        else:
            lines.append(line)
    cut = []
    for where, text in sections:
        piece = ""
        for paragraph in re.split(r"\n\s*\n", text):
            # A long table or list has no empty line: it is cut between its lines, and a long line between its words.
            between = "\n\n"
            for line in paragraph.split("\n") if len(paragraph) > PASSAGE_CHARS else [paragraph]:
                while line:
                    part = line if len(line) <= PASSAGE_CHARS else line[:max(line.rfind(" ", 0, PASSAGE_CHARS), 0) or PASSAGE_CHARS]
                    if piece and len(piece) + len(between) + len(part) > PASSAGE_CHARS:
                        cut.append((where, piece))
                        piece = ""
                    piece += (between if piece else "") + part
                    line = line[len(part):].lstrip()
                    between = " " if line else "\n"
        if piece.strip():
            cut.append((where, piece))
    return cut


class Index:
    def __init__(self, bookstack, client, specs=None):
        self.specs = specs
        self.bookstack, self.client, self.again, self.wake, self.lock = bookstack, client, set(), threading.Event(), threading.Lock()
        self.last, self.closed = None, False
        if not client.collections.exists(COLLECTION):
            def text(name, **more):
                return Property(name=name, data_type=DataType.TEXT, vectorize_property_name=False, **more)
            client.collections.create(
                COLLECTION, vector_config=Configure.Vectors.text2vec_model2vec(
                    source_properties=["title", "heading", "body"], vectorize_collection_name=False,
                    # Whole vectors: on this many passages compression saves little and can lose a good answer.
                    vector_index_config=Configure.VectorIndex.hnsw(quantizer=Configure.VectorIndex.Quantizer.none())),
                properties=[text("title"), text("heading"), text("body"),
                            text("stamp", tokenization=Tokenization.FIELD),
                            Property(name="page", data_type=DataType.INT), Property(name="part", data_type=DataType.INT)])
        self.passages = client.collections.get(COLLECTION)

    def held(self):
        """{page id: the stamps of its first passages}. The first passage is written last: a page cut short has none."""
        found = {}
        for item in self.passages.iterator(return_properties=["page", "part", "stamp"]):
            stamps = found.setdefault(item.properties["page"], set())
            if item.properties["part"] == 0:
                stamps.add(item.properties["stamp"])
        return found

    def put(self, number, title, changed):
        markdown = self.bookstack.markdown(number)
        stamp = f"{changed} {hashlib.sha256(f'{title}{markdown}'.encode()).hexdigest()[:16]}"
        cut = passages(markdown) or [("", title)]
        for part, (heading, body) in reversed(list(enumerate(cut))):
            values = dict(page=number, part=part, stamp=stamp, title=title, heading=heading, body=body)
            key = generate_uuid5(f"{number} {stamp} {part}")
            if not self.passages.data.exists(key):
                self.passages.data.insert(values, uuid=key)
        self.passages.data.delete_many(where=Filter.by_property("page").equal(number) & Filter.by_property("stamp").not_equal(stamp))

    def sync(self, again=()):
        """Make the index match BookStack; pages in `again` are read even when their date did not change. (put, removed)"""
        with self.lock:
            try:
                pages = self.bookstack.pages()
            except httpx.HTTPStatusError as error:
                self.closed = error.response.status_code in (401, 403)
                raise
            self.closed, held = False, self.held()
            gone = sorted(set(held) - set(pages))
            for number in gone:
                self.passages.data.delete_many(where=Filter.by_property("page").equal(number))
            old = [n for n, (_, changed) in pages.items() if n in again or len(held.get(n, ())) != 1 or not next(iter(held[n])).startswith(changed + " ")]
            failed = []
            for number in old:
                try:
                    self.put(number, *pages[number])
                except httpx.HTTPStatusError as error:  # This page alone: the others go on, and the next sync tries it again.
                    log.warning("page %s not read: %s", number, error.response.status_code)
                    failed.append(number)
            self.again |= set(failed)
            self.last = {"pages": len(pages), "read": len(old) - len(failed), "removed": len(gone), "failed": len(failed)}
            return self.last

    def write_specs(self):
        if self.specs:
            self.bookstack.publish(self.specs.pages(), self.specs.folders())

    def hint(self, number=None):
        """A webhook spoke: sync now. The page it names is read again, and nothing else it says is believed."""
        if number is not None:
            self.again.add(number)
        self.wake.set()

    def follow(self, every, stop):
        """Sync at the start, at each hint and every `every` seconds, until `stop` is set."""
        while not stop.is_set():
            self.wake.clear()
            again, self.again = self.again, set()
            wait = every
            try:
                self.write_specs()
            except Exception as error:  # A broken specification or a page BookStack refuses: the other pages are indexed all the same.
                log.warning("specifications not written: %s: %s", type(error).__name__, str(error)[:200])
            try:
                log.info("index: %s", self.sync(again))
            except Exception as error:  # BookStack or Weaviate is away: keep the hints, try again.
                self.again |= again
                wait = min(every, RETRY)
                log.warning("index not synced: %s: %s", type(error).__name__, str(error)[:200])
            self.wake.wait(wait)

    def search(self, question, limit=8, alpha=ALPHA):
        """The passages closest to the question, by meaning and by word together, best first."""
        if self.closed:
            raise SearchFailed("BookStack no longer lets this chat read its pages.")
        try:
            if not self.client.is_ready():  # Asked first: the client would try a query again for a minute.
                raise weaviate.exceptions.WeaviateBaseError("Weaviate is not ready")
            found = self.passages.query.hybrid(question, alpha=alpha, limit=limit, fusion_type=HybridFusion.RELATIVE_SCORE,
                                               query_properties=["title", "heading", "body"], return_metadata=MetadataQuery(score=True))
        except weaviate.exceptions.WeaviateBaseError as error:
            log.warning("search: %s", str(error)[:200])
            raise SearchFailed("the search is away; try again in a minute.") from error
        return [{"page": item.properties["page"], "title": item.properties["title"], "heading": item.properties["heading"],
                 "text": item.properties["body"], "link": self.bookstack.link(item.properties["page"]),
                 "score": round(item.metadata.score, 4)} for item in found.objects]



def connect(host, key):
    return weaviate.connect_to_custom(host, 8080, False, host, 50051, False, auth_credentials=weaviate.auth.AuthApiKey(key))

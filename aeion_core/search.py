"""The pages and the requirements in Weaviate, cut by heading. A small model here turns each passage and each question into
numbers, and Weaviate finds the ones that mean the same or share their words. The index can be deleted: it is made again."""
from dataclasses import dataclass, replace
import hashlib
from html.parser import HTMLParser
import itertools
import json
import logging
import os
from pathlib import Path
import re
import threading
import uuid

import httpx
import numpy

from .render import LINE, plain, slug

log = logging.getLogger("aeion-core")
SPECS, WRITTEN = "spec:", "written:"  # A source is the path of a page of Git, or begins with one of these.
PASSAGE_CHARS = 1200  # About one idea.
SECTION_CHARS, ROOM = 8000, 24000  # What `whole` gives of one section, and adds in all.
AROUND = 2 * SECTION_CHARS // PASSAGE_CHARS + 3  # Passages on each side. Two that follow each other hold more than PASSAGE_CHARS, so this is past the end.
TOKENS, BATCH = 512, 8  # More at once is no faster on a processor, and takes much more memory.
# Measured by tests/questions.py: 0 is words alone, 1 is meaning alone.
ALPHA = 0.85
POOL = 120  # Passages Weaviate gives for one search. Ten projects may hold the same one.
HEADING = re.compile(r"(#{1,6})\s+(.+?)\s*#*$")
FIELDS = {"source": "field", "stamp": "field", "link": "field", "title": "word", "heading": "word", "body": "word"}


class SearchFailed(Exception):
    """Weaviate is away."""


@dataclass(frozen=True)
class Passage:
    source: str  # The page it was cut from.
    link: str
    title: str
    heading: str
    text: str
    part: int = 0  # Its rank in the page.
    stamp: str = ""  # The version of the page.

    @property
    def place(self):
        """The project, or the program, it belongs to."""
        return "written in BookStack" if self.source.startswith(WRITTEN) else self.source.removeprefix(SPECS).partition("/")[0]

    @property
    def meant(self):
        return f"{self.title} › {self.heading}\n{self.text}" if self.heading else f"{self.title}\n{self.text}"


def cut(sections):
    """[(heading path, anchor, text)] with no text longer than a passage: a long one is cut between its paragraphs."""
    pieces = []
    for where, anchor, text in sections:
        piece = ""
        for paragraph in re.split(r"\n\s*\n", text):
            # A long table or list has no empty line: it is cut between its lines, and a long line between its words.
            between = "\n\n"
            for line in paragraph.split("\n") if len(paragraph) > PASSAGE_CHARS else [paragraph]:
                at = 0
                while at < len(line):
                    end = at + PASSAGE_CHARS
                    end = len(line) if end >= len(line) else (line.rfind(" ", at + 1, end) if line.rfind(" ", at + 1, end) > 0 else end)
                    part, at = line[at:end].strip(), end
                    if piece and len(piece) + len(between) + len(part) > PASSAGE_CHARS:
                        pieces.append((where, anchor, piece))
                        piece = ""
                    piece += (between if piece else "") + part
                    between = " " if at < len(line) else "\n"
        if piece.strip():
            pieces.append((where, anchor, piece))
    return pieces


class Sections:
    """The sections of a page while it is read: each with the path of its headings."""

    def __init__(self):
        self.path, self.found, self.lines, self.anchor = [], [], [], ""

    def heading(self, level, title, anchor):
        self.close()
        self.path, self.anchor = [part for part in self.path if part[0] < level] + [(level, title)], anchor

    def close(self):
        self.found.append((" › ".join(title for _, title in self.path), self.anchor, "\n".join(self.lines).strip()))
        self.lines = []
        return self.found


def passages(markdown):
    """[(heading path, anchor, text)] of a page of Git. A # inside a code block is code."""
    sections, fence, used = Sections(), None, {}
    for line in markdown.splitlines():
        mark = re.match(r"\s{0,20}(`{3,}|~{3,})", line)
        if mark:
            fence = None if fence and mark[1].startswith(fence) else fence or mark[1]
        if not fence and not mark and (heading := HEADING.match(line[:LINE])):
            title = plain(heading[2])
            sections.heading(len(heading[1]), title, f"bkmrk-{slug(title, used)}")
        else:
            sections.lines.append(line)
    return cut(sections.close())


class Written(HTMLParser):
    """The sections of a page written in BookStack, from its HTML."""

    def __init__(self, html):
        super().__init__()
        self.sections, self.title, self.level, self.line = Sections(), None, 0, ""
        self.feed(html)
        self.end()

    def end(self):
        if self.line.strip():
            self.sections.lines.append(self.line.strip())
        self.line = ""

    def handle_starttag(self, tag, attrs):
        if re.fullmatch(r"h[1-6]", tag):
            self.end()
            self.title, self.level = "", int(tag[1])
            self.anchor = dict(attrs).get("id") or ""
        elif tag in ("p", "li", "tr", "pre", "br", "div", "blockquote"):
            self.end()
            self.line = "- " if tag == "li" else ""
            if tag == "p":
                self.sections.lines.append("")
        elif tag in ("td", "th"):
            self.line += " | " if self.line else ""

    def handle_endtag(self, tag):
        if self.title is not None and re.fullmatch(r"h[1-6]", tag):
            self.sections.heading(self.level, " ".join(self.title.split()), self.anchor)
            self.title = None

    def handle_data(self, data):
        if self.title is not None:
            self.title += data
        else:
            self.line += data


def written(html):
    """[(heading path, anchor, text)] of a page people wrote."""
    return cut(Written(html).sections.close())


class Meaning:
    """The model, on the processor: 384 numbers for a text of any of a hundred languages."""

    def __init__(self, folder, threads=4):
        os.environ["ORT_DISABLE_TELEMETRY"] = "1"  # Before it is loaded: it would tell its maker how it is used.
        import onnxruntime
        from tokenizers import Tokenizer
        model = Path(folder) / "model.onnx"
        self.name = hashlib.sha256(model.read_bytes()).hexdigest()[:12]
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads, options.inter_op_num_threads = threads, 1
        options.enable_cpu_mem_arena = False
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self.session = onnxruntime.InferenceSession(str(model), options, providers=["CPUExecutionProvider"])
        self.asked = {given.name for given in self.session.get_inputs()}
        self.tokens = Tokenizer.from_file(str(Path(folder) / "tokenizer.json"))
        self.tokens.no_padding()
        self.tokens.enable_truncation(TOKENS)

    def __call__(self, texts):
        found, order = numpy.zeros((len(texts), 384), numpy.float32), sorted(range(len(texts)), key=lambda at: len(texts[at]))
        for start in range(0, len(order), BATCH):
            part = order[start:start + BATCH]
            read = self.tokens.encode_batch([texts[at] for at in part])
            ids = numpy.zeros((len(part), max(len(one.ids) for one in read)), numpy.int64)
            mask = numpy.zeros_like(ids)
            for at, one in enumerate(read):
                ids[at, :len(one.ids)], mask[at, :len(one.ids)] = one.ids, 1
            given = {"input_ids": ids, "attention_mask": mask, "token_type_ids": numpy.zeros_like(ids)}
            hidden = self.session.run(None, {name: value for name, value in given.items() if name in self.asked})[0]
            mean = (hidden * mask[..., None]).sum(1) / mask.sum(1, keepdims=True)
            found[part] = mean / numpy.maximum(numpy.linalg.norm(mean, axis=1, keepdims=True), 1e-9)
        return found


class Index:
    """The passages in Weaviate. Its collection is named after the model and the cut, so another model makes another index."""

    def __init__(self, url, key, meaning, http=None):
        self.http = http or httpx.Client(base_url=url.rstrip("/") + "/v1/", timeout=30, headers={"Authorization": f"Bearer {key}"})
        self.meaning, self.held, self.lock = meaning, None, threading.Lock()
        self.name = "Passage_" + hashlib.sha256(f"1 {meaning.name} {PASSAGE_CHARS} {TOKENS}".encode()).hexdigest()[:10]

    def call(self, method, path, **more):
        answer = self.http.request(method, path, **more)
        answer.raise_for_status()
        return answer.json() if answer.content else None

    def open(self):
        """{source: its stamp} of what the index holds. The first passage of a source is written last: one cut short has no stamp."""
        if self.held is None:
            if self.name not in {one["class"] for one in self.call("GET", "schema")["classes"]}:
                self.call("POST", "schema", json={"class": self.name, "vectorizer": "none", "properties": [
                    *({"name": name, "dataType": ["text"], "tokenization": how, "indexSearchable": how == "word"} for name, how in FIELDS.items()),
                    {"name": "part", "dataType": ["int"]}]})
            held, after = {}, ""
            while part := self.call("GET", "objects", params={"class": self.name, "limit": 1000} | ({"after": after} if after else {}))["objects"]:
                after = part[-1]["id"]
                for one in part:
                    said = one["properties"]
                    held.setdefault(said["source"], None)
                    if said["part"] == 0:
                        held[said["source"]] = said["stamp"]
            self.held = held
        return self.held

    def put(self, source, found):
        """Hold these passages of this source and no other. True when something had to be written."""
        stamp = hashlib.sha256(json.dumps([(one.link, one.meant) for one in found]).encode()).hexdigest()[:16]
        if self.open().get(source) == stamp:
            return False
        vectors = self.meaning([one.meant for one in found])
        rows = [{"class": self.name, "id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"{source} {stamp} {part}")), "vector": vector.tolist(),
                 "properties": {"source": source, "stamp": stamp, "part": part, "link": one.link, "title": one.title, "heading": one.heading, "body": one.text}}
                for part, (one, vector) in enumerate(zip(found, vectors))]
        rows.reverse()
        for start in range(0, len(rows), 100):
            for one in self.call("POST", "batch/objects", json={"objects": rows[start:start + 100]}):
                if wrong := one.get("result", {}).get("errors"):
                    raise ValueError(f"Weaviate refused a passage: {json.dumps(wrong)[:200]}")
        self.drop(source, stamp)
        self.held[source] = stamp
        return True

    def drop(self, source, but=""):
        self.call("DELETE", "batch/objects", json={"match": {"class": self.name, "where": {"operator": "And", "operands": [
            {"path": ["source"], "operator": "Equal", "valueText": source}, {"path": ["stamp"], "operator": "NotEqual", "valueText": but or "none"}]}}})
        if not but:
            self.held.pop(source, None)

    def keep(self, sources):
        """Forget every other source, and the index of an older model now that this one is whole."""
        for source in set(self.open()) - set(sources):
            self.drop(source)
        for one in self.call("GET", "schema")["classes"]:
            if one["class"] != self.name and re.fullmatch(r"Passage(_\w+)?", one["class"]):
                self.call("DELETE", f"schema/{one['class']}")

    def search(self, question, before="", limit=8, each=2):
        """The passages closest to the question, best first, with at most `each` of one page. A question that follows another is
        searched alone and together with it, and each search gives its best in turn: it may follow on, or change the subject.
        Projects made from one template hold the same pages: a text is given once, from the project the question names if it names one."""
        asked = [text for text in (question.strip(), f"{before[:LINE]}\n{question}" if before.strip() else "") if text]
        if not asked:
            return []
        parts = []
        for text, vector in zip(asked, self.meaning([text[:2000] for text in asked])):
            numbers = json.dumps([round(float(value), 6) for value in vector])
            parts.append(f'q{len(parts)}:{self.name}(limit:{POOL},hybrid:{{query:{json.dumps(text[:LINE])},vector:{numbers},alpha:{ALPHA},'
                         f'fusionType:relativeScoreFusion,properties:["title^2","heading","body"]}}){{source link title heading body part stamp}}')
        try:
            said = self.call("POST", "graphql", json={"query": f"{{Get{{{' '.join(parts)}}}}}"})["data"]["Get"]
            lists = [said[f"q{at}"] or [] for at in range(len(parts))]
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as error:
            log.warning("search: %s: %s", type(error).__name__, str(error).partition("\n")[0][:200])
            raise SearchFailed("The search is away. Try again in a minute.") from error
        rows = [Passage(row["source"], row["link"], row["title"], row["heading"], row["body"], row["part"], row["stamp"]) for turn in itertools.zip_longest(*lists) for row in turn if row]
        named, twins, found, taken = question.lower(), {}, [], {}
        for one in rows:
            twins.setdefault((one.heading, one.text), []).append(one)
        for same in twins.values():  # In the order of their best place.
            one = min(same, key=lambda one: (one.place.lower() not in named, one.source))
            if taken.get(one.source, 0) < each and len(found) < limit:
                taken[one.source] = taken.get(one.source, 0) + 1
                found.append(one)
        return found

    def whole(self, found):
        """These passages, each with what `cut` separated it from: half a table is a wrong answer. The best are completed first, a
        passage already given inside another is left out, and […] marks where a section goes on."""
        near = ",".join(f'{{operator:And,operands:[{{path:["source"],operator:Equal,valueText:{json.dumps(one.source)}}},'
                        f'{{path:["part"],operator:GreaterThanEqual,valueInt:{one.part - AROUND}}},{{path:["part"],operator:LessThanEqual,valueInt:{one.part + AROUND}}}]}}'
                        for one in found)
        if not near:
            return found
        try:
            rows = self.call("POST", "graphql", json={"query": f"{{Get{{{self.name}(limit:1000,where:{{operator:Or,operands:[{near}]}}){{source stamp link heading body part}}}}}}"})
            held = {(row["source"], row["stamp"], row["link"], row["heading"], row["part"]): row["body"] for row in rows["data"]["Get"][self.name]}
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as error:
            log.warning("search: %s: %s", type(error).__name__, str(error).partition("\n")[0][:200])
            return found
        given, room, complete = set(), ROOM, []
        for one in found:
            section = (one.source, one.stamp, one.link, one.heading)  # A page read again in between has another stamp.
            if (*section, one.part) in given:
                continue
            texts, size = {one.part: one.text}, len(one.text)
            ends = {1: one.part, -1: one.part}
            while ends:  # One passage after, one before, and so on, as long as there is one and it fits.
                for way in [*ends]:
                    at = ends[way] = ends[way] + way
                    more = held.get((*section, at))
                    if more is None or (*section, at) in given or size + len(more) > SECTION_CHARS or len(more) > room:
                        ends.pop(way)
                        continue
                    texts[at], size, room = more, size + len(more), room - len(more)
            given |= {(*section, at) for at in texts}
            first, last = min(texts), max(texts)
            text = "[…]" if (*section, first - 1) in held else ""
            for at in sorted(texts):
                # One line cut in two: the next word did not fit in the passage, or only the second piece closes the row of a table.
                row, line, more = text.rpartition("\n")[2], texts.get(at - 1, "").rpartition("\n")[2], texts[at].partition("\n")[0]
                inside = at > first and (len(line) + len(more.split()[0]) + 2 >= PASSAGE_CHARS or row.startswith("|") and not row.endswith("|") and more.endswith("|"))
                text += (" " if inside else "\n") * bool(text) + texts[at]
            text += "\n[…]" * ((*section, last + 1) in held)
            complete.append(replace(one, text=text))
        return complete

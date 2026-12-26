"""The specifications of `specs/`, one program per folder. aeion-framework checks them: this file only opens the accepted
release of each program, for the answers and for the page people read."""
import logging
from pathlib import Path
import re
import sys

PACKAGE = Path(__file__).resolve().parents[1] / "AxiomSpec"
sys.path[:0] = [str(PACKAGE), str(PACKAGE / "qa")]
import axiom  # noqa: E402
import diagrams  # noqa: E402
import queries  # noqa: E402
import release_store  # noqa: E402

log = logging.getLogger("aeion-docs")
ID = re.compile(r"\b[A-Z][A-Z0-9_]*-[0-9]{3,6}\b")
MAX_NAMED, MAX_PROGRAMS = 10, 3
CONTEXT_BYTES = 24_000


def prefix(number):
    return number.rsplit("-", 1)[0]


class Specs:
    def __init__(self, folder):
        self.folder, self.state, self.programs, self.waiting = Path(folder), None, {}, {}

    def open(self):
        """{program: its accepted release}, read again when a file of the folder changed. `waiting` says why a newer one is not."""
        state = release_store.listing([self.folder])
        if state != self.state:
            store = release_store.load([self.folder])
            report = release_store.verify(store)
            held, waiting = {}, {str(Path(file["path"]).relative_to(self.folder)): "cannot be read" for file in report["rejected_files"]}
            for project in report["projects"]:
                name, last = project["project_id"], project["head"]
                head = None if project["tied_heads"] else project["accepted_head"]  # Two releases of one version: neither answers.
                if head:
                    held[name] = queries.Snapshot(store.releases[head["spec_sha256"]])
                if not head or head["spec_sha256"] != last["spec_sha256"]:
                    codes = sorted({error["code"] for error in report["errors"] if error["subject"] in (name, last["spec_sha256"])})
                    waiting[name] = f"{last['version']} is not accepted: {', '.join(codes) or 'incomplete'}"
            for name, why in waiting.items():
                log.warning("specs: %s %s", name, why)
            self.programs, self.waiting, self.state = held, waiting, state
        return self.programs

    def named(self, text):
        """(programs of `text`, {program: the IDs of `text` it holds}, the IDs nobody holds though a program uses their prefix).
        A program named in the text is asked alone, even when it has no accepted release: see `refused`. ISO-9001 is none of these."""
        programs = self.open()
        words = list(dict.fromkeys(ID.findall(text)))[:MAX_NAMED]
        known = {*programs, *self.waiting}
        like = {"PROJECT", *map(prefix, known)}
        chosen = [word for word in words if word in known or prefix(word) in like and not any(one.holds(word) for one in programs.values())]
        asked = {name: programs[name] for name in chosen if name in programs} if chosen else programs
        ids = [word for word in words if word not in chosen]
        held = {name: [i for i in ids if one.holds(i)] for name, one in asked.items()}
        prefixes = {prefix(number) for one in asked.values() for number in one.nodes}
        unknown = [i for i in ids if prefix(i) in prefixes and not any(i in found for found in held.values())]
        return chosen, {name: found for name, found in held.items() if found}, unknown

    def refused(self, chosen):
        """Why these programs cannot answer, in words, or None when they all can."""
        return "; ".join(f"{name}: {self.waiting.get(name, 'there is no such program')}" for name in chosen if name not in self.open()) or None

    def context(self, name, ids):
        """These objects whole, then what binds them as the framework selects it. `complete` is false when some did not fit."""
        one = self.open()[name]
        page = queries.context(one, ids, budget_bytes=CONTEXT_BYTES)
        bound = [{key: item[key] for key in ("id", "kind", "statement", "links")} | {"title": item["content"].get("title")}
                 for item in page["items"] if item["id"] not in ids]
        return {"program": name, "release": one.spec["release"]["version"], "asked": [self.node(name, number) for number in ids],
                "bound": bound, "complete": page["complete"]}

    def node(self, name, number):
        return queries.lookup(self.open()[name], number, "full")

    def diagram(self, name, view, only=None):
        return diagrams.diagram(self.open()[name].spec, view, only)

    def folders(self):
        return {entry.name for entry in self.folder.iterdir() if entry.is_dir()}

    def pages(self):
        """{program: (title, Markdown)}: the whole accepted release in words, as aeion-framework writes it."""
        return {name: (f"{name} {one.spec['project']['name']}", axiom.markdown(one.spec, axiom.check(one.spec)))
                for name, one in self.open().items()}

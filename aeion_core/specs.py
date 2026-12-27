"""The specifications of `specs/`, one program per folder. aeion-framework's service holds and checks them; this file opens the
accepted release of each program and says it in words: a book per program, a page per kind, an anchor per ID."""
import logging
from pathlib import Path

from axiom_service.service import Service, queries  # It also puts the rest of aeion-framework on the path.
import diagrams

from .render import ID

log = logging.getLogger("aeion-core")
MAX_NAMED, MAX_PROGRAMS = 10, 3
CONTEXT_BYTES = 24_000
# What a program is made of, in the order of its page. The first word is the framework's kind.
SECTIONS = {"Requirement": "Requirements", "Goal": "Goals", "Term": "Terms", "Constraint": "Constraints", "StateModel": "State models",
            "Decision": "Decisions", "Assumption": "Assumptions", "Risk": "Risks", "Control": "Controls", "Component": "Components",
            "Scenario": "Scenarios", "TestCase": "Tests"}
# A link reads from both ends: REQ-001 satisfies GOAL-001, GOAL-001 is satisfied by REQ-001.
INWARD = {"satisfies": "satisfied by", "uses_term": "used by", "formalizes": "formalized by", "models": "modelled by",
          "illustrates": "illustrated by", "verifies": "verified by", "checks": "checked by", "implements": "implemented by",
          "depends_on": "needed by", "assumes": "assumed by", "governs": "governed by", "threatens": "threatened by",
          "mitigates": "mitigated by", "realizes": "realized by"}


def prefix(number):
    return number.rsplit("-", 1)[0]


def cell(text):
    """One cell of a table: one line, and no `|` that would open another."""
    return " ".join(str(text or "").split()).replace("|", "\\|")


def table(head, rows):
    lines = [head, ["---"] * len(head), *rows]
    return "\n".join(f"| {' | '.join(map(cell, line))} |" for line in lines)


class Specs:
    def __init__(self, folder):
        self.folder = Path(folder).resolve()
        self.service = Service([self.folder], mode="organization", read_only=True, lock_timeout=30)
        self.report, self.programs, self.waiting = None, {}, {}

    def open(self):
        """{program: its accepted release}, read again when a file of the folder changed. `waiting` says why a newer one is not."""
        with self.service.lock:
            self.service.refresh()
            report = self.service.verify()
            if report is not self.report:
                held, waiting = {}, {str(Path(file["path"]).relative_to(self.folder)): "cannot be read" for file in report["rejected_files"]}
                for project in report["projects"]:
                    name, last = project["project_id"], project["head"]
                    head = None if project["tied_heads"] else project["accepted_head"]  # Two releases of one version: neither answers.
                    if head:
                        held[name] = self.service.snapshot(head["spec_sha256"], code=False)
                    if not head or head["spec_sha256"] != last["spec_sha256"]:
                        codes = sorted({error["code"] for error in report["errors"] if error["subject"] in (name, last["spec_sha256"])})
                        waiting[name] = f"{last['version']} is not accepted: {', '.join(codes) or 'incomplete'}"
                for name, why in waiting.items():
                    log.warning("specs: %s %s", name, why)
                self.programs, self.waiting, self.report = held, waiting, report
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
        programs = self.open()
        return "; ".join(f"{name}: {self.waiting.get(name, 'there is no such program')}" for name in chosen if name not in programs) or None

    def context(self, name, ids):
        """These objects whole, then what binds them as the framework selects it. `complete` is false when some did not fit."""
        one = self.open()[name]
        page = queries.context(one, ids, budget_bytes=CONTEXT_BYTES)
        bound = [{key: item[key] for key in ("id", "kind", "statement", "links")} | {"title": item["content"].get("title")}
                 for item in page["items"] if item["id"] not in ids]
        return {"program": name, "release": one.spec["release"]["version"], "asked": [queries.lookup(one, number, "full") for number in ids],
                "bound": bound, "complete": page["complete"]}

    def diagram(self, name, view, only=None):
        return diagrams.diagram(self.open()[name].spec, view, only)


def words(view):
    """What an object says: a requirement's sentence, or the words of any other object, and the names of its formal parts."""
    content = view["content"]
    if view.get("statement"):
        return view["statement"], ""
    data = content.get("data") or {name: value for name, value in content.items() if name not in ("id", "title", "name", "status")}
    said = "\n".join(f"- {name.replace('_', ' ')}: {('no', 'yes')[value] if isinstance(value, bool) else value}"
                     for name, value in data.items() if isinstance(value, (str, int)) and value != "")
    return said, ", ".join(name.replace("_", " ") for name, value in data.items() if isinstance(value, (dict, list)) and value)


def drawn(one, view, only=None):
    """A picture of the specification as a Mermaid block, or nothing when it has no such picture."""
    try:
        return f"```mermaid\n{diagrams.diagram(one.spec, view, only)}```"
    except ValueError:
        return ""


def about(one, number):
    """(title, its state, what it says, {relation: the IDs at its other end, or the files that hold it}) of one object."""
    view = queries.lookup(one, number, "full")
    said, formal = words(view)
    data = view["content"].get("data") or {}
    state = [view.get("status"), *(f"{name} {data[name]}" for name in ("priority", "risk") if data.get(name))]
    links = {}
    for link in sorted(view["links"], key=lambda link: (link["direction"] == "in", link["relation"], link["id"])):
        relation = INWARD.get(link["relation"], link["relation"]) if link["direction"] == "in" else link["relation"]
        links.setdefault(relation.replace("_", " "), []).append(link["id"])
    for bound in one.spec.get("bindings", ()):
        if bound.get("node_id") == number and bound.get("path"):
            links.setdefault(bound["kind"].replace("_", " "), []).append(" ".join(f"`{bound[name]}`" for name in ("path", "symbol") if bound.get(name)))
    return (view.get("title") or number, " · ".join(filter(None, state)),
            "\n\n".join(filter(None, [said, f"Its formal part ({formal}) is in the specification file." if formal else ""])), links)


def book(one, waiting=None):
    """[(key, title, Markdown)] of a program: what it is with its pictures, then a page per kind with every object under its ID."""
    project, release, held = one.spec["project"], one.spec["release"], {}
    for number, node in sorted(one.nodes.items()):
        held.setdefault(node["kind"], []).append(number)
    kinds = {kind: numbers for kind in SECTIONS if (numbers := held.get(kind))}
    first = [project["description"], f"Release {release['version']}, specification `{one.digest[:16]}`." + (f" Release {waiting}." if waiting else ""),
             table(("Kind", "How many"), [(SECTIONS[kind], len(numbers)) for kind, numbers in kinds.items()])]
    first += [f"## {name}\n\n{picture}" for view, name in (("map", "Map"), ("states", "States"), ("data", "Data")) if (picture := drawn(one, view))]
    pages = [("overview", "Overview", "\n\n".join(first))]
    for kind, numbers in kinds.items():
        lines = []
        for number in numbers:
            title, state, said, links = about(one, number)
            lines += [f"## {number} {title}", said, f"*{state}*" if state else "", "\n".join(f"- {relation}: {', '.join(ids)}" for relation, ids in links.items())]
        pages.append((kind.lower(), SECTIONS[kind], "\n\n".join(filter(None, lines))))
    return pages


def exact(program, one, number):
    """One object in plain text, for an answer."""
    title, state, said, links = about(one, number)
    return "\n\n".join(filter(None, (
        f"**{program} {number}**: {title}", said, "\n".join(f"- {relation}: {', '.join(ids)}" for relation, ids in links.items()),
        f"{state.capitalize()}. Release {one.spec['release']['version']}, specification `{one.digest[:16]}`.")))

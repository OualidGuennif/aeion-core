"""What the folders hold: the projects with their pages, and the specifications.

A folder of `projects/` is a project. Its documentation is its `knowledge/` folder, as aeion-template lays it out, or else every
Markdown file it holds. Nothing is written here. A project may come from anywhere, so one bad file costs that file alone, and one
bad project that project."""
from dataclasses import dataclass, field
import json
import logging
import os
from pathlib import Path
import posixpath
import re
import stat
import threading
import time
from urllib.parse import unquote, urlsplit

import yaml

from .render import LINE, plain
from .search import SPECS

log = logging.getLogger("aeion-core")
SKIPPED = {"node_modules", "vendor", "dist", "build", "target", "venv", "__pycache__"}
IMAGES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp",
          ".avif": "image/avif", ".svg": "image/svg+xml"}
MAX_PAGE, MAX_IMAGE, MAX_DEPTH = 1_000_000, 10_000_000, 20
MAX_FRONT = 10_000  # Characters of a front matter. A person writes a few hundred.
GONE = 25  # Seconds something is away before it counts as removed. Longer than two looks: a disk can be late, or Git at work.
INDEXES = ("index.md", "readme.md")
LOCKS = ("axiom.lock.json", "spec/axiom.lock.json", "knowledge/spec/axiom.lock.json")
ODD = re.compile(r"[\x00-\x1f\x7f\ud800-\udfff]")  # In a name: not UTF-8, or made to deceive.
FRONT = re.compile(r"---[ \t]*\n(.*?)\n---[ \t]*(?:\n|$)", re.S)


@dataclass(frozen=True)
class Page:
    project: str
    file: str  # Its place in the project's folder.
    title: str
    description: str
    text: str  # Its Markdown, without its front matter and its title.
    whole: str
    kind: str = ""
    status: str = ""
    stale: str = ""

    @property
    def key(self):
        return f"{self.project}/{self.file}"


@dataclass
class Folder:
    """A folder with its pages and its folders, in the order its own index names them."""
    path: str
    title: str
    description: str = ""
    inside: list = field(default_factory=list)


# @req REQ-009
def read(path, limit):
    """The bytes of a regular file. A symbolic link anywhere on the way is refused: a project may come from anywhere."""
    if path.resolve() != path:
        raise OSError(f"{path} is behind a symbolic link")
    with open(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as file:
        if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
            raise OSError(f"{path} is not a file")
        return file.read(limit)


def opens(path):
    try:
        read(path, 1)
        return True
    except OSError:
        return False


def within(key, place):
    """Is this the key of `place`, or of something in it? The place "" holds everything."""
    return not place or key == place or key.startswith(place if place.endswith(":") else f"{place}/")


def listing(project, base):
    """({path in the project: (size, date)} of the pages and images below `base`, {path: its limit} of those that are too large, {each
    folder that cannot be read}). Left out: symbolic links, hidden files, _models to copy, names that are not UTF-8, and what lies
    deeper than any person files a page."""
    found, large, closed = {}, {}, set()

    def refused(error):
        if not isinstance(error, FileNotFoundError):  # Such a one is gone since its parent was listed.
            closed.add(os.path.relpath(error.filename or project / base, project))
            log.warning("%s: a folder cannot be read: %s", project.name, error.strerror)
    for folder, inside, names in os.walk(project / base, onerror=refused):
        below = os.path.relpath(folder, project / base)
        inside[:] = [name for name in inside if not name.startswith(".") and name not in SKIPPED and not ODD.search(name)] if below.count("/") < MAX_DEPTH else []
        for name in names:
            kind = posixpath.splitext(name)[1]
            if name.startswith((".", "_")) or kind != ".md" and kind.lower() not in IMAGES or ODD.search(name):
                continue
            path = os.path.join(folder, name)
            try:
                about = os.lstat(path)
            except OSError:  # Gone since it was listed.
                continue
            if stat.S_ISREG(about.st_mode):
                file, limit = os.path.relpath(path, project), MAX_PAGE if kind == ".md" else MAX_IMAGE
                if about.st_size <= limit:
                    found[file] = (about.st_size, about.st_mtime_ns)
                else:
                    large[file] = limit
    return found, large, closed


def named(file):
    """A title for a file or a folder that gives none: 01_getting-started.md is Getting started."""
    words = re.sub(r"[-_]+", " ", posixpath.splitext(posixpath.basename(file))[0]).strip()
    words = re.sub(r"^\d+ (?=\D)", "", words)
    return words[:1].upper() + words[1:]


class NoAlias(yaml.SafeLoader):
    """YAML where each value is written where it stands: a few lines never stand for many."""

    def compose_node(self, parent, index):
        if self.check_event(yaml.AliasEvent):
            raise yaml.YAMLError("an alias")
        return super().compose_node(parent, index)


def front(text):
    """{field: words} of a front matter. It is anybody's YAML: whatever it breaks, the page stays, and what UTF-8 cannot write is a ?."""
    if len(text) > MAX_FRONT:
        raise ValueError(f"longer than {MAX_FRONT} characters")
    said = yaml.load(text, NoAlias)
    said = said if isinstance(said, dict) else {}
    return {name: str(said[name]).encode("utf-8", "replace").decode() for name in ("title", "description", "type", "status", "stale_after")
            if isinstance(said.get(name), (str, int, float)) or hasattr(said.get(name), "isoformat")}


def parsed(project, file, whole):
    """The page of a Markdown file: its front matter says what it is, and its first heading is its title."""
    said, text = {}, whole.replace("\r\n", "\n").removeprefix("\ufeff")
    if head := FRONT.match(text):
        text = text[head.end():]
        try:
            said = front(head[1])
        except Exception as error:
            log.warning("%s/%s: its front matter cannot be read: %s", project, file, type(error).__name__)
    first, _, rest = text.lstrip("\n").partition("\n")
    title = plain(first[2:LINE].strip().rstrip("#")) if first.startswith("# ") else ""
    return Page(project=project, file=file, whole=whole, text=rest if title else text.lstrip("\n"), title=title or said.get("title", "")[:LINE] or named(file),
                description=said.get("description", ""), kind=said.get("type", ""), status=said.get("status", ""), stale=said.get("stale_after", "")[:10])


def tree(path, title, pages):
    """The folder `path` of these pages {file: page}, in the order its index names things, then by name."""
    first = next((pages[file] for name in INDEXES for file in pages if posixpath.dirname(file) == path and posixpath.basename(file).lower() == name), None)
    above, order = f"{path}/" if path else "", {}
    for at, target in enumerate(re.findall(r"\]\(([^)#\s]{1,500})", first.text)) if first else ():
        to = posixpath.normpath(posixpath.join(path, unquote(target)))
        if to.startswith(above):
            order.setdefault(to.removeprefix(above).split("/")[0], at)
    lines = {}
    for file, page in pages.items():
        if page is not first and file.startswith(above):
            name, _, below = file.removeprefix(above).partition("/")
            if name not in lines:
                own = {one: held for one, held in pages.items() if one.startswith(f"{above}{name}/")} if below else {}
                lines[name] = tree(above + name, named(name), own) if below else page
    inside = [lines[name] for name in sorted(lines, key=lambda name: (order.get(name, len(order)), name))]
    return Folder(path, first.title if first else title, first.description if first else "", [first, *inside] if first else inside)


@dataclass(frozen=True)
class View:
    """One state of the folders."""
    pages: dict  # {"shop/knowledge/refunds.md": Page}
    images: dict  # {"shop/knowledge/till.png": (path, state)}
    projects: dict  # {project: Folder}
    bound: dict  # {project: the program its specification comes from}
    programs: dict
    waiting: dict
    closed: set = field(default_factory=set)  # The keys of what is there and cannot be read now: nothing of it counts as removed.

    def reading(self):
        """The pages, in the order somebody reads them."""
        folders = list(self.projects.values())
        while folders:
            one = folders.pop(0)
            if isinstance(one, Page):
                yield one
            else:
                folders[:0] = one.inside

    def target(self, page, href):
        """(the key of the page or image an address of this page leads to, its anchor), or None when it is not one of them."""
        try:
            parts = urlsplit(href)
        except ValueError:
            return None
        if parts.scheme or parts.netloc or not parts.path:
            return None
        path, base = unquote(parts.path), page.file.split("/")[0]
        for start in ("", base) if path.startswith("/") else (posixpath.dirname(page.file),):
            to = f"{page.project}/{posixpath.normpath(posixpath.join(start, path.lstrip('/')))}"
            for name in (to, f"{to}.md", *(f"{to}/{index}" for index in ("index.md", "README.md", "readme.md"))):
                if name in self.pages or name in self.images:
                    return name, unquote(parts.fragment)
        return None


@dataclass
class Project:
    """What was last read of a project, to read only what changes."""
    state: dict
    bound: str | None
    pages: dict
    images: dict
    folder: Folder
    closed: set
    large: dict


class Library:
    def __init__(self, folders, specs):
        self.folders, self.specs = [Path(folder).resolve() for folder in folders], specs
        self.lock, self.held, self.view, self.documented = threading.Lock(), {}, None, {}

    def roots(self):
        """([(project, its folder)], False when one of the folders that hold them cannot be read)"""
        found, whole = [], True
        for folder in self.folders:
            try:
                found += [(entry.name, entry) for entry in sorted(folder.iterdir())
                          if entry.is_dir() and not entry.is_symlink() and not entry.name.startswith(".") and not ODD.search(entry.name)]
            except OSError as error:
                whole = False
                log.warning("%s cannot be read: %s", folder, error.strerror)
        return found, whole

    def now(self):
        """The view of this moment: the same object as long as nothing changed."""
        with self.lock:
            programs, closed = self.programs()
            held, (found, whole) = {}, self.roots()
            for name, folder in found:
                if name not in held:
                    try:
                        held[name] = self.project(name, folder)
                    except Exception as error:  # This project alone: it stays as it was.
                        log.warning("project %s cannot be read: %s: %s", name, type(error).__name__, str(error)[:200])
                        closed.add(name)
                        if name in self.held:
                            held[name] = self.held[name]
            if not whole:
                held, closed = self.held | held, closed | {""}
            closed |= {f"{name}/{path}" for name, one in held.items() for path in one.closed}
            same = self.view is not None and list(held) == list(self.held) and all(held[name] is self.held[name] for name in held)
            if not (same and programs is self.view.programs and closed == self.view.closed):
                self.held = held
                self.view = View(pages={page.key: page for one in held.values() for page in one.pages.values()},
                                 images={key: image for one in held.values() for key, image in one.images.items()},
                                 projects={name: one.folder for name, one in held.items() if one.pages},
                                 bound={name: one.bound for name, one in held.items() if one.bound}, programs=programs, waiting=dict(self.specs.waiting), closed=closed)
                log.info("%s pages of %s projects, %s specifications", len(self.view.pages), len(self.view.projects), len(programs))
            return self.view

    def last(self):
        """The view that was read last."""
        return self.view or self.now()

    def programs(self):
        """(the programs, {their key when they cannot be read})"""
        try:
            return self.specs.open(), set()
        except Exception as error:
            log.warning("the specifications cannot be read: %s: %s", type(error).__name__, str(error)[:200])
            return self.view.programs if self.view else {}, {SPECS}

    def base(self, name, folder):
        """`knowledge`, or the whole folder of a project that has none. One that was there a moment ago is waited for."""
        if (folder / "knowledge").is_dir() and not (folder / "knowledge").is_symlink():
            self.documented[name] = time.monotonic()
            return "knowledge"
        return "knowledge" if time.monotonic() - self.documented.get(name, float("-inf")) < GONE else ""

    def project(self, name, folder):
        """This project as it is now: the object of last time when nothing changed. What cannot be read now stays as it was."""
        base, last = self.base(name, folder), self.held.get(name)
        (state, large, closed), bound = listing(folder, base), self.program(folder)
        if "." in closed:
            raise PermissionError("its folder is closed")
        for file in large.keys() - (last.large if last else {}).keys():
            log.warning("%s/%s is left out: it is larger than %s bytes", name, file, f"{large[file]:,}")
        if last:
            last.large = large  # Each is said once, also when nothing else changed.
            state |= {file: about for file, about in last.state.items() if any(within(file, place) for place in closed)}
            closed |= {file for file in last.closed if file in state and not opens(folder / file)}
            if (state, bound, closed) == (last.state, last.bound, last.closed):
                return last
        pages, images = {}, {}
        for file, about in state.items():
            if not file.endswith(".md"):
                images[f"{name}/{file}"] = folder / file, about
            elif last and file in last.pages and (file in closed or last.state.get(file) == about and file not in last.closed):
                pages[file] = last.pages[file]
            else:
                try:
                    pages[file] = parsed(name, file, read(folder / file, MAX_PAGE).decode("utf-8", "replace"))
                except Exception as error:  # This page alone: the others are served.
                    log.warning("%s/%s cannot be read: %s: %s", name, file, type(error).__name__, str(error)[:200])
                    if isinstance(error, OSError):  # The next look tries again.
                        closed.add(file)
                        if last and file in last.pages:
                            pages[file] = last.pages[file]
        return Project(state, bound, pages, images, tree(base, name, pages), closed, large)

    def program(self, folder):
        """The program whose specification this project holds: its IDs are the ones its pages name."""
        for name in LOCKS:
            try:
                program = json.loads(read(folder / name, 10_000))["project_id"]
                return program if isinstance(program, str) else None
            except (OSError, ValueError, KeyError, TypeError, RecursionError):
                continue
        return None

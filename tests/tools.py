"""BookStack and Weaviate as Core sees them, in memory: enough of their addresses for the tests. tests/live.py asks the real ones."""
import itertools
import json
import re

import httpx
import numpy

GIT, AMINA = 2, 7  # The account of aeion-core, and somebody who writes in BookStack.


def slug(name):
    return re.sub(r"[^\w]+", "-", name.lower()).strip("-")


class BookStack:
    def __init__(self):
        self.rows = {kind: {} for kind in ("shelves", "books", "chapters", "pages", "image-gallery")}
        self.numbers, self.clock, self.calls, self.failing = itertools.count(1), itertools.count(1), [], None
        self.http = httpx.Client(base_url="http://bookstack/api/", transport=httpx.MockTransport(self.reply))

    def add(self, kind, body, by=AMINA):
        number = next(self.numbers)
        self.rows[kind][number] = {"id": number, "description": "", "tags": [], "created_by": by, "book_id": 0, "chapter_id": 0, "draft": False, "template": False,
                                   "priority": 0, "books": [], "raw_html": "", "html": ""}
        return self.change(kind, number, body, by)

    def change(self, kind, number, body, by=AMINA):
        row = self.rows[kind][number]
        row |= {name: value for name, value in body.items() if name != "books"} | {"updated_by": by, "updated_at": f"t{next(self.clock)}"}
        row["slug"] = slug(row["name"])
        if "html" in body:
            row["raw_html"] = body["html"]
        if kind == "pages" and "chapter_id" in body:
            row["book_id"] = self.rows["chapters"][body["chapter_id"]]["book_id"]
        elif kind == "pages" and "book_id" in body:
            row["chapter_id"] = 0
        if "books" in body:
            row["books"] = [{"id": one} for one in body["books"]]
        return row

    def remove(self, kind, number):
        self.rows[kind].pop(number)
        for below, field in {"books": (("chapters", "book_id"), ("pages", "book_id")), "chapters": (("pages", "chapter_id"),)}.get(kind, ()):
            self.rows[below] = {one: row for one, row in self.rows[below].items() if row[field] != number}

    def reply(self, request):
        kind, _, number = request.url.path.removeprefix("/api/").partition("/")
        if request.method != "GET":
            self.calls.append((request.method, kind))
        if self.failing and self.failing(request):
            return httpx.Response(500)
        if kind == "search":
            types = {"shelves": "bookshelf", "books": "book", "chapters": "chapter", "pages": "page"}
            mine = [{"id": row["id"], "name": row["name"], "type": word} for kind, word in types.items() for row in self.rows[kind].values() if row["created_by"] == GIT]
            return httpx.Response(200, json={"data": mine[:1], "total": len(mine)})
        rows, asked = self.rows[kind], request.url.params
        if number and int(number) not in rows:
            return httpx.Response(404)
        if request.method == "DELETE":
            self.remove(kind, int(number))
            return httpx.Response(204)
        if request.method == "GET":
            start = int(asked.get("offset", 0))
            return httpx.Response(200, json=self.whole(rows[int(number)]) if number else {"data": list(rows.values())[start:start + int(asked["count"])], "total": len(rows)})
        if kind == "image-gallery":
            name = re.search(rb'name="name"\r\n\r\n(.*?)\r\n', request.content)[1].decode()
            return httpx.Response(200, json=self.add(kind, {"name": name, "url": f"http://127.0.0.1:8700/docs/uploads/images/gallery/{slug(name)}.png"}, GIT))
        body = json.loads(request.content)
        row = self.change(kind, int(number), body, GIT) if number else self.add(kind, body, GIT)
        return httpx.Response(200, json=self.whole(row))

    @staticmethod
    def whole(row):
        """One thing alone names its people with their details, where a list gives their numbers."""
        return row | {name: {"id": row[name]} for name in ("created_by", "updated_by")}

    def named(self, kind):
        return {row["name"]: row for row in self.rows[kind].values()}


class Weaviate:
    def __init__(self):
        self.classes, self.rows, self.away, self.refusing = {}, {}, False, None
        self.http = httpx.Client(base_url="http://weaviate/v1/", transport=httpx.MockTransport(self.reply))

    def reply(self, request):
        path, asked, writes = request.url.path.removeprefix("/v1/"), request.url.params, request.method == "POST"
        body = json.loads(request.content) if request.content else None
        if self.away:
            return httpx.Response(503)
        if path == "schema":
            if writes:
                self.classes[body["class"]] = body
            return httpx.Response(200, json={"classes": list(self.classes.values())})
        if path.startswith("schema/"):
            self.classes.pop(path.removeprefix("schema/"))
            return httpx.Response(200)
        if path == "objects":
            held = sorted((one for one in self.rows.values() if one["class"] == asked["class"] and one["id"] > asked.get("after", "")), key=lambda one: one["id"])
            return httpx.Response(200, json={"objects": held[:int(asked["limit"])]})
        if path == "batch/objects" and writes:
            refused = [bool(self.refusing and self.refusing(one)) for one in body["objects"]]  # One by one: the others of the same request are kept.
            self.rows |= {one["id"]: one for one, no in zip(body["objects"], refused) if not no}
            return httpx.Response(200, json=[{"result": {"errors": {"error": [{"message": "refused"}]}} if no else {}} for no in refused])
        if path == "batch/objects":
            source, stamp = (one["valueText"] for one in body["match"]["where"]["operands"])
            self.rows = {name: one for name, one in self.rows.items() if one["properties"]["source"] != source or one["properties"]["stamp"] == stamp}
            return httpx.Response(200, json={})
        if whole := re.search(r"Get\{(\w+)\(limit:\d+,where:", body["query"]):
            near = [(json.loads(source), int(first), int(last)) for source, first, last in
                    re.findall(r'valueText:("(?:[^"\\]|\\.)*")\},\{[^}]*valueInt:(-?\d+)\},\{[^}]*valueInt:(-?\d+)\}', body["query"])]
            return httpx.Response(200, json={"data": {"Get": {whole[1]: [one["properties"] for one in self.rows.values() if one["class"] == whole[1] and any(
                one["properties"]["source"] == source and first <= one["properties"]["part"] <= last for source, first, last in near)]}}})
        found = {}
        if not all(name in self.classes for name in re.findall(r"q\d:(\w+)\(", body["query"])):
            return httpx.Response(422)
        for name, kind, limit, vector in re.findall(r"(q\d):(\w+)\(limit:(\d+).*?vector:(\[[^\]]*\])", body["query"]):
            near, held = numpy.array(json.loads(vector)), [one for one in self.rows.values() if one["class"] == kind]
            found[name] = [one["properties"] for one in sorted(held, key=lambda one: -float(numpy.dot(near, one["vector"])))[:int(limit)]]
        return httpx.Response(200, json={"data": {"Get": found}})

"""One process that joins the three tools: it fills BookStack and Weaviate from the folders, answers the chat, tells the gateway
who may enter, and serves the pages and the specifications to agents."""
import base64
from contextlib import aclosing, asynccontextmanager
import hashlib
import hmac
import json
import logging
import os
from pathlib import Path
import sys
import time
import uuid

from axiom_service.app import create_app
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
import httpx
import jwt
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from .answer import Model, answer
from .bookstack import BookStack, Shelves
from .follow import Follower
from .library import IMAGES, MAX_IMAGE, Library, read
from .search import SPECS, Index, Meaning, SearchFailed
from .signin import Gate, Refused, SignIn, door, message
from .specs import Specs, about, exact

log = logging.getLogger("aeion-core")
HERE = Path(__file__).resolve().parent
STATIC = HERE / "static"
KINDS = {".css": "text/css", ".js": "text/javascript", ".svg": "image/svg+xml", ".woff2": "font/woff2"}
MODEL, PLACES, LONG = "aeion", 4, 20_000
BUSY = "Four questions are being answered. Ask again in a moment."


class Message(BaseModel):
    role: str
    content: str | list[dict] | None = None

    @property
    def text(self):
        parts = self.content if isinstance(self.content, list) else [{"text": self.content or ""}]
        return "\n".join(part["text"] for part in parts if isinstance(part.get("text"), str))[:LONG]


class Chat(BaseModel):
    messages: list[Message] = Field(min_length=1)
    stream: bool = False


def frame(static, mermaid):
    """(HTML, its policy) of the box a diagram is drawn in. Mermaid writes styles of its own, which no page here allows. So it runs
    in a frame without an origin that can load nothing and reach nothing: all it needs is inside, and its scripts are named by hash."""
    script = [text.replace("</script", "<\\/script") for text in (mermaid, (static / "diagram.js").read_text())]
    font = base64.b64encode((static / "fonts/barlow-400.woff2").read_bytes()).decode()
    page = (static / "diagram.html").read_text().replace("/*fonts*/", f"@font-face{{font-family:Barlow;src:url(data:font/woff2;base64,{font})}}")
    allowed = " ".join(f"'sha256-{base64.b64encode(hashlib.sha256(text.encode()).digest()).decode()}'" for text in script)
    return (page.replace("<!--scripts-->", "".join(f"<script>{text}</script>" for text in script)),
            f"default-src 'none'; script-src {allowed}; style-src 'unsafe-inline'; font-src data:; base-uri 'none'; frame-ancestors 'self'; sandbox allow-scripts")


def create(library, index, model, signin, follower, key, mermaid=""):
    specs, answering = library.specs, set()
    registry = create_app(specs.service, allowed_hosts=[*signin.hosts, "core:8700"], allowed_origins=[signin.url])
    drawing, policy = frame(STATIC, mermaid)

    @asynccontextmanager
    async def life(app):
        await run_in_threadpool(index.meaning, ["The first question is as fast as the tenth."])
        async with registry.router.lifespan_context(registry):
            yield
        follower.halted.set()

    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None, lifespan=life)

    def number(name, named=None):
        return follower.addresses and follower.addresses.number()(name, named)

    @app.get("/health")
    def health():
        return {"status": "ready"}

    # -- the door ------------------------------------------------------------------------------------------------

    @app.get("/door")
    def ask_the_door(request: Request):
        return door(signin, request)

    def enter(step, given):
        try:
            return step(given)
        except Refused as why:
            return message(str(why), 403)
        except (httpx.HTTPError, jwt.PyJWTError, ValueError, KeyError) as error:
            log.warning("sign-in: %s: %s", type(error).__name__, error)
            return message("Your sign-in provider gave no usable answer.", 502, ("Try again", "/signin"))

    @app.get("/signin")
    def signin_start(then: str = "/"):
        return RedirectResponse("/", 303) if signin.alone else enter(signin.start, then)

    @app.get("/signin/callback")
    def signin_finish(request: Request):
        return enter(signin.finish, request)

    @app.api_route("/signout", methods=["GET", "POST"])
    def signout(request: Request):
        return enter(signin.leave, request)

    # -- the chat: what Open WebUI asks --------------------------------------------------------------------------

    def ours(request):
        if not hmac.compare_digest(request.headers.get("authorization", "").encode(), f"Bearer {key}".encode()):
            raise HTTPException(401)

    @app.get("/openai/v1/models")
    def models(request: Request):
        ours(request)
        return {"object": "list", "data": [{"id": MODEL, "name": "Æion", "object": "model", "created": 0, "owned_by": MODEL}]}

    def away(error):
        far = follower.loading()
        return f"The pages are still loading, {far} so far. Ask again in a minute." if far else str(error)

    async def said(messages, chat):
        """The answer, as pairs of ("status", words) and ("text", piece)."""
        place = object()
        if len(answering) >= PLACES:
            yield "text", BUSY
            return
        answering.add(place)  # Given back when the reader leaves too.
        try:
            async with aclosing(answer(messages, index, specs, model, number, chat)) as pieces:
                async for pair in pieces:
                    yield pair
            if far := follower.loading():
                yield "text", f"\n\n*The pages are still loading, {far} so far: this answer may miss some.*"
        except SearchFailed as error:
            yield "text", away(error)
        finally:
            answering.discard(place)

    @app.post("/openai/v1/chat/completions")
    async def chat(request: Request, asked: Chat):
        ours(request)
        messages = [{"role": one.role, "content": one.text} for one in asked.messages if one.role in ("user", "assistant")][-20:]
        if not messages or messages[-1]["role"] != "user" or not messages[-1]["content"].strip():
            raise HTTPException(422, "The last message is the question.")
        named = request.headers.get("x-aeion-chat", "")  # The conversation, as compose.yaml has the chat name it.
        base = {"id": f"chatcmpl-{uuid.uuid4().hex}", "created": int(time.time()), "model": MODEL}
        if not asked.stream:
            text = "".join([piece async for kind, piece in said(messages, named) if kind == "text"])
            return base | {"object": "chat.completion", "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}]}

        def line(value):
            return f"data: {json.dumps(value, ensure_ascii=False)}\n\n"

        def part(delta, reason=None):
            return line(base | {"object": "chat.completion.chunk", "choices": [{"index": 0, "delta": delta, "finish_reason": reason}]})

        def status(words, done):
            return line({"event": {"type": "status", "data": {"description": words, "done": done, "hidden": done}}})

        async def lines():
            last = ""
            async with aclosing(said(messages, named)) as pairs:
                async for kind, piece in pairs:
                    if kind == "status":
                        last = piece
                        yield status(piece, False)
                    elif piece:
                        if last:
                            yield status(last, True)
                            last = ""
                        yield part({"content": piece})
            yield part({}, "stop") + "data: [DONE]\n\n"
        return StreamingResponse(lines(), media_type="text/event-stream", headers={"cache-control": "no-store", "x-accel-buffering": "no"})

    # -- the library: what agents read, and what the pages show ----------------------------------------------------

    def absolute(link):
        return signin.url + link if link else None

    def markdown_of(source):
        """The address of this page as Markdown, or None for a page written in BookStack."""
        return f"{signin.url}/library/page/{source}" if source.endswith(".md") else None

    def loading():
        """How far the first loading is, for an agent, while it lasts."""
        return {"loading": far} if (far := follower.loading()) else {}

    @app.get("/library/search")
    def search(q: str, limit: int = 8):
        """What a question names by its ID, then the passages closest to it, best first."""
        q, limit, found = q[:2000], max(1, min(limit, 20)), []
        _, named, _ = specs.named(q.upper())
        for program, ids in named.items():
            for one in ids:
                title, _, text, _ = about(specs.open()[program], one)
                found.append({"title": f"{program} {one} {title}", "heading": "", "text": text, "from": program, "link": absolute(number(one, program)),
                              "page": markdown_of(f"{program}/{one}.md")})
        try:
            closest = index.search(q, limit=limit)
        except SearchFailed as error:
            raise HTTPException(503, away(error)) from error
        first = {one["title"] for one in found}
        for one in closest:
            if one.title not in first:
                source = one.source
                if source.startswith(SPECS):
                    source = f"{one.place if source.endswith('/overview') else '/'.join(one.title.split()[:2])}.md"
                found.append({"title": one.title, "heading": one.heading, "text": one.text, "from": one.place, "link": absolute(one.link), "page": markdown_of(source)})
        return JSONResponse({"results": found[:limit]} | loading(), headers={"cache-control": "no-store"})

    @app.get("/library/list")
    def everything():
        view, addresses = library.last(), follower.addresses
        return {"pages": [{"title": page.title, "description": page.description, "from": page.project, "link": absolute(addresses and addresses.page(path)), "page": markdown_of(path)}
                          for page in view.reading() for path in [page.key]],
                "specifications": [{"program": name, "name": one.spec["project"]["name"], "release": one.spec["release"]["version"], "link": absolute(number(name)),
                                    "page": markdown_of(f"{name}.md")} for name, one in sorted(view.programs.items())],
                "waiting": view.waiting} | loading()

    @app.get("/library/page/{path:path}")
    def page(path: str):
        """A page as its file holds it, `PROGRAM.md` for a specification, or `PROGRAM/ID.md` for one requirement."""
        view = library.last()
        text = view.pages[path].whole if path in view.pages else None
        program, _, one = path.removesuffix(".md").partition("/")
        if text is None and path.endswith(".md") and (held := view.programs.get(program)):
            whole = [f"# {program} {held.spec['project']['name']}", held.spec["project"]["description"], *(exact(program, held, each) for each in sorted(held.nodes))]
            text = "\n\n".join(whole) if not one else exact(program, held, one) if held.holds(one) else None
        if text is None:
            raise HTTPException(404)
        return Response(text, 200, {"cache-control": "no-cache"}, "text/markdown; charset=utf-8")

    @app.get("/library/file/{path:path}")
    def picture(path: str):
        """A picture BookStack does not keep, such as an SVG."""
        kind, images = IMAGES.get(os.path.splitext(path)[1].lower()), library.last().images
        try:
            body = read(images[path][0], MAX_IMAGE) if kind and path in images else None
        except OSError:
            body = None
        if body is None:
            raise HTTPException(404)
        # A picture can be a program too: opened alone, an SVG may draw and nothing else.
        return Response(body, 200, {"cache-control": "no-cache", "content-security-policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox"}, kind)

    files = {file.relative_to(STATIC).as_posix(): file for file in STATIC.rglob("*") if file.suffix in KINDS}

    @app.get("/library/static/{path:path}")
    def static(path: str):
        if path == "diagram.html":
            return Response(drawing, 200, {"cache-control": "no-cache", "content-security-policy": policy}, "text/html; charset=utf-8")
        if path not in files:
            raise HTTPException(404)
        kept = "public, max-age=31536000, immutable" if path.endswith(".woff2") else "no-cache"
        return FileResponse(files[path], headers={"cache-control": kept}, media_type=KINDS[files[path].suffix])

    async def front(scope, receive, send):
        """The registry of aeion-framework answers under /v1/, with its own code."""
        theirs = scope["type"] == "http" and scope["path"].startswith("/v1/")
        await (registry if theirs else app)(scope, receive, send)
    return Gate(front, signin, ["core:8700"])


def main():
    import uvicorn
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)

    def given(name):
        return os.environ.get(name, "").strip()
    try:
        signin = SignIn(given("CORE_URL") or "http://127.0.0.1:8700", given("CORE_TOKEN"), given("CORE_ADMIN"), given("OIDC_ISSUER"), given("OIDC_CLIENT_ID"),
                        given("OIDC_CLIENT_SECRET"), given("OIDC_GROUP"), given("ACCESS_ISSUER"), given("ACCESS_AUDIENCE"), given("CORE_HOSTS"))
    except ValueError as error:
        sys.exit(f"aeion-core does not start. {error}.")
    root = HERE.parent
    library = Library(["/projects", root / "own"], Specs("/specs"))
    index = Index("http://weaviate.aeion-core:8080", given("WEAVIATE_KEY"), Meaning(root / "model"))
    follower = Follower(library, Shelves(BookStack("http://bookstack.aeion-core", given("BOOKSTACK_TOKEN_ID"), given("BOOKSTACK_TOKEN_SECRET"))), index)
    model = Model(given("MODEL_URL"), given("MODEL_NAME"), given("MODEL_KEY"), given("MODEL_EFFORT"))
    follower.start()
    # No access log: an address can hold a question.
    uvicorn.run(create(library, index, model, signin, follower, given("DOCS_KEY"), (root / "mermaid.js").read_text()), host="0.0.0.0", port=8700, access_log=False,
                server_header=False, timeout_graceful_shutdown=5)


if __name__ == "__main__":
    main()

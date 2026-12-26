"""The one process between the pages, the specifications and the chat: it keeps the index right and answers over HTTP. Open
WebUI sees it as a model."""
from contextlib import asynccontextmanager
import hmac
import json
import logging
import os
import threading
import time
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from . import index as pages
from .answer import Model, answer
from .specs import Specs

MODEL = "aeion-docs"


class Message(BaseModel):
    role: Literal["system", "user", "assistant"]
    content: str = Field(max_length=20_000)


class Chat(BaseModel):
    messages: list[Message] = Field(min_length=1, max_length=200)
    stream: bool = False


def create(index, specs, model, key, hook, every=300):
    stop, slots = threading.Event(), threading.BoundedSemaphore(4)

    @asynccontextmanager
    async def life(app):
        follower = threading.Thread(target=index.follow, args=(every, stop), daemon=True)
        follower.start()
        yield
        stop.set()
        index.wake.set()
        follower.join(30)

    def trusted(given: HTTPAuthorizationCredentials = Depends(HTTPBearer())):
        if not hmac.compare_digest(given.credentials.encode(), key.encode()):
            raise HTTPException(401, "unknown key")

    app = FastAPI(title="aeion-docs", version="0.1.0", lifespan=life, description="Answers from the pages and the specifications, with their sources.")
    guarded = [Depends(trusted)]

    @app.get("/health", operation_id="health")
    def health():
        return {"status": "ready" if index.last else "starting", "index": index.last}

    @app.post("/hooks/bookstack/{secret}", status_code=202, include_in_schema=False)
    async def bookstack_hook(secret: str, request: Request):
        # BookStack signs nothing, so the secret is in the address and the body is a hint: the page is read from BookStack.
        if not hmac.compare_digest(secret.encode(), hook.encode()):
            raise HTTPException(404)
        try:
            number = (await request.json())["related_item"]["id"]
        except (ValueError, KeyError, TypeError):
            number = None
        index.hint(number if type(number) is int else None)
        return {"status": "accepted"}

    @app.get("/search", dependencies=guarded, operation_id="search_pages")
    def search(q: str, limit: int = 8):
        """The passages of the project's pages closest to a question, with their links."""
        try:
            return {"passages": index.search(q[:2000], max(1, min(limit, 20)))}
        except pages.SearchFailed as error:
            raise HTTPException(503, str(error))

    @app.get("/v1/models", dependencies=guarded, operation_id="list_models")
    def models():
        return {"object": "list", "data": [{"id": MODEL, "object": "model", "created": 0, "owned_by": MODEL}]}

    @app.post("/v1/chat/completions", dependencies=guarded, operation_id="chat")
    def chat(body: Chat):
        """An answer with its sources, in the form of an OpenAI chat model."""
        asked = [m.model_dump() for m in body.messages if m.role != "system"]
        if not asked or asked[-1]["role"] != "user":
            raise HTTPException(422, "the last message is the question")
        if not slots.acquire(blocking=False):
            raise HTTPException(429, "four questions are being answered; try again")
        try:
            text = answer(asked, index, specs, model)
        finally:
            slots.release()
        about = {"id": f"chat-{time.time_ns()}", "created": int(time.time()), "model": MODEL}
        if not body.stream:
            return about | {"object": "chat.completion", "choices": [
                {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": text}}]}

        def events():
            for delta, end in (({"role": "assistant", "content": text}, None), ({}, "stop")):
                part = about | {"object": "chat.completion.chunk", "choices": [{"index": 0, "delta": delta, "finish_reason": end}]}
                yield f"data: {json.dumps(part, ensure_ascii=False)}\n\n"
            yield "data: [DONE]\n\n"
        return StreamingResponse(events(), media_type="text/event-stream")
    return app


def main():
    import uvicorn
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    env = os.environ
    client = pages.connect("weaviate", env["WEAVIATE_KEY"])
    try:
        bookstack = pages.BookStack("http://bookstack", env["DOCS_URL"], env["BOOKSTACK_TOKEN_ID"], env["BOOKSTACK_TOKEN_SECRET"])
        specs = Specs("/specs")
        model = Model(env.get("MODEL_URL", ""), env.get("MODEL_NAME", ""), env.get("MODEL_KEY", ""), env.get("MODEL_EFFORT", ""))
        # No access log: the address of the hook holds its secret.
        uvicorn.run(create(pages.Index(bookstack, client, specs), specs, model, env["DOCS_KEY"], env["HOOK_SECRET"]),
                    host="0.0.0.0", port=8790, access_log=False)
    finally:
        client.close()


if __name__ == "__main__":
    main()

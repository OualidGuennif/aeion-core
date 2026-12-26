"""One page lives and dies in the running stack, and the chat follows. It uses the account of the index, and removes what it wrote.

    docker compose exec -T docs python - < docs/tests/live.py"""
import os
import time

import httpx

env = os.environ
bookstack = httpx.Client(base_url="http://bookstack/api/", timeout=30, headers={
    "Authorization": f"Token {env['BOOKSTACK_TOKEN_ID']}:{env['BOOKSTACK_TOKEN_SECRET']}"})
docs = httpx.Client(base_url="http://127.0.0.1:8790", timeout=200, headers={"Authorization": f"Bearer {env['DOCS_KEY']}"})


def until(what, right):
    """The webhook alone has to bring the change: the next full pass comes after five minutes."""
    start = time.monotonic()
    while time.monotonic() - start < 60:
        answer = docs.get("/search", params={"q": "zanzibar lighthouse keeper", "limit": 3})
        if answer.status_code == 200 and right(" ".join(item["text"] for item in answer.json()["passages"])):
            print(f"{what}: {time.monotonic() - start:.1f} s")
            return
        time.sleep(0.5)
    raise SystemExit(f"{what}: not in the search after 60 s")


until("specifications are readable", lambda text: text)
chat = docs.post("/v1/chat/completions", json={"messages": [{"role": "user", "content": "PROJECT-001 REQ-004"}]}).raise_for_status().json()
assert "deny the request" in chat["choices"][0]["message"]["content"]
print("an exact requirement is answered")
book = bookstack.post("books", json={"name": "Lifecycle test"}).raise_for_status().json()["id"]
try:
    page = bookstack.post("pages", json={"book_id": book, "name": "Lamp", "markdown": "The Zanzibar lighthouse keeper is Amina."}).raise_for_status().json()["id"]
    until("a new page is found", lambda text: "Amina" in text)
    bookstack.put(f"pages/{page}", json={"markdown": "The Zanzibar lighthouse keeper is Bakari."}).raise_for_status()
    until("a changed page is found", lambda text: "Bakari" in text and "Amina" not in text)
finally:
    for page in bookstack.get("pages", params={"filter[book_id]": book}).json()["data"]:
        bookstack.delete(f"pages/{page['id']}").raise_for_status()
    gone = bookstack.delete(f"books/{book}")
until("a deleted page is gone", lambda text: "Bakari" not in text)
print("the test book is", "removed" if gone.is_success else f"left empty ({gone.status_code})")

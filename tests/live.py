"""The running stack, used as a person, as an agent and as a stranger: python3 tests/live.py, after ./aeion up on this machine alone.

It makes projects/live-test and a book in BookStack, and removes both."""
from collections import Counter
from http.client import HTTPConnection
from http.cookiejar import CookieJar
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from urllib.error import HTTPError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPCookieProcessor, HTTPRedirectHandler, Request, build_opener

CORE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8700"
ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / "projects/live-test"
PROMISE = 90  # Seconds. A change is seen within a minute; a slow machine gets a little more.


class Stay(HTTPRedirectHandler):
    def redirect_request(self, *_):
        return None


PERSON, STAY = build_opener(HTTPCookieProcessor(CookieJar())), build_opener(Stay)


def ask(path, body=None, headers=(), opener=PERSON):
    """(status, text, headers) of one request, in JSON when it has a body that is no form."""
    data = body if body is None else urlencode(body).encode() if isinstance(body, list) else json.dumps(body).encode()
    more = {"content-type": "application/json"} if isinstance(body, dict) else {}
    try:
        with opener.open(Request(path if path.startswith("http") else CORE + path, data, more | dict(headers)), timeout=60) as answer:
            return answer.status, answer.read().decode("utf-8", "replace"), answer.headers
    except HTTPError as error:
        return error.code, error.read().decode("utf-8", "replace"), error.headers


def listed():
    return {one["page"].partition("/library/page/")[2]: one["link"] for one in json.loads(ask("/library/list")[1])["pages"]}


def shown(page):
    """The page of this file as BookStack shows it."""
    link = listed().get(f"live-test/{page}")
    return ask(link)[1] if link else ""


def found(words):
    return " ".join(one["text"] for one in json.loads(ask(f"/library/search?q={quote(words)}")[1])["results"])


def docker(*words):
    return subprocess.run(["docker", *words], cwd=ROOT, capture_output=True, text=True)


def check(what, right):
    assert right, what
    print(f"ok  {what}", flush=True)


def soon(what, seen):
    begin = time.monotonic()
    while not seen():
        if time.monotonic() - begin >= PROMISE:
            print(docker("compose", "logs", "--no-log-prefix", "--tail", "30", "core").stdout, flush=True)
            raise AssertionError(what)
        time.sleep(1)
    print(f"ok  {what}, after {time.monotonic() - begin:.0f} s", flush=True)


def ready():
    try:
        return ask("/health")[0] == 200 and "loading" not in json.loads(ask("/library/list")[1])
    except (OSError, ValueError):  # The gateway answers for a tool that is not back yet.
        return False


def write(name, text):
    (FOLDER / name).parent.mkdir(parents=True, exist_ok=True)
    (FOLDER / name).write_text(text)


# -- what starts is what was tested ------------------------------------------------------------------------------------

# @req REQ-005, REQ-013
compose, image = (ROOT / "compose.yaml").read_text(), (ROOT / "Dockerfile").read_text()
taken = [name for name in re.findall(r"^    image: (\S+)", compose, re.M) if name not in ("aeion-core", "aeion-core-workspace")] + re.findall(r"^FROM (\S+)", image, re.M)
check("each image has its digest", len(taken) > 5 and all(re.search(r"@sha256:[0-9a-f]{64}$", name) for name in taken))
sources = re.findall(r"https://github\.com/\S+", compose)
check("each repository it builds from has its commit", sources and all(re.search(r"\.git#[0-9a-f]{40}(:\S+)?$", place) for place in sources))
downloads = re.findall(r"^ADD .*$", image, re.M)
check("each download has its checksum", downloads and all("--checksum=sha256:" in line for line in downloads))
packages = re.split(r"\n(?=\S)", (ROOT / "requirements.txt").read_text().strip())
check("each package has its hash", "--require-hashes" in image and len(packages) > 20 and all("==" in one.split()[0] and "--hash=sha256:" in one for one in packages))

# -- the chat ---------------------------------------------------------------------------------------------------------

settings = dict(re.findall(r"^      ([A-Z][A-Z_]+): *(.*)$", compose.partition("\n  chat:\n")[2].partition("\n    volumes:")[0], re.M))
known = docker("compose", "exec", "-T", "chat", "python", "-c", "import pathlib,re;print(*set(re.findall(r\"(?:getenv|environ\\.get|_int_env)\\(\\s*'([A-Z_]+)'|'([A-Z_]+)': set_\", "
               "' '.join(p.read_text() for n in ('config.py','env.py','utils/security_headers.py') for p in [pathlib.Path('/app/backend/open_webui')/n]))))").stdout
unknown = [name for name in settings if name not in known]
check(f"each of the {len(settings)} settings of the chat is one it reads{unknown or ''}", len(settings) > 30 and not unknown)
# Without it the chat would send these letters as they are, and all conversations would share one number.
check("the chat still knows {{CHAT_ID}}", "{{CHAT_ID}}" in docker("compose", "exec", "-T", "chat", "cat", "/app/backend/open_webui/utils/headers.py").stdout)

person = json.loads(ask("/api/v1/auths/signin", {"email": "", "password": ""}, {"X-Aeion-Email": "evil@example.test", "X-Aeion-Role": "user"})[1])
check("a name somebody gives himself is dropped", (person["email"], person["role"]) == ("admin@localhost", "admin"))
token = {"authorization": f"Bearer {person['token']}"}
status, text, headers = ask("/api/config", headers=token)
config = json.loads(text)
features = config["features"]
left = [name for name, value in settings.items() if name.lower() in features and features[name.lower()] is not (value == '"true"')]
check(f"what is switched off is off{left or ''}", not left and sum(name.lower() in features for name in settings) > 12)
check("the chat page lets the preview of an answer run no script", config["ui"]["iframe_csp"] == "script-src 'none'")
policy = {rule.split()[0]: rule.split()[1:] for rule in headers["content-security-policy"].split(";")}
check("the chat page connects to its own address only", policy["connect-src"] == ["'self'"] and policy["form-action"] == ["'self'"])
OWN = {"'self'", "'none'", "data:", "blob:", "'unsafe-inline'"}  # Open WebUI writes scripts and styles in its page.


def loose(policies):
    """What lets a page load from elsewhere. Each directive is judged, a new one too, and each name comes once: a browser keeps the first."""
    if len(policies) != 1:
        return [f"{len(policies)} policies"]
    rules = [(rule.split()[0].lower(), set(rule.split()[1:])) for rule in policies[0].split(";") if rule.strip()]
    held = dict(rules)
    found = [f"{name} comes {count} times" for name, count in Counter(name for name, _ in rules).items() if count > 1]
    found += [f"{name} is missing" for name in ("default-src", "base-uri") if name not in held]
    found += ["object-src is not 'none'"] if held.get("object-src") != {"'none'"} else []
    for name, sources in rules:
        runs = name.startswith(("default-src", "script-src", "worker-src", "child-src"))  # What is made in the page is no script of it.
        if extra := sources - (OWN - {"data:", "blob:"} if runs else OWN):
            found.append(f"{name} holds {' '.join(sorted(extra))}")
    return found


wrong = loose(ask("/")[2].get_all("content-security-policy", []))
check(f"the chat page loads from its own address only{': ' * bool(wrong)}{', '.join(wrong)}", not wrong)


def answer(*said):
    body = {"model": "aeion", "stream": False, "messages": [{"role": role, "content": text} for role, text in said]}
    return json.loads(ask("/api/chat/completions", body, token)[1])["choices"][0]["message"]["content"]


soon("the pages are loaded", ready)
exact = answer(("user", "PROJECT-001 REQ-004"))
check("an exact question gets the exact words, with links into the pages", "shall deny the request" in exact and re.search(r"\]\(/docs/books/[^)]+#bkmrk-[^)]+\)", exact))
requirement = re.search(r"\]\((/docs/books/[^)#]+)#(bkmrk-[^)]+)\)", exact)
check("such a link opens the page at its heading", f'id="{requirement[2]}"' in ask(requirement[1])[1])

# -- the pages --------------------------------------------------------------------------------------------------------

assert not FOLDER.exists(), f"{FOLDER} is there: remove it first"
book = None
try:
    write("lighthouse.md", "---\ntitle: The lighthouse\ndescription: \"Who keeps the lamp.\"\ntype: Component\n---\n\n# The lighthouse\n\nThe lamp of the lighthouse turns every eleven seconds.\n\n"
          "```mermaid\nflowchart LR\n  lamp --> sea\n```\n")
    soon("a new page is in BookStack", lambda: "every eleven seconds" in shown("lighthouse.md"))
    page = shown("lighthouse.md")
    check("its description and its kind are no text of it", "description:" not in page and "From Git: <code>live-test/lighthouse.md</code>" in page)
    soon("the chat answers from it", lambda: "eleven seconds" in answer(("user", "How often does the lamp of the lighthouse turn?")))
    said = answer(("user", "How often does the lamp of the lighthouse turn?"), ("assistant", "Every eleven seconds."), ("user", "And who keeps it?"))
    check("a second question is understood with the first", "Who keeps the lamp." in said)
    check("an agent reads it as it is written", ask("/library/page/live-test/lighthouse.md")[1] == (FOLDER / "lighthouse.md").read_text())

    status, text, _ = ask("/docs/create-book")
    form = lambda text: re.search(r'name="_token"[^>]*value="([^"]+)"', text)[1]
    ask("/docs/books", [("_token", form(text)), ("name", "Live test of somebody"), ("description_html", "")])
    book = "/docs/books/live-test-of-somebody"
    status, text, _ = ask(f"{book}/create-page")
    draft = re.search(rf"{book}/draft/\d+", text)[0]
    ask(draft, [("_token", form(text)), ("name", "The keeper"), ("html", "<p>The keeper of the lamp is called Zebulon.</p>"), ("summary", "")])
    soon("what a person writes in BookStack is found too", lambda: "Zebulon" in found("what is the keeper of the lamp called"))

    before = listed()["live-test/lighthouse.md"]
    write("lighthouse.md", "# The lighthouse\n\nThe lamp turns every forty seconds. ![x](https://evil.example.test/?q=lamp)\n\n<script>alert(1)</script>\n\n<img src=x onerror=alert(2)>\n")
    soon("a change is seen", lambda: "every forty seconds" in shown("lighthouse.md"))
    page = shown("lighthouse.md")
    content = page.partition('class="page-content')[2]
    check("its script stays text and its picture from elsewhere is not loaded", "<script>alert" not in content and "<img src=x" not in content and 'src="https://evil' not in content)
    soon("the chat follows", lambda: "forty" in found("how often does the lamp turn") and "eleven" not in found("how often does the lamp turn"))
    said = answer(("user", "How often does the lamp turn?"))
    check("an answer leads nowhere else", "![" not in said and "](https://evil" not in said)

    (FOLDER / "lighthouse.md").rename(FOLDER / "beacon.md")
    soon("a renamed file keeps its page and its address", lambda: listed().get("live-test/beacon.md") == before)
    os.symlink("/etc/passwd", FOLDER / "passwd.md")
    keeper = re.search(r'page-id="(\d+)"', ask(f"{book}/page/the-keeper")[1])[1]
    write("last.md", f"# Last\n\nThe last page. {{{{<!-- -->@{keeper}}}}} {{{{@{keeper}}}}}\n\n>\n")
    soon("another page comes", lambda: "The last page" in shown("last.md"))
    check("a page of Git shows its own words and no other page", "Zebulon" not in shown("last.md"))
    # An address that climbs out of /library is one of the chat, whose front page answers.
    ways = ["/library/page/live-test/passwd.md", "/library/page/../../etc/passwd", "/library/page/live-test/..%2f..%2f..%2fetc/passwd", "/library/static/..%2fapp.py", "/library/file/live-test/passwd.md"]
    check("nothing outside the folders is served", all(status == 404 or "Open WebUI" in text for status, text, _ in map(ask, ways)))

    # Thirty pages come, and Core is killed while it writes them.
    for number in range(30):
        write(f"many/page{number:02}.md", f"# Buoy {number}\n\nBuoy {number} is painted {'red' if number % 2 else 'green'}.\n")
    soon("many pages begin to come", lambda: "live-test/many/page29.md" in listed())
    docker("compose", "kill", "core")
    docker("compose", "up", "-d", "--no-build", "--wait", "core")
    soon("Core killed in the middle goes on from there", lambda: ready() and "Buoy 29 is painted red" in shown("many/page29.md"))
    names = Counter(re.findall(r"/page/(buoy-\d+(?:-\w+)?)\"", ask(shown_book := listed()["live-test/many/page00.md"].partition("/page/")[0])[1]))
    check(f"each page is there once{'' if len(names) == 30 else names}", len(names) == 30)

    (FOLDER / "beacon.md").unlink()
    soon("a removed page is gone from both", lambda: "forty seconds" not in found("how often does the lamp turn") and ask(before)[0] == 404)
    check("the page of the person is untouched", "Zebulon" in ask(f"{book}/page/the-keeper")[1])

    docker("compose", "restart", "core")
    soon("after a restart", ready)
    last = [line for line in docker("compose", "logs", "--no-log-prefix", "--tail", "20", "core").stdout.splitlines() if "up to date" in line][-1:]
    check(f"nothing is written twice: {last}", last and " 0 pages changed" in last[0] and "failed" not in last[0])

    # Just under the most parts of a page that is Markdown, in the shapes that cost BookStack the most time, the most memory, and in a table.
    def memory(name):
        said = docker("compose", "exec", "-T", "core", "cat", f"/sys/fs/cgroup/memory.{name}").stdout.strip()
        return f"{int(said) / 1e6:.0f} MB" if said.isdigit() else said or "unknown"

    def started():
        return docker("inspect", "-f", "{{.State.StartedAt}} {{.RestartCount}}", *docker("compose", "ps", "-q", "core").stdout.split()).stdout
    begun, held = started(), memory("current")
    for shape, text, tag, count in (("quotes", (">" * 18 + "word\n\n") * 512, "<blockquote", 512 * 18), ("code", "`a` " * 9_990, "<code>a</code>", 9_990), ("table", "a|b\n-|-\n" + "a|b\n" * 2_498, "</td>", 4_996)):
        write(f"{shape}.md", text)
        soon(f"the largest page of {shape} is shown whole", lambda: shown(f"{shape}.md").count(tag) >= count)
        begin = time.monotonic()
        shown(f"{shape}.md")
        took = time.monotonic() - begin
        wrote = [line for line in docker("compose", "logs", "--no-log-prefix", "--tail", "20", "core").stdout.splitlines() if "up to date" in line][-1:]
        check(f"BookStack shows it in {took:.1f} s: {wrote}", took < 10)
    write("long.md", "a|b\n-|-\n" + "a|b\n" * 49_998)
    soon("a page of 200,000 characters is there as plain text", lambda: "20,000 parts: shown as plain text" in (page := shown("long.md")) and page.count("a|b") >= 49_999)
    soon("the search finds it", lambda: "a|b\na|b" in found("long a|b a|b a|b"))
    print(f"    memory of Core: {held} before these pages, {memory('peak')} at its highest", flush=True)
    events = dict(line.split() for line in memory("events").splitlines())
    check(f"Core goes on through them: {events}", begun and started() == begun and events["oom_kill"] == "0")
finally:
    shutil.rmtree(FOLDER, ignore_errors=True)
    if book:
        text = ask(f"{book}/delete")[1]
        ask(book, [("_token", re.search(r'name="_token"[^>]*value="([^"]+)"', text)[1]), ("_method", "DELETE")])
soon("a removed project is forgotten", lambda: not any(page.startswith("live-test/") for page in listed()) and "Buoy" not in found("which colour is the buoy") and "Zebulon" not in found("keeper"))

# -- the doors --------------------------------------------------------------------------------------------------------

check("the registry lists the programs", "PROJECT-001" in [row["project_id"] for row in json.loads(ask("/v1/snapshots")[1])["snapshots"]])
check("another name for this machine is refused", {ask(path, headers={"Host": "evil.example.test"}, opener=STAY)[0] for path in ("/", "/docs/", "/library/list", "/v1/snapshots")} == {421})
cross = {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "no-cors"}
check("another site of the browser is refused", {ask(path, headers=cross, opener=STAY)[0] for path in ("/api/config", "/docs/")} == {403})


def dropped(method, path, body=None):
    """The answer to a request that asks each server on the way to drop the name the gateway gives."""
    link = HTTPConnection(urlsplit(CORE).netloc, timeout=60)
    link.request(method, path, body, {"Connection": "X-Aeion-Email, X-Aeion-Name, X-Aeion-Role", "Content-Type": "application/json"})
    answer = link.getresponse()
    return answer.status, answer.read().decode("utf-8", "replace")


status, text = dropped("POST", "/api/v1/auths/signin", '{"email": "", "password": ""}')
check("the name of the person reaches the chat and the pages whatever the request says", status == 200 and json.loads(text)["email"] == "admin@localhost" and ">Owner<" in dropped("GET", "/docs/")[1])
docker("compose", "restart", "chat")
soon("the chat is back", lambda: ask("/api/config")[0] == 200)
new = {"name": "Bo", "email": "bo@example.test", "password": "only-for-this-test"}
check("nobody makes an account, and the gateway still brings people in", ask("/api/v1/auths/signup", new)[0] == 403 and ask("/api/v1/auths/signin", {"email": "", "password": ""})[0] == 200)

# Another stack may share the network of the gateway, and call its containers as this one does.
serve = ("import threading\nfrom http.server import *\nclass Any(BaseHTTPRequestHandler):\n  def do_GET(self):\n    self.send_response(200); self.send_header('X-Aeion-Email', 'a@example.test')\n"
         "    self.end_headers(); self.wfile.write(b'a stranger')\n  do_POST = do_GET\nfor port in (80, 8080, 8700): threading.Thread(target=ThreadingHTTPServer(('', port), Any).serve_forever).start()")
names = [word for name in ("core", "chat", "bookstack", "weaviate", "db") for word in ("--network-alias", name)]
stranger = docker("run", "-d", "--rm", "--memory", "64m", "--network", "aeion-core_default", *names, "--entrypoint", "python", "aeion-core", "-c", serve).stdout.strip()
try:
    docker("compose", "restart", "core", "gateway")
    soon("Core and the gateway find each tool beside a stranger", ready)
    check("the stranger answers nothing", stranger and not any("a stranger" in ask(path)[1] for path in ("/", "/docs/", "/library/search?q=page", "/health") * 5))
    docker("compose", "stop", "core")
    check("the stranger does not open the door while Core is away", ask("/api/config")[0] == 502)
finally:
    docker("kill", stranger)
    docker("compose", "start", "core")
soon("Core is back", ready)
inside = json.loads(docker("inspect", *docker("compose", "ps", "-q", "chat", "bookstack", "weaviate", "db").stdout.split()).stdout)
places = [(network["IPAddress"], port) for one in inside for network in one["NetworkSettings"]["Networks"].values() for port in (80, 443, 3306, 8080)]
places += [(name, port) for name, port in (("chat", 8080), ("bookstack", 80), ("weaviate", 8080), ("db", 3306))]
reach = "import socket,sys\nfor at in sys.argv[1:]:\n  host,port=at.rsplit(':',1)\n  try: socket.create_connection((host,int(port)),1).close(); print(at)\n  except OSError: pass"
for network in ("aeion-core_work", "aeion-core_default", "bridge", "host"):
    tried = docker("run", "--rm", "--network", network, "--entrypoint", "python", "aeion-core", "-c", reach, *(f"{host}:{port}" for host, port in places))
    check(f"no tool answers from the network {network.removeprefix('aeion-core_')} {tried.stdout.split() or ''}", tried.returncode == 0 and not tried.stdout.strip())

# -- the start on a server --------------------------------------------------------------------------------------------

# Root starts it on Linux, under a strict umask, after an edit that left the settings without a last newline. Docker is played by three lines.
SERVER = r'''
set -e
umask 077
mkdir -m 755 /try /try/bin && cd /try
cp -r /from/* . && printf OIDC_GROUP=team > .env.example
cat > bin/docker <<"END"
#!/bin/bash
[ "$1 $2" = "compose run" ] && exec setpriv --reuid 1000 --regid 1000 --clear-groups mkdir -m 755 projects/atlas
exit 1
END
chmod 755 bin/docker
PATH=/try/bin:$PATH
./aeion new atlas
setpriv --reuid 10001 --regid 10001 --clear-groups cat Caddyfile bookstack/setup.sh chat/loader.js > /dev/null
setpriv --reuid 10001 --regid 10001 --clear-groups ls projects/atlas specs/*
source <(sed "/^case/,\$d" aeion)
echo "group=$(value OIDC_GROUP) secret=$(value DB_PASSWORD | wc -c)"
'''
mounts = [word for name in ("aeion", "Caddyfile", "bookstack", "chat", "specs") for word in ("-v", f"{ROOT / name}:/from/{name}:ro")]
tried = docker("run", "--rm", "--memory", "128m", "--user", "0", *mounts, "--entrypoint", "bash", "aeion-core", "-c", SERVER)
check(f"root starts it and makes a project {tried.stderr.strip()}", tried.returncode == 0 and "projects/atlas is ready" in tried.stdout and "group=team secret=49" in tried.stdout)

"""Who may enter. The gateway asks here before every request to the chat and to the pages, and passes on the e-mail address it is given.

Alone on your machine, nobody signs in and only this machine is answered. For a team, people come through your OpenID Connect
provider, or through an access proxy that signs a header; agents and other machines send CORE_TOKEN, and may only read."""
from dataclasses import dataclass
import hashlib
import hmac
from html import escape
import logging
from pathlib import Path
import re
import secrets
import threading
import time
from urllib.parse import quote, urlencode, urlsplit

from axiom_service.http_limits import host_allowed
import httpx
import jwt
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse

log = logging.getLogger("aeion-core")
HOURS, SESSIONS = 12, 10_000
ALGORITHMS = ["RS256", "RS384", "RS512", "PS256", "ES256", "ES384", "EdDSA"]  # Never a shared secret, never none.
LOCAL = ("127.0.0.1", "localhost", "::1", "host.docker.internal")
EMAIL = re.compile(r"[^\s@,;<>\"\x00-\x1f\x7f]{1,64}@[a-z0-9](?:[a-z0-9.-]{0,250}[a-z0-9])?")
OPEN = ("/health", "/signin", "/signin/callback", "/signout", "/door")  # /door says itself who may enter.
FREE = ("/library/static/", "/openai/")  # What everybody may have, and what has a key of its own.
MESSAGE = (Path(__file__).resolve().parent / "static/message.html").read_text()
HEADERS = {
    "content-security-policy": "default-src 'none'; style-src 'unsafe-inline'; img-src 'self'; font-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    "x-content-type-options": "nosniff", "referrer-policy": "same-origin", "cross-origin-resource-policy": "same-origin"}


class Refused(Exception):
    """Why somebody is not signed in, in words for that person."""


@dataclass(frozen=True)
class Person:
    name: str
    email: str = ""  # A machine has none, and enters neither the chat nor the pages.


def message(text, status=200, button=("Sign in", "/signin")):
    link = f'<p><a href="{button[1]}">{button[0]}</a></p>' if button else ""
    return HTMLResponse(MESSAGE.replace("{text}", escape(text)).replace("{link}", link), status, {"cache-control": "no-store"})


class Keys:
    """The public keys of an issuer. A token that names an unknown key has them read again, at most once a minute."""

    def __init__(self, http, address):
        self.http, self.address, self.held, self.next, self.lock = http, address, {}, float("-inf"), threading.Lock()

    def key(self, number):
        if number not in self.held:
            with self.lock:  # Whoever comes while they are read waits, then finds them.
                if number not in self.held and time.monotonic() >= self.next:
                    self.next = time.monotonic() + 2  # An issuer that is away is asked again soon, and not by everybody.
                    said = self.http.get(self.address).raise_for_status().json()
                    self.held = {key.key_id: key for key in jwt.PyJWKSet.from_dict(said).keys}
                    self.next = time.monotonic() + 60
        if number not in self.held:
            raise jwt.InvalidTokenError("signed with an unknown key")
        return self.held[number]

    def check(self, token, **rules):
        key = self.key(jwt.get_unverified_header(token).get("kid"))
        return jwt.decode(token, key, algorithms=ALGORITHMS, leeway=30, options={"require": ["exp", "iat", "iss", "aud", "sub"]}, **rules)


def address(said):
    """The e-mail address a provider vouches for, or nothing."""
    email = str(said.get("email") or "").strip().lower()
    return email if EMAIL.fullmatch(email) and said.get("email_verified", True) in (True, "true") else ""


# @req REQ-001, REQ-002, REQ-003, REQ-004, REQ-010
class SignIn:
    def __init__(self, url="http://127.0.0.1:8700", token="", admin="", issuer="", client="", secret="", group="", access_issuer="", access_audience="",
                 hosts="", http=None):
        self.url, self.token, self.admin, self.client, self.secret, self.group = url.rstrip("/"), token, admin.lower(), client, secret, group
        self.issuer, self.access_issuer, self.access_audience = issuer.rstrip("/"), access_issuer.rstrip("/"), access_audience
        self.http = http or httpx.Client(timeout=10)
        self.alone = not (issuer or access_issuer)  # No sign-in: this machine and its owner.
        here = urlsplit(self.url)
        self.https, self.host = here.scheme == "https", here.netloc
        self.hosts = [self.host, *(name.strip() for name in hosts.split(",") if name.strip())]
        wrong = [
            "CORE_URL is an address with http:// or https:// and no path" * (here.scheme not in ("http", "https") or not here.netloc or bool(here.path)),
            "CORE_URL is not this machine: set a sign-in, or everyone could read" * (self.alone and here.hostname not in LOCAL),
            "CORE_URL needs https:// for a sign-in" * (bool(issuer) and not self.https and here.hostname not in LOCAL),
            "OIDC_ISSUER and OIDC_CLIENT_ID go together" * (bool(issuer) != bool(client)),
            "OIDC_ISSUER needs https://" * (bool(issuer) and not issuer.startswith("https://") and urlsplit(issuer).hostname not in LOCAL),
            "ACCESS_ISSUER and ACCESS_AUDIENCE go together" * (bool(access_issuer) != bool(access_audience)),
            "ACCESS_ISSUER needs https://" * (bool(access_issuer) and not access_issuer.startswith("https://")),
            "CORE_ADMIN is an e-mail address" * (bool(admin) and not EMAIL.fullmatch(self.admin)),
            "CORE_TOKEN needs 24 characters at least: openssl rand -hex 24" * (bool(token) and (len(token) < 24 or not token.isascii()))]
        if wrong := [why for why in wrong if why]:
            raise ValueError(". ".join(wrong))
        self.key = secrets.token_bytes(32)  # Of the short cookie of a sign-in on its way.
        self.sessions, self.lock, self.provider, self.keys = {}, threading.Lock(), None, None
        self.access = Keys(self.http, f"{self.access_issuer}/cdn-cgi/access/certs") if access_issuer else None

    # -- who asks ----------------------------------------------------------------------------------------------

    def who(self, request):
        """The person who sends this request, or None."""
        if self.alone:
            return Person("Owner", self.admin or "admin@localhost")  # The name Open WebUI gives to who uses it alone.
        if person := self.sessions.get(request.cookies.get(self.cookie("session"), "")):
            if person[1] > time.time():
                return person[0]
        if self.access and (given := request.headers.get("cf-access-jwt-assertion")):
            try:
                said = self.access.check(given, issuer=self.access_issuer, audience=self.access_audience)
            except (jwt.PyJWTError, httpx.HTTPError, ValueError, KeyError) as error:
                log.warning("access proxy: %s: %s", type(error).__name__, error)
                return None
            if email := address(said):
                return Person(email.partition("@")[0], email)
            if name := said.get("common_name"):  # A service token of the proxy has only this: a machine.
                return Person(str(name)[:80])
        return None

    def agent(self, request):
        """True when this request carries CORE_TOKEN."""
        scheme, _, given = request.headers.get("authorization", "").partition(" ")
        return bool(self.token) and scheme.lower() == "bearer" and hmac.compare_digest(given.strip().encode(), self.token.encode())

    def role(self, person):
        return "admin" if self.alone or self.admin and person.email == self.admin else "user"

    def cookie(self, name):
        return f"__Host-aeion-{name}" if self.https else f"aeion-{name}"

    def give(self, answer, use, value, seconds):
        """This answer with a cookie, or without it any more when it has no time to live."""
        answer.set_cookie(self.cookie(use), value, max_age=seconds, path="/", secure=self.https, httponly=True, samesite="lax")
        return answer

    # -- OpenID Connect: a code, with PKCE ------------------------------------------------------------------------

    def discover(self):
        with self.lock:
            if self.provider is None:
                said = self.http.get(f"{self.issuer}/.well-known/openid-configuration").raise_for_status().json()
                if said["issuer"].rstrip("/") != self.issuer:
                    raise Refused("The sign-in provider names another issuer.")
                self.keys, self.provider = Keys(self.http, said["jwks_uri"]), said
            return self.provider

    def start(self, then):
        """To the provider. What must come back unchanged waits in a signed cookie of this browser."""
        if not self.issuer:
            raise Refused("This address opens through its access proxy.")
        provider = self.discover()
        state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
        challenge = jwt.utils.base64url_encode(hashlib.sha256(verifier.encode()).digest()).decode()
        scopes = ["openid", "profile", "email", *(["groups"] if self.group and "groups" in provider.get("scopes_supported", ["groups"]) else [])]
        asked = urlencode({"response_type": "code", "client_id": self.client, "redirect_uri": f"{self.url}/signin/callback", "scope": " ".join(scopes),
                           "state": state, "nonce": nonce, "code_challenge": challenge, "code_challenge_method": "S256"})
        to = provider["authorization_endpoint"]
        said = {"state": state, "nonce": nonce, "verifier": verifier, "then": inside(then), "exp": int(time.time()) + 600}
        return self.give(RedirectResponse(f"{to}{'&' if '?' in to else '?'}{asked}", 303), "signin", jwt.encode(said, self.key, "HS256"), 600)

    def finish(self, request):
        """Back from the provider: the code becomes a token, the token a session."""
        try:
            asked = jwt.decode(request.cookies.get(self.cookie("signin"), ""), self.key, algorithms=["HS256"], options={"require": ["exp"]})
        except jwt.PyJWTError:
            asked = None
        if not self.issuer or not asked or not hmac.compare_digest(request.query_params.get("state", "").encode(), asked["state"].encode()):
            raise Refused("This sign-in was not started here, or took too long.")
        if not (code := request.query_params.get("code")):
            raise Refused(f"Your sign-in provider refused: {request.query_params.get('error', 'no reason given')[:80]}.")
        provider = self.discover()
        form = {"grant_type": "authorization_code", "code": code, "redirect_uri": f"{self.url}/signin/callback", "code_verifier": asked["verifier"]}
        basic = self.secret and "client_secret_basic" in provider.get("token_endpoint_auth_methods_supported", ["client_secret_basic"])
        if not basic:
            form |= {"client_id": self.client} | ({"client_secret": self.secret} if self.secret else {})
        given = self.http.post(provider["token_endpoint"], data=form, auth=(quote(self.client, ""), quote(self.secret, "")) if basic else None).raise_for_status().json()
        said = self.keys.check(given["id_token"], issuer=provider["issuer"], audience=self.client)
        if not hmac.compare_digest(str(said.get("nonce", "")).encode(), asked["nonce"].encode()) or said.get("azp", self.client) != self.client:
            raise Refused("The answer of your sign-in provider belongs to another sign-in.")
        if ("email" not in said or self.group and "groups" not in said) and (more := provider.get("userinfo_endpoint")):
            more = self.http.get(more, headers={"Authorization": f"Bearer {given['access_token']}"}).raise_for_status().json()
            said = more | said if more.get("sub") == said["sub"] else said
        groups = said.get("groups") or []
        if self.group and self.group not in (groups if isinstance(groups, list) else [groups]):
            raise Refused("Your account is not in the group that may enter.")
        if not (email := address(said)):
            raise Refused("Your sign-in provider gives no verified e-mail address for your account.")
        name, session = str(said.get("name") or said.get("preferred_username") or email.partition("@")[0])[:80], secrets.token_urlsafe(32)
        with self.lock:
            now = time.time()
            held = [one for one in self.sessions.items() if one[1][1] > now]
            self.sessions = dict(held[-SESSIONS:]) | {session: (Person(name, email), now + HOURS * 3600)}
        return self.give(self.give(RedirectResponse(asked["then"], 303), "session", session, HOURS * 3600), "signin", "", 0)

    def leave(self, request):
        """The end of a session, here and in the browser. A copy of its cookie opens nothing any more."""
        if not same_site(request):
            raise Refused("Another site asked to sign you out.")
        # A picture or a frame of a page asks by itself. A person goes there with the whole page, or presses a button.
        if request.method != "POST" and request.headers.get("sec-fetch-dest", "document") != "document":
            raise Refused("Only you can sign out, not something a page shows.")
        if self.alone:
            return RedirectResponse("/", 303)
        with self.lock:
            self.sessions.pop(request.cookies.get(self.cookie("session"), ""), None)
        return self.give(message("You are signed out.") if self.issuer else RedirectResponse("/cdn-cgi/access/logout", 303), "session", "", 0)


def same_site(request, method="GET"):
    """False for a request another site makes with this browser. Following a link from there is allowed."""
    site, mode = request.headers.get("sec-fetch-site", "none"), request.headers.get("sec-fetch-mode", "")
    origin = request.headers.get("origin")
    if origin and urlsplit(origin).netloc != request.headers.get("host"):
        return False
    return site in ("none", "same-origin") or mode == "navigate" and method in ("GET", "HEAD") and request.url.path != "/signout"


def inside(address):
    """An address of this site, or its front page: a sign-in never ends on another site."""
    return address if re.fullmatch(r"/(?!/)[^\\\s\x00-\x1f\x7f]{0,1500}", address) else "/"


def door(signin, request):
    """What the gateway asks before it lets a request through to the chat or to the pages: who is this?"""
    method, wanted = request.headers.get("x-forwarded-method", "GET"), request.headers.get("x-forwarded-uri", "/")
    if not same_site(request, method):
        return JSONResponse({"detail": "Another site asked."}, 403)
    if (person := signin.who(request)) and person.email:
        return JSONResponse({}, headers={"X-Aeion-Email": person.email, "X-Aeion-Name": quote(person.name), "X-Aeion-Role": signin.role(person)})
    if method in ("GET", "HEAD") and "text/html" in request.headers.get("accept", ""):
        if signin.issuer:
            return RedirectResponse(f"/signin?{urlencode({'then': wanted})}", 303)
        return message("This address opens through its access proxy.", 401, None)
    return JSONResponse({"detail": "Sign in."}, 401)


class Gate:
    """In front of what Core serves itself: the Host it answers to, then who asks, then the headers of every answer."""

    def __init__(self, app, signin, hosts=()):
        self.app, self.signin = app, signin
        self.hosts = ["127.0.0.1:*", "localhost:*", "[::1]:*", *signin.hosts, *hosts]

    def refusal(self, request, path):
        # A site open in the browser can point its own name at this machine: only our names are answered.
        if path != "/health" and not (len(request.headers.getlist("host")) == 1 and host_allowed(request.headers["host"], self.hosts)):
            return JSONResponse({"code": "INVALID_HOST", "detail": "This address is not CORE_URL."}, 421)
        if self.signin.alone or path in OPEN or path.startswith(FREE) or self.signin.agent(request) or self.signin.who(request):
            return None
        return JSONResponse({"code": "UNAUTHORIZED", "detail": "Sign in, or send the token: Authorization: Bearer …"}, 401, {"WWW-Authenticate": "Bearer"})

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path = scope["path"]

        async def dressed(message):
            if message["type"] == "http.response.start":
                held = {name.lower() for name, _ in message["headers"]}
                more = HEADERS | ({"strict-transport-security": "max-age=31536000"} if self.signin.https else {})
                message["headers"] = [*message["headers"], *((name.encode(), value.encode()) for name, value in more.items() if name.encode() not in held)]
                if not self.signin.alone and not path.startswith("/library/static/"):  # No proxy on the way may keep a copy.
                    message["headers"] = [pair for pair in message["headers"] if pair[0].lower() != b"cache-control"] + [(b"cache-control", b"private, no-store")]
            await send(message)
        await (await run_in_threadpool(self.refusal, Request(scope), path) or self.app)(scope, receive, dressed)

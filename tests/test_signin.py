"""Who may enter, against a sign-in provider and an access proxy that live in this file."""
import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import time
import unittest
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from cryptography.hazmat.primitives.asymmetric import rsa
import httpx
import jwt

from aeion_core import signin
from aeion_core.signin import SignIn

from .test_core import World

CORE, ISSUER, TEAM, TOKEN = "https://core.example.test", "https://id.example.test", "https://team.example.test", "t" * 48
KEY, OTHER = (rsa.generate_private_key(65537, 2048) for _ in range(2))
BEARER = {"authorization": f"Bearer {TOKEN}"}
PAGE = {"accept": "text/html", "sec-fetch-site": "none", "sec-fetch-mode": "navigate"}


class Provider:
    """A provider that signs what the test asks for. `claims` changes the token, `userinfo` what it says of the person."""

    def __init__(self):
        self.claims, self.userinfo, self.key, self.kid, self.issuer, self.asked, self.reads, self.slow, self.away = {}, {}, KEY, "k1", ISSUER, {}, 0, 0, False
        self.people = {}  # What each of several people asked, by the code he comes back with.
        self.http = httpx.Client(transport=httpx.MockTransport(self.reply))

    def reply(self, request):
        path = request.url.path
        if path == "/.well-known/openid-configuration":
            return httpx.Response(200, json={"issuer": self.issuer, "authorization_endpoint": f"{ISSUER}/authorize", "token_endpoint": f"{ISSUER}/token",
                                             "jwks_uri": f"{ISSUER}/keys", "userinfo_endpoint": f"{ISSUER}/me", "scopes_supported": ["openid", "profile", "email", "groups"]})
        if path in ("/keys", "/cdn-cgi/access/certs"):
            self.reads += 1
            time.sleep(self.slow)
            if self.away:
                return httpx.Response(503)
            return httpx.Response(200, json={"keys": [json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key())) | {"kid": "k1", "alg": "RS256", "use": "sig"}]})
        if path == "/token":
            form = {name: values[0] for name, values in parse_qs(request.content.decode()).items()}
            challenge = base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest()).rstrip(b"=").decode()
            asked = self.people.get(form["code"], self.asked)
            if challenge != asked["code_challenge"] or form["redirect_uri"] != asked["redirect_uri"] or form.get("client_id") != "core":
                return httpx.Response(400, json={"error": "invalid_grant"})
            return httpx.Response(200, json={"access_token": "a", "id_token": self.token({"nonce": asked["nonce"]} | self.claims)})
        return httpx.Response(200, json={"sub": "u1"} | self.userinfo)

    def token(self, claims):
        now = int(time.time())
        said = {"iss": ISSUER, "aud": "core", "sub": "u1", "name": "Amina É", "email": "Amina@Example.test", "iat": now, "exp": now + 300} | claims
        return jwt.encode({name: value for name, value in said.items() if value is not None}, self.key, "RS256", headers={"kid": self.kid})


class Door:
    """What the gateway asks for a request, and what it is told."""

    def door(self, uri="/", method="GET", http=None, **headers):
        return (http or self.http).get("/door", headers=PAGE | {"x-forwarded-uri": uri, "x-forwarded-method": method} | {name.replace("_", "-"): value for name, value in headers.items()})


class Team(Door, unittest.TestCase):
    def setUp(self):
        self.provider = Provider()
        self.open()

    def open(self, **more):
        self.signin = SignIn(CORE, TOKEN, "amina@example.test", ISSUER, "core", http=self.provider.http, **more)
        self.world = World(self, signin=self.signin)
        self.http = self.world.http()

    def start(self, uri="/docs/books/shop"):
        """To the provider, as a browser goes there."""
        sent = self.door(uri)
        self.assertEqual(sent.status_code, 303)
        to = self.http.get(sent.headers["location"])
        self.assertEqual(to.status_code, 303, to.text[-300:])
        self.provider.asked = {name: values[0] for name, values in parse_qs(urlsplit(to.headers["location"]).query).items()}
        return to.headers["location"]

    def back(self, **more):
        return self.http.get("/signin/callback", params={"code": "c", "state": self.provider.asked["state"]} | more)

    def refused(self, answer, status=(403, 502)):
        self.assertIn(answer.status_code, status)
        self.assertNotIn("aeion-session", answer.headers.get("set-cookie", ""))
        self.assertEqual(self.door().status_code, 303)

    def test_a_person_signs_in_once_and_comes_back_to_the_page(self):
        address = self.start("/docs/search?term=a%20b%2Fc")
        self.assertTrue(address.startswith(f"{ISSUER}/authorize?"))
        asked = self.provider.asked
        self.assertEqual((asked["code_challenge_method"], asked["redirect_uri"], asked["scope"], asked["response_type"]), ("S256", f"{CORE}/signin/callback", "openid profile email", "code"))
        done = self.back()
        self.assertEqual((done.status_code, done.headers["location"]), (303, "/docs/search?term=a%20b%2Fc"))
        for part in ("__Host-aeion-session=", "HttpOnly", "Secure", "SameSite=lax", "Path=/"):
            self.assertIn(part, done.headers["set-cookie"])
        let = self.door("/docs/")
        self.assertEqual((let.status_code, let.headers["x-aeion-email"], let.headers["x-aeion-name"], let.headers["x-aeion-role"]), (200, "amina@example.test", "Amina%20%C3%89", "admin"))
        self.assertEqual(self.http.get("/library/list").status_code, 200)

    def test_an_address_with_a_space_or_an_accent_survives_the_sign_in(self):
        for uri in ("/docs/books/shop/page/%C3%A9t%C3%A9", "/docs/books/a%20b", "/c/1?x=%0d%0a"):
            self.start(uri)
            self.assertEqual(self.back().headers["location"], uri)
            self.http.cookies.clear()

    def test_only_the_administrator_administers(self):
        self.provider.claims = {"email": "bo@example.test", "name": None}
        self.start()
        self.back()
        let = self.door()
        self.assertEqual((let.headers["x-aeion-email"], let.headers["x-aeion-name"], let.headers["x-aeion-role"]), ("bo@example.test", "bo", "user"))

    def test_the_end_of_a_session_is_the_end_of_its_copies(self):
        self.start()
        self.back()
        copy = {"cookie": f"__Host-aeion-session={self.http.cookies['__Host-aeion-session']}"}
        for headers in ({"origin": "https://evil.test"}, {"origin": "null"}, {"sec-fetch-site": "cross-site", "sec-fetch-mode": "navigate"}, {"sec-fetch-site": "same-site"}):
            for method in ("GET", "POST"):
                self.assertEqual(self.http.request(method, "/signout", headers=headers).status_code, 403)
        for shown in ("image", "iframe", "empty"):  # What a page shows asks by itself. A person goes there, or presses a button.
            self.assertEqual(self.http.get("/signout", headers={"sec-fetch-site": "same-origin", "sec-fetch-mode": "navigate" if shown == "iframe" else "no-cors", "sec-fetch-dest": shown}).status_code, 403)
        self.assertEqual(self.door().status_code, 200)
        left = self.http.get("/signout", headers={"sec-fetch-site": "same-origin", "sec-fetch-mode": "navigate"})
        self.assertIn("You are signed out.", left.text)
        self.http.cookies.clear()
        self.assertEqual((self.door().status_code, self.door(**copy).status_code), (303, 303))

    def test_a_session_ends_by_itself(self):
        self.start()
        self.back()
        with mock.patch.object(signin.time, "time", return_value=time.time() + signin.HOURS * 3600 + 1):
            self.assertEqual(self.door().status_code, 303)

    def test_a_stranger_gets_nothing(self):
        for path in ("/library/search?q=x", "/library/list", "/library/page/shop/knowledge/refunds.md", "/library/file/shop/knowledge/art/plan.svg", "/v1/snapshots", "/v1/openapi.json", "/library/static",
                     "/library/static/../list", "/library//static/", "/docs", "/"):
            for method in ("GET", "HEAD", "POST", "PUT", "DELETE", "OPTIONS", "PATCH"):
                answer = self.http.request(method, path)
                self.assertEqual((answer.status_code, answer.headers["www-authenticate"]), (401, "Bearer"), (method, path))
        self.assertEqual((self.http.get("/health").status_code, self.http.get("/library/static/pages.css").status_code), (200, 200))
        # A program gets no page to sign in, and neither does a request that changes something.
        self.assertEqual((self.door(accept="application/json").status_code, self.door("/api/v1/chats", "POST").status_code), (401, 401))

    def test_a_name_somebody_gives_himself_is_worth_nothing(self):
        for name in ("x-aeion-email", "x-forwarded-email", "x-forwarded-user", "remote-user", "cf-access-authenticated-user-email", "cf-access-jwt-assertion"):
            self.assertEqual(self.door(**{name: "amina@example.test"}).status_code, 303, name)

    def test_the_token_of_the_agents_reads_and_does_not_enter(self):
        for path in ("/library/list", "/library/page/shop/knowledge/refunds.md", "/v1/snapshots"):
            answer = self.http.get(path, headers=BEARER)
            self.assertEqual((answer.status_code, answer.headers.get_list("cache-control")), (200, ["private, no-store"]), path)
        self.assertEqual(self.door(accept="*/*", **BEARER).status_code, 401)
        for wrong in ("Bearer " + "u" * 48, "Bearer", f"Basic {TOKEN}", f"Bearer {TOKEN}x", "Bearer é"):
            self.assertEqual(self.http.get("/library/list", headers={"authorization": wrong.encode()}).status_code, 401, wrong)

    def test_a_sign_in_that_was_not_started_here(self):
        self.start()
        self.refused(self.back(state="another"))
        self.refused(self.back(state=""))
        self.start()
        self.http.cookies.clear()
        self.refused(self.back())
        self.start()
        with mock.patch.object(signin.jwt.api_jwt, "datetime", mock.Mock(now=lambda tz=None: mock.Mock(timestamp=lambda: time.time() + 700))):
            answer = self.back()
        self.refused(answer)

    def test_a_token_that_is_not_for_this_sign_in(self):
        now = int(time.time())
        for name, claims in {"nonce": {"nonce": "another"}, "no nonce": {"nonce": None}, "audience": {"aud": "another"}, "issuer": {"iss": "https://evil.test"},
                             "expired": {"exp": now - 60}, "not yet": {"nbf": now + 600}, "no end": {"exp": None}, "nobody": {"sub": None},
                             "party": {"aud": ["core", "x"], "azp": "x"}}.items():
            with self.subTest(name), self.assertLogs("aeion-core", "WARNING") if "nonce" not in name and name != "party" else mock.MagicMock():
                self.provider.claims = claims
                self.start()
                self.refused(self.back())

    def test_an_address_the_provider_does_not_vouch_for(self):
        for claims in ({"email_verified": False}, {"email_verified": "false"}, {"email": None}, {"email": ""}, {"email": "a@b.test\r\nX-Aeion-Role: admin"}, {"email": "a b@c.test"}, {"email": "a@b.test, amina@example.test"}):
            with self.subTest(claims):
                self.provider.claims = claims
                self.start()
                self.refused(self.back())
        self.provider.claims, self.provider.userinfo = {"email": None}, {"email": "bo@example.test", "email_verified": True}
        self.start()
        self.assertEqual(self.back().status_code, 303)

    def test_a_token_signed_by_another(self):
        self.provider.key = OTHER
        self.start()
        with self.assertLogs("aeion-core", "WARNING"):
            self.refused(self.back())
        self.provider.kid = "k2"
        for _ in range(3):
            self.start()
            with self.assertLogs("aeion-core", "WARNING"):
                self.refused(self.back())
        self.assertLessEqual(self.provider.reads, 2)  # An unknown key does not make us call the provider each time.
        for forged in (jwt.encode({"nonce": "n"}, None, "none"), jwt.encode({"nonce": "n"}, "k" * 32, "HS256", headers={"kid": "k1"})):
            with mock.patch.object(self.provider, "token", lambda claims, forged=forged: forged), self.assertLogs("aeion-core", "WARNING"):
                self.start()
                self.refused(self.back())

    def test_the_code_works_only_with_its_verifier(self):
        self.start()
        self.provider.asked["code_challenge"] = "of another browser"
        with self.assertLogs("aeion-core", "WARNING"):
            self.refused(self.back())

    def test_only_the_group(self):
        for claims, userinfo, right in (({"groups": ["admins", "team"]}, {}, True), ({}, {"groups": ["team"]}, True), ({"groups": "team"}, {}, True), ({"groups": ["others"]}, {"groups": ["team"]}, False),
                                        ({}, {}, False), ({"groups": "teams"}, {}, False), ({}, {"sub": "u2", "groups": ["team"]}, False)):
            with self.subTest(f"{claims} {userinfo}"):
                self.open(group="team")
                self.provider.claims, self.provider.userinfo = claims, userinfo
                self.start()
                self.assertEqual(self.provider.asked["scope"], "openid profile email groups")
                answer = self.back()
                if right:
                    self.assertEqual(answer.status_code, 303)
                else:
                    self.refused(answer)
                    self.assertIn("not in the group that may enter.", answer.text)

    def test_people_who_come_together_all_enter(self):
        browsers = [self.world.http() for _ in range(8)]
        for number, http in enumerate(browsers):
            asked = parse_qs(urlsplit(http.get("/signin").headers["location"]).query)
            self.provider.people[f"c{number}"] = {name: values[0] for name, values in asked.items()}
        self.provider.slow, self.provider.reads, self.signin.keys = 0.3, 0, signin.Keys(self.provider.http, f"{ISSUER}/keys")
        with ThreadPoolExecutor(8) as together:
            back = lambda number: browsers[number].get("/signin/callback", params={"code": f"c{number}", "state": self.provider.people[f"c{number}"]["state"]}).status_code
            self.assertEqual(list(together.map(back, range(8))), [303] * 8)
        self.assertEqual(self.provider.reads, 1)

    def test_a_provider_with_another_name_is_refused(self):
        self.provider.issuer = "https://evil.test"
        self.assertEqual(self.http.get("/signin").status_code, 403)

    def test_a_provider_that_says_no_is_shown_as_text(self):
        self.start()
        answer = self.http.get("/signin/callback", params={"state": self.provider.asked["state"], "error": "<script>alert(1)</script>"})
        self.refused(answer)
        self.assertNotIn("<script>", answer.text)
        self.assertIn("default-src 'none'", answer.headers["content-security-policy"])

    def test_a_sign_in_never_ends_on_another_site(self):
        for then in ("https://evil.test", "//evil.test", "/\\evil.test", "\\/evil.test", "javascript:alert(1)", "/\n/evil.test", "/x\r\nSet-Cookie: a=b", ""):
            self.assertEqual(signin.inside(then), "/", then)
        self.assertEqual(signin.inside("/?q=a%20b"), "/?q=a%20b")

    def test_a_cookie_of_one_use_is_not_a_session(self):
        self.start()
        pending = self.http.cookies["__Host-aeion-signin"]
        for value in (pending, "x", "a.b.c", ""):
            self.assertEqual(self.door(cookie=f"__Host-aeion-session={value}").status_code, 303)

    def test_another_site_cannot_use_the_session_of_a_browser(self):
        self.start()
        self.back()
        for headers in ({"sec_fetch_site": "cross-site", "sec_fetch_mode": "no-cors"}, {"sec_fetch_site": "same-site", "sec_fetch_mode": "cors"}, {"origin": "https://evil.test"}, {"origin": "null"},
                        {"sec_fetch_site": "cross-site", "sec_fetch_mode": "navigate", "method": "POST"}, {"sec_fetch_site": "cross-site", "sec_fetch_mode": "websocket"}):
            self.assertEqual(self.door("/api/v1/chats/new", **headers).status_code, 403, headers)
        for headers in ({"sec_fetch_site": "cross-site"}, {"sec_fetch_site": "same-origin", "sec_fetch_mode": "cors", "method": "POST", "origin": CORE}, {"sec_fetch_site": "same-origin", "sec_fetch_mode": "websocket"}):
            self.assertEqual(self.door("/c/1", **headers).status_code, 200, headers)


class Proxy(Door, unittest.TestCase):
    """An access proxy signs a header. The header that only names somebody is worth nothing."""

    def setUp(self):
        self.provider = Provider()
        self.signin = SignIn(CORE, TOKEN, "amina@example.test", access_issuer=TEAM, access_audience="aud1", http=self.provider.http)
        self.http = World(self, signin=self.signin).http()

    def token(self, **claims):
        return self.provider.token({"iss": TEAM, "aud": ["aud1"]} | claims)

    def get(self, **claims):
        return self.door(cf_access_jwt_assertion=self.token(**claims)).status_code

    def test_the_signed_header_opens_and_any_other_does_not(self):
        let = self.door(cf_access_jwt_assertion=self.token())
        self.assertEqual((let.status_code, let.headers["x-aeion-email"], let.headers["x-aeion-role"]), (200, "amina@example.test", "admin"))
        with self.assertLogs("aeion-core", "WARNING"):
            for claims in ({"aud": ["aud2"]}, {"iss": "https://other.example.test"}, {"exp": int(time.time()) - 60}, {"aud": None}):
                self.assertEqual(self.get(**claims), 401, claims)
            self.provider.key = OTHER
            self.assertEqual(self.get(), 401)
        self.assertEqual(self.http.get("/library/list", headers=BEARER).status_code, 200)

    def test_people_who_come_while_the_keys_are_read_all_enter(self):
        self.provider.slow = 0.3
        with ThreadPoolExecutor(8) as together:
            self.assertEqual(list(together.map(lambda _: self.get(), range(8))), [200] * 8)
        self.assertEqual(self.provider.reads, 1)

    def test_an_issuer_that_was_away_is_asked_again_soon(self):
        self.provider.away = True
        with self.assertLogs("aeion-core", "WARNING"):
            self.assertEqual([self.get() for _ in range(5)], [401] * 5)
        self.assertEqual(self.provider.reads, 1)
        self.provider.away = False
        with mock.patch.object(signin.time, "monotonic", return_value=time.monotonic() + 3):
            self.assertEqual(self.get(), 200)

    def test_a_program_the_proxy_lets_in_reads_and_does_not_enter(self):
        header = {"cf-access-jwt-assertion": self.token(email=None, sub="", common_name="e367.access")}
        self.assertEqual(self.http.get("/library/list", headers=header).status_code, 200)
        self.assertEqual(self.get(email=None, sub="", common_name="e367.access"), 401)
        self.assertEqual(self.http.get("/library/list", headers={"cf-access-jwt-assertion": self.token(email=None, sub="")}).status_code, 401)

    def test_signing_out_is_said_to_the_proxy(self):
        self.assertEqual(self.http.get("/signout").headers["location"], "/cdn-cgi/access/logout")


class Alone(Door, unittest.TestCase):
    """On your machine: nobody signs in, and no site of your browser uses that."""

    def setUp(self):
        self.http = World(self, signin=SignIn(token=TOKEN)).http()

    def test_the_owner_enters_and_administers(self):
        let = self.door()
        self.assertEqual((let.status_code, let.headers["x-aeion-email"], let.headers["x-aeion-role"]), (200, "admin@localhost", "admin"))
        self.assertEqual((self.http.get("/library/list").status_code, self.http.get("/signin").headers["location"], self.http.get("/signout").headers["location"]), (200, "/", "/"))

    def test_another_site_does_not(self):
        self.assertEqual(self.door(sec_fetch_site="cross-site", sec_fetch_mode="no-cors").status_code, 403)
        self.assertEqual(self.door(host="evil.test").status_code, 421)


class Settings(unittest.TestCase):
    def test_an_address_open_to_others_needs_a_sign_in(self):
        for wrong in (dict(url=CORE), dict(url=CORE, token=TOKEN), dict(url="http://192.168.1.4:8700"), dict(url=f"{CORE}/path", issuer=ISSUER, client="core"), dict(url="core.example.test"), dict(token="short"),
                      dict(url=CORE, issuer=ISSUER), dict(url=CORE, issuer="http://id.example.test", client="core"), dict(url="http://core.example.test", issuer=ISSUER, client="core"),
                      dict(url=CORE, access_issuer=TEAM), dict(url=CORE, access_audience="x"), dict(admin="amina")):
            with self.subTest(str(sorted(wrong))), self.assertRaises(ValueError):
                SignIn(**wrong)
        for right in (dict(), dict(url="http://localhost:9000", token=TOKEN), dict(url=f"{CORE}/", issuer=ISSUER, client="core"), dict(url=CORE, access_issuer=TEAM, access_audience="x", admin="A@b.test")):
            SignIn(**right)


if __name__ == "__main__":
    unittest.main()

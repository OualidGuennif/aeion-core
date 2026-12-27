---
type: Guide
title: For a team
description: One address with HTTPS, one sign-in, a token for agents, and what to back up.
status: stable
---

# For a team

One machine runs it. Everybody else needs a browser.

Whoever can sign in can read every page and every specification: there are no rights per page.

## The address

Your reverse proxy or tunnel serves `https://core.example.com` and sends it to `http://127.0.0.1:8700`, with the host name unchanged.
Then choose one of the two sign-ins below, write it in `.env` and run `./aeion up`.

`CORE_ADMIN` is the e-mail address of the person who administers the chat and the pages. Everybody else reads and asks. To let somebody
write pages, the administrator gives them the role Editor in the settings of the pages.

## Sign in with OpenID Connect

Any provider works, such as Pocket ID. Make a client with PKCE and this callback address:

```text
https://core.example.com/signin/callback
```

```bash
CORE_URL=https://core.example.com
CORE_ADMIN=you@example.com
OIDC_ISSUER=https://auth.example.com
OIDC_CLIENT_ID=
OIDC_GROUP=team
```

`OIDC_GROUP` lets in the people of that group only. Without it, everybody your provider knows can read, so with a public provider such as
Google, restrict the client there. If your provider gives the client a secret, add it as `OIDC_CLIENT_SECRET`. A session lasts 12 hours, or
until Core starts again.

## Sign in with an access proxy

Behind Cloudflare Access, the proxy signs people in and this address checks its signature on every request:

```bash
CORE_URL=https://core.example.com
CORE_ADMIN=you@example.com
ACCESS_ISSUER=https://your-team.cloudflareaccess.com
ACCESS_AUDIENCE=
```

`ACCESS_AUDIENCE` is the audience tag of the application in Cloudflare.

`spec pull` cannot pass that screen: add a bypass there for `/v1/*`, which the token below still protects. An agent that reads the pages
from outside needs a service token of Cloudflare.

## The token

`./aeion up` makes `CORE_TOKEN` in `.env` at the first start. Agents and the other machines send it:

```bash
export AEION_REGISTRY=https://core.example.com
export AEION_FRAMEWORK_TOKEN=
tools/framework/spec pull PROJECT-001
```

For a new one, change it in `.env` and run `./aeion up`.

## Back up

Keep `.env` and the volumes `aeion-core_db`, `aeion-core_bookstack` and `aeion-core_chat`: they hold the chats and what people write here.
The rest is made again from `projects/` and `specs/`.

## Keep it current

Run `git pull` in each project and in `specs/`, from a timer for example. To update this address, run `git pull && ./aeion up` in its folder.

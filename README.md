# Æion Core

**The pages, the specifications and the answers of your projects, at one address.**

```bash
git clone https://github.com/OualidGuennif/aeion-core.git && cd aeion-core
./aeion up
```

Docker 28 or later required. The first start downloads about 1 GB, then everything is at <http://127.0.0.1:8700>, in about 1.3 GB of memory.

| Open | You get |
| --- | --- |
| `/` | [Open WebUI](https://github.com/open-webui/open-webui): ask, and get an answer with links to its sources |
| `/docs/` | [BookStack](https://www.bookstackapp.com): a shelf for each project, filled from its files, and your specifications |
| `/library/` | The search and the pages as Markdown, for your agents |
| `/v1/` | The registry your projects take their specification from |

```mermaid
flowchart LR
  pages["projects/<br/>Markdown in Git"] --> core["Æion Core"]
  specs["specs/<br/>one folder per program"] --> core
  core --> docs["BookStack"]
  core --> weaviate["Weaviate"]
  core --> chat["Open WebUI"]
  core --> agents["Your agents"]
  core -.->|"optional"| model["Your model"]
```

Your files are the source. Core copies them into BookStack and into the search, and a change shows within a minute.
A page written in BookStack is found by the chat too, and Core never changes it.

## Use it

**Add your pages.** Put a project in `projects/`, or any folder of Markdown files. A project made with
[aeion-template](https://github.com/OualidGuennif/aeion-template) shows its `knowledge/` folder.

**Start a project.** It gets the rules of aeion-template and its own copy of a specification. The agent works in a container that sees
`projects/` and no other file of your machine. With Docker Desktop, it can reach the services that run on your machine:

```bash
./aeion new my-project PROJECT-001
./aeion code my-project claude
```

**Ask.** `PROJECT-001 REQ-004` gives that requirement word for word, and `diagram PROJECT-001 states` draws it: no model sees those questions.
For the others you get the closest passages, or a written answer with its sources once `.env` names a model.

**Specify.** Put `specs/YOUR-PROGRAM/1.0.0.json` in the folder. [aeion-framework](https://github.com/OualidGuennif/aeion-framework) checks and serves
it, and `tools/framework/spec pull` takes it into any project. The two programs you find there are fictional examples.

The rest of the guide is in the product, on the shelf `aeion-core`.

## For a team

Your reverse proxy or tunnel serves one address with HTTPS and sends it to `127.0.0.1:8700`. In `.env`, write that address, who
administers and who may enter, then run `./aeion up`:

```bash
CORE_URL=https://core.example.com
CORE_ADMIN=you@example.com
OIDC_ISSUER=https://auth.example.com
OIDC_CLIENT_ID=
OIDC_GROUP=team
```

One sign-in opens the chat and the pages. Cloudflare Access can do it too. Agents send the `CORE_TOKEN` that `./aeion up` wrote in `.env`.

## Update

`git pull && ./aeion up`. Your chats and your pages stay.

From the version with three addresses, change `.env` first. The ports 6875, 6876 and 8787 become 8700. `DOCS_URL` and `CHAT_URL` become
`CORE_URL`, `REGISTRY_TOKEN` becomes `CORE_TOKEN`, `CORE_ADMIN` replaces `OIDC_ADMIN_GROUP`, and `COMPOSE_FILE` goes away.

## Good to know

- **Back up** `.env` and the volumes `aeion-core_db`, `aeion-core_bookstack` and `aeion-core_chat`. The search is rebuilt from your pages.
- **Whoever can sign in can read everything.** There are no rights per page.
- **An answer carries nothing out.** It keeps only the links the model was given, its HTML is shown as text, and the browser loads nothing
  from another site.
- **The search** uses words and a small model, without a graphics card. On the 40 pages of a new project and 22 questions, half of them in
  French, the right page comes first 18 times and is always among the first eight.
- **Time.** 159 pages and 11 programs load in two minutes on a laptop. What is loaded can be found at once.

## Work on it

The code is in [`aeion_core/`](aeion_core). Its tests:

```bash
docker compose run --rm --no-deps -v ./tests:/app/tests:ro core python -m unittest discover -s tests -t .
python3 tests/live.py          # what runs, seen from outside
./aeion new demo && python3 tests/questions.py          # the search
```

Two unit tests need the search model, which the image holds. Outside the image they are skipped, unless a folder is named that has the two
files the [`Dockerfile`](Dockerfile) puts in `model/`, with the same checksums:

```bash
AEION_CORE_MODEL_DIR=FOLDER python -m unittest tests.test_core.RealModel
```

[MIT license](LICENSE). The search model and Mermaid are under MIT, Barlow and IBM Plex Mono under the Open Font License. Open WebUI, BookStack,
MariaDB, Weaviate and Caddy are their own images, unchanged, each under its own license. The one of Open WebUI asks to keep its name visible.

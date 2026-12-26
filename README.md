# Æion Core

**Specifications, documentation and projects for your coding agents, in one command.**

```bash
git clone https://github.com/OualidGuennif/aeion-core.git && cd aeion-core
./aeion up
```

You need Docker and nothing else. The first start downloads about 4 GB; then it all runs in about 1.5 GB of memory.

| You get | Where | Made with |
| --- | --- | --- |
| 📐 **Specifications** a program can check | `specs/`, served on <http://127.0.0.1:8787/docs> | [aeion-framework](https://github.com/OualidGuennif/aeion-framework) |
| 📖 **Pages** people write | <http://127.0.0.1:6875> | [BookStack](https://www.bookstackapp.com) |
| 💬 **A chat** that answers from both, with its sources | <http://127.0.0.1:6876> | [Open WebUI](https://openwebui.com), [Weaviate](https://weaviate.io) |
| 🛠️ **Projects** where the agent follows the specification | `./aeion new my-project PROJECT-001` | [aeion-template](https://github.com/OualidGuennif/aeion-template) |

Each domain term is defined once, each requirement has an ID, and people, pages, code and agents all use the same ones.

```mermaid
flowchart LR
  specs[("specs/<br/>one folder per program")] --> registry["Registry"]
  registry -->|"spec pull"| project["Your project<br/>agent + rules + spec.json"]
  specs --> docs["docs"]
  pages["Pages people write"] --> docs
  docs -->|answers with sources| chat["Chat"]

  classDef source fill:#ede9fe,stroke:#6f42c1,color:#1e1b4b
  class specs,pages source
```

## Use it

**Ask.** Exact questions never meet a model, so they are never approximate:

| You write in the chat | You get |
| --- | --- |
| `programs` | The specifications you have, and the releases that wait for an approval |
| `PROJECT-001 REQ-004` | The requirement, word for word, and what it is linked to |
| `diagram PROJECT-001 states` | A picture drawn from the specification |
| `What happens to a cancelled refund?` | An answer from the pages and the specifications, with links |

**Turn on the model.** Put any OpenAI-compatible address in `.env` (`MODEL_URL`, `MODEL_NAME`, `MODEL_KEY`), then `./aeion up` again.
Without one, the chat gives the closest pages. The passages found for a question are sent to that model.

**Build.** The project gets the rules of aeion-template and its own copy of the specification, and the agent works in a container
that sees `projects/` and nothing else of your machine:

```bash
./aeion new my-project PROJECT-001
./aeion code my-project claude          # or codex, or pi; nothing opens a shell
```

**Specify.** Put `specs/YOUR-PROGRAM/1.0.0.json` in the folder. The registry, the chat and a page for people follow by themselves.
The two programs you find there are fictional examples: remove them when you have yours.
[How to write one](https://github.com/OualidGuennif/aeion-framework/blob/main/playbooks/01_NEW_PROJECT_AXIOMSPEC.md).

`./aeion down` stops everything and keeps your data.

## For a team

One machine runs aeion-core. Everybody else needs a browser, and for the code only aeion-template.

1. **Addresses.** Your reverse proxy gives HTTPS to `127.0.0.1:6875` (pages), `:6876` (chat) and `:8787` (registry).
2. **Sign-in.** In [Pocket ID](https://pocket-id.org) or any OpenID Connect provider, make one client with PKCE and two callback addresses,
   `https://docs.example.com/oidc/callback` and `https://chat.example.com/oauth/oidc/callback`, and a group `admins`.
3. **Settings, before the first start.** `cp .env.example .env`, uncomment and fill the block "For a team", then `./aeion up`. The group
   administers; everybody else writes and asks. A chat that began without a sign-in keeps its first account.
4. **Specifications.** Keep them in a Git repository of their own, with an owner per folder, and set `SPECS` to its checkout.
   To publish is to merge, then `git pull` on this machine.

A project on any other machine then takes the program it builds, and commits it. Agents read that copy, so nobody waits for this
machine:

```bash
export AEION_REGISTRY=https://spec.example.com AEION_FRAMEWORK_TOKEN=…
tools/framework/spec pull PROJECT-001
```

## Good to know

- **Whoever can ask can find every indexed page.** Permissions per person are not applied in the chat. To keep pages out of it, narrow the
  role `aeion-docs reader` in BookStack.
- **An answer carries nothing out.** A page can try to make the model send the chat elsewhere, in the address of an image or a link. So an
  answer keeps no image and only the addresses the model was given, and the browser refuses images and frames from other sites in the chat.
- **Back up** the volumes `aeion-core_db` and `aeion-core_bookstack`, and `.env`. The search is rebuilt from the pages.
- **The search** uses a small model, for many languages and without a graphics card. On 30 pages and 22 questions in English and French, the
  right page is among the eight passages given to the model 20 times. After a change of that model, `./aeion down`, remove the volume
  `aeion-core_weaviate` and start again.
- **Hundreds of large specifications** need more memory: 1 GB per 1,000 releases of 200 kB, in `REGISTRY_MEMORY` and `DOCS_MEMORY`.
- **Images and attached files** are not searched.

Everything is in [`compose.yaml`](compose.yaml), with every version pinned; the only code here is [`docs/`](docs/aeion_docs), about 600 lines
that join the pages, the specifications and the chat. Its tests need Docker alone:

```bash
docker compose run --rm --no-deps -v ./docs/tests:/app/tests:ro docs python -m unittest tests.test_docs
docker compose exec -T docs python - < docs/tests/live.py      # in the running stack
```

[MIT license](LICENSE). BookStack is under MIT and Weaviate under BSD-3-Clause. Open WebUI has
[its own license](https://docs.openwebui.com/license), which asks to keep its branding above 50 users.

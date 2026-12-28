---
type: Guide
title: Search and ask
description: What to write in the chat, what a model receives, and the addresses for agents.
status: stable
---

# Search and ask

The chat answers from the pages, the specifications and what people write here. Each number in an answer opens its source.

## Exact questions

These are answered from the specification, word for word. No model sees them.

| Write | Get |
| --- | --- |
| `programs` | The specifications and their releases |
| `PROJECT-001 REQ-004` | The requirement and what it is linked to |
| `diagram PROJECT-001 states` | A diagram drawn from the specification. `map` and `data` work too |

## Other questions

Ask in your language. Without a model, the closest passages are the answer.

With a model, those passages become a written answer with its sources. Any address compatible with OpenAI works. In `.env`:

```bash
MODEL_URL=https://api.deepseek.com/v1
MODEL_NAME=deepseek-v4.1-flash
MODEL_KEY=
MODEL_EFFORT=high
```

Then run `./aeion up` again. The model receives the question, the last six messages, eight passages with the rest of their sections,
the requirements the question names, and a number for the conversation. With a model on your machine, nothing leaves it.

## What an answer cannot do

A page can try to make the model send your chat elsewhere, through the address of an image, a link or a script. So an answer shows no image,
keeps only the addresses the model was given, each one whole and with nothing added, and shows HTML as text. Only you can sign out: nothing
an answer or a page shows does it for you.

## For agents

| Address | Gives |
| --- | --- |
| `/library/list` | Every page and every specification, with their addresses |
| `/library/search?q=refund` | The closest passages, as JSON |
| `/library/page/shop/knowledge/index.md` | That page, as its file holds it |
| `/library/page/PROJECT-001/REQ-004.md` | That requirement. `PROJECT-001.md` gives the whole program |

On this machine, call `http://127.0.0.1:8700`. With a sign-in, send `Authorization: Bearer` and the `CORE_TOKEN` of `.env`. It reads these
addresses and the registry, and opens neither the chat nor the pages for people.

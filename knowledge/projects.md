---
type: Guide
title: Projects and pages
description: Where pages come from, and what a page can hold.
status: stable
---

# Projects and pages

## Add a project

Each folder inside `projects/` is a project. Clone one there, or make one from aeion-template:

```bash
git clone https://git.example.com/shop.git projects/shop
./aeion new my-project PROJECT-001
./aeion code my-project claude
```

The second line gives the project its rules and a copy of the specification of `PROJECT-001`. The third opens it with an agent, in a
container that sees `projects/` and no other file of your machine. `codex` and `pi` work too, and no name opens a shell.

With Docker Desktop, that container can reach the services that run on your machine, Core too, which without a sign-in takes it for you.

Your projects are already in one folder? Give its full path in `.env`, as `PROJECTS`.

## Which files are shown

- `knowledge/` when the project has one, which is where aeion-template keeps the documentation.
- Otherwise every Markdown file of the folder. A plain folder of notes works.
- Never a hidden file, a symbolic link, a dependency folder such as `node_modules`, or a name that starts with `_`.

## Change a page

A page that ends with `From Git` belongs to a file of its project. Change that file, like the code it describes: what somebody writes on
such a page here is replaced. On a server, `git pull` in the project is all it takes.

Rename a file, a folder or a project, and its pages keep their address, their history and their comments, as long as their titles stay.
A page whose file is removed leaves within a minute. A file or a disk that cannot be read removes nothing.

You can also write pages here, in a book of your own. The chat finds them within two minutes, and they stay as people wrote them.

## What a page can hold

| Write | Get |
| --- | --- |
| `title`, `description`, `status` between two `---` lines at the top | The title, the line below it, and a tag |
| `stale_after: 2027-06-30` | A note at the end of the page after that day |
| A relative link, `[Refunds](refunds.md#cancel)` | A link that works here and in Git |
| An image beside the page | The image. One from another site stays a link |
| A code block marked `mermaid` | A diagram |
| `REQ-004` | A link to that requirement |

The lines between the two `---` are read up to 10,000 characters and without YAML aliases. Otherwise the page is shown without them.

A page longer than 200,000 characters is shown and searched as plain text, and its last line says so. So is a page of more than 20,000 parts,
which BookStack could not write: a table of two columns has so many at 2,500 rows. A page that cannot be laid out is
shown as plain text too. A page above 1 MB, or an image above 10 MB, is left out, and the log of Core names it.

A project is a shelf, a folder is a book, and a folder inside it is a chapter. They follow the links of each `index.md`, then the alphabet.

A bare `REQ-004` belongs to the program named in the project's `axiom.lock.json`. Elsewhere, write `PROJECT-001 REQ-004`.

---
type: Guide
title: Specifications
description: Add a program, check it, and take it into a project.
status: stable
---

# Specifications

A specification is one JSON file that a program can check. Each term, requirement, state and decision in it has an ID, and each ID has
its own address here, such as PROJECT-001 REQ-004.

## Add yours

```text
specs/
  PROJECT-010/
    1.0.0.json
    1.0.0.approvals.json    when your policy asks for approvals
```

`PROJECT-001` and `PROJECT-002` are fictional examples. Remove them when you have yours.

A project made with `./aeion new` has a page, `operations/write-an-axiomspec`, that takes an agent from the rules of a repository to a
specification.

## Check it

```bash
docker compose exec core python AxiomSpec/axiom.py check /specs/PROJECT-010/1.0.0.json
```

A release that lacks an approval, or whose chain is broken, waits: write `programs` in the chat to read why. It is served once it passes.

## Take it into a project

This address is also the registry that aeion-template reads:

```bash
export AEION_REGISTRY=http://127.0.0.1:8700
tools/framework/spec list
tools/framework/spec pull PROJECT-010
```

Commit what `pull` writes. Agents then read the files of the project.

## Keep the history

On a team, `specs/` is best a Git repository of its own, with an owner per folder. Give its full path in `.env`, as `SPECS`. To publish a
release is to merge it, then `git pull` on this machine.

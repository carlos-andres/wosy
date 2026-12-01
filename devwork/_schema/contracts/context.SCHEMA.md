# Task context — schema

The contract every task `context.md` satisfies: the front matter of `task-doc.schema.json` and the
five body headings `gen-context` writes and reads. An interview writes it, the owner's approval freezes
it, and `spec.md` and `plan.md` follow under their own contracts in this folder. Regenerate the
vocabulary with the command at the bottom rather than trusting a list here.

Files are written in **English**, whatever language the session runs in.

## Skeleton

````markdown
---
# yaml-language-server: $schema=/Users/you/.devwork/_schema/task-doc.schema.json
kind: task-context
role: <one line: what a session opened on this task is for>
task_id: <the folder slug: a short name and the start date, e.g. feed-import-YYYYMMDD>
root: <absolute path of the task folder>
purpose: <the bounded objective, in one sentence>
goal: <what the task delivers, and how its result is shown>
entry_when: "<command, run in the task folder, that exits 0 when the work may start>"
done_when: "<command, run in the task folder, that exits 0 only when the task is done>"
route: [<first place to look: an absolute path, a library query or a table>, <second place>]
ledger: <absolute path of the task folder>/logbook.jsonl
created: <YYYY-MM-DD>
updated: <YYYY-MM-DD>
source_ref: <the interview that wrote this file, or the status.md it recreates>
---

# <task_id> — context

Marks: [V] measured by a command in this session, with the command or `file:line`; [I] inferred,
or the claim of another agent; [X] not measured, with the reason.

## What it is

<Two to four sentences: the entity, the system it lives in, and the symptom or the request.>

## Why

- [V] <the cause or the need, as a fact> (`<file:line>` or `<command>`)
- [I] <what is inferred from it, and from what>

## What for

<What changes, and for whom, when the task is done; how the result is shown.>

## Where we are

- [V] <the last verified state, with the command that shows it>
- [X] <what was not measured, and why>

## What is next

1. <the next step, as an action with its command>

- **<An open question, ending in a question mark?>** <Who answers it, and what it blocks.>
````

## Rules

### Front matter

- Keys in the order of the skeleton, which is the order of the schema. The ten required keys are
  kind, role, task_id, root, purpose, goal, ledger, created, updated and source_ref; an interview
  adds `entry_when`, `done_when` and `route`. Any other key must be a property of
  `task-doc.schema.json` (`ticket_ref`, `entity`, ...): the schema rejects the rest.
- `state`, `where_we_are`, `next_step` and `waiting_on` live in gate.json, not in the front matter:
  `task-protocol --set <task> <key> "<value>"` writes one. A context.md of the old shape that still
  carries them passes the schema and loads; every reader takes gate.json first.
- `purpose` is one sentence that the owner can read without the body. The retired key `para` fails both
  gates, and so does every other Spanish key. Absolute paths and dates; bump `updated` on a write.
- `entry_when` and `done_when` are shell commands, run in the task folder, that exit 0: a count, a
  diff, a test, a match on a `file:line`, never a sentence such as "works correctly". Run each one
  before the work: `done_when` must fail then. `task-protocol --phase` will not leave discovery
  without `entry_when`, and will not close a task unless `done_when` exits 0.
- Claude Code strips the front matter before the model reads it: a fact to act on goes in the body.

### Body

- The title, then the marks line, then the five headings in this order and spelled exactly:
  `What it is`, `Why`, `What for`, `Where we are`, `What is next`. `gen-context` writes them and
  `briefing-check` reads them by literal string. Add no other level-2 heading.
- The block between the two `gen-context` markers is regenerated on every run. Never edit it.
- The marks are defined in the line under the title, before the first fact that uses them. Every
  fact carries one: `[V]`, `[I]` or `[X]`.
- An open question stays open: a bold question under `What is next`, with who answers it and what
  it blocks, until the answer lands with its date and source. Never close one by assumption. A
  question a command can settle is not open: run the command.
- Under 200 lines. Point to a document rather than copying it.

### English

- A Spanish key, heading, value, sentence or quote fails the gate; a quote of the owner in Spanish goes only in a block quote, with its English translation in the line below.
- A tool or file name that is still Spanish goes in a code span until it is renamed.

## Gate

A file is done only when both steps pass, in this order:

1. `python3 -B /Users/you/.devwork/bin/lang-check <file>` exits 0. A finding is one line.
2. The session asks the owner the approval question. On his approval it runs
   `/Users/you/.devwork/bin/task-protocol --validate-context <task>` itself, which checks the front
   matter against `task-doc.schema.json` and freezes the file. The owner is never handed the line.

A rule here that the gate does not test is checked by hand: the heading order, the marks line, the
open questions, and that `done_when` fails before the work starts.

## Regenerate the vocabulary

It reads the task folders of both homes and prints counts only, never a file line.

```bash
python3 -I -c '
import re,glob,collections as C
fs=glob.glob("/Users/you/.devwork/tasks/*/context.md")+glob.glob("/Users/you/work/umbrella/.devwork/tasks/*/context.md")
tx=[open(f,encoding="utf-8",errors="replace").read() for f in fs]
k=C.Counter(m for t in tx for m in re.findall(r"^([a-z_]+):",t.split("\n---",1)[0],re.M))
h=C.Counter(m for t in tx for m in re.findall(r"^## (.+)$",t,re.M))
print(len(fs),"files");print("keys",k.most_common(30));print("headings",h.most_common(12))'
```

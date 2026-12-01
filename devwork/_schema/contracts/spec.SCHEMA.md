# Task spec — schema

The contract every task `spec.md` satisfies: the front matter of `spec-doc.schema.json` and the
headings of the override template `<umbrella>/.specify/templates/overrides/spec-template.md`. A
spec is written only after the owner closes the questions of `context.md` and gives the go for it.
Regenerate the vocabulary with the command at the bottom rather than trusting a list here.

Files are written in **English**, whatever language the session runs in.

## Skeleton

````markdown
---
# yaml-language-server: $schema=/Users/you/.devwork/_schema/spec-doc.schema.json
kind: task-spec
role: <one line: what this spec requires>
task_id: <the task folder slug>
project_id: <the world slug; delete the line when no world applies>
ticket_ref: <TICKET-1234, or null>
purpose: <the bounded objective of this spec, in one sentence>
created: <YYYY-MM-DD>
updated: <YYYY-MM-DD>
---

# Feature Specification: <FEATURE NAME>

**Input**: `<absolute path of the context.md this spec answers>`

Tag every fact [V] verified (with the command or file:line), [I] inferred, [X] not executed.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - <Brief Title> (Priority: P1)

<The journey in plain language: who (a customer, the owner, a pipeline) and what changes for them.>

**Why this priority**: <the value>

**Independent Test**: <one literal command, or the query or run that proves it>

**Acceptance Scenarios**:

1. **Given** <a state>, **When** <an action>, **Then** <an observable outcome>

---

### Edge Cases

- <a boundary or error case, with the data that shows it exists>

## Requirements *(mandatory)*

- **R01** <MUST or MUST NOT: the capability>. False when: <the observation>. Verified by: <plan node>.

### Key Entities *(include if data is involved)*

- **<table or entity>**: <what it holds>, described in `<absolute path of its schema card>`

## Success Criteria *(mandatory)*

- **SC-001**: <a measurable outcome, with its baseline today and the target>

## Out of Scope

- <what this task will not touch, and where it goes instead>

## Assumptions

- <the assumption>, falsified by <the observation>

## Clarifications
````

## Rules

### Front matter

- Keys in the order of the skeleton, which is the order of the schema. The seven required keys are
  kind, role, task_id, ticket_ref, purpose, created and updated. The schema also lists `project_id`
  and `supersedes` (absolute paths of the documents this spec replaces), and rejects the rest.
- `purpose` is one sentence. The retired key `para` fails both gates, as does every Spanish key.
  `ticket_ref` is a ticket key or `null`. Absolute paths and dates; bump `updated` on every write.

### Body

- The headings of the skeleton, in its order and spelled exactly, `*(mandatory)*` included. A
  mandatory section is never dropped; an optional one is dropped when empty.
- The `**Input**` line names `context.md` in a code span: `plan-graph` reads requirement ids from
  the spec and from every `.md` path in that line.
- Each requirement opens with its bold id, `- **R01**`: `plan-graph` finds ids by that form only,
  and a plan node cites them in its note. Each says when it is false and which node proves it.
- `NEEDS CLARIFICATION` marks a requirement that waits on the owner. It moves to `## Clarifications`
  with its answer and date, and the spec goes to the plan only after that.
- Every fact carries a mark, defined in the line under the title. Under 200 lines.

### English

- A Spanish key, heading, value, sentence or quote fails the gate; a quote of the owner in Spanish goes only in a block quote, with its English translation in the line below.

## Gate

A file is done only when both commands exit 0, in this order:

1. `python3 -B /Users/you/.devwork/bin/lang-check <file>`: a finding is one line.
2. `/Users/you/.devwork/bin/doc-gate <file>`: the front matter against `spec-doc.schema.json`.

A rule here that the gate does not test is checked by hand: the headings and their order, the
form of the requirement ids, and that every requirement can be false.

## Regenerate the vocabulary

It reads the task folders of both homes and prints counts only, never a file line.

```bash
python3 -I -c '
import re,glob,collections as C
tx=[open(f,encoding="utf-8",errors="replace").read() for f in glob.glob("/Users/you/.devwork/tasks/*/spec.md")+glob.glob("/Users/you/work/umbrella/.devwork/tasks/*/spec.md")]
k=C.Counter(m for t in tx for m in re.findall(r"^([a-z_]+):",t.split("\n---",1)[0],re.M))
h=C.Counter(m for t in tx for m in re.findall(r"^#{2,3} (.+)$",t,re.M))
print(len(tx),"files");print("keys",k.most_common(20));print("headings",h.most_common(15))'
```

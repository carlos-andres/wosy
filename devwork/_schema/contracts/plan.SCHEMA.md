# Task plan — schema

The contract every task `plan.md` satisfies: the front matter of `plan-doc.schema.json`, the
headings of `<umbrella>/.specify/templates/overrides/plan-template.md`, and the decision graph
`plan-graph` checks. A plan answers one `spec.md`, written only after the owner gives the go for it.
Regenerate the vocabulary with the command at the bottom rather than trusting a list here.

Files are written in **English**, whatever language the session runs in.

## Skeleton

````markdown
---
# yaml-language-server: $schema=/Users/you/.devwork/_schema/plan-doc.schema.json
kind: task-plan
role: <one line: the approach this plan takes>
task_id: <the task folder slug>
project_id: <the world slug; delete the line when no world applies>
ticket_ref: <TICKET-1234, or null>
spec: <absolute path of the spec.md this plan answers>
purpose: <the bounded objective of this plan, in one sentence>
created: <YYYY-MM-DD>
updated: <YYYY-MM-DD>
---

# Implementation Plan: <FEATURE>

**Spec**: `<absolute path of spec.md>` | **Graph**: the `yaml graph` block below

Marks: [V] verified, with the command or file:line; [I] inferred; [X] not executed, with the reason.

## Summary

<The main requirement of the spec and the technical approach, in three sentences at most.>

## Technical Context

**Repo(s)**: <the repos this plan touches>
**Runtime**: <the shim or variable that runs it, never a bare interpreter>
**Data touched**: <the tables, each with its schema card; read-only unless a node says otherwise>
**Testing**: <the exact command and its baseline today>
**Constraints**: <production read-only, the branch target, and the like>
**Unknowns**: <each one becomes a research node, or waits on a clarification>

## Constitution Check

- <a rule this plan touches>: <how the graph honours it>

## Decisions

- [V] <what was chosen, what was rejected, and why>

## Decision graph

```yaml graph
hypothesis:
  - id: H1
    claim: "<what must be true for this plan to be right>"
    falsified_if: "<the observation that kills it>"
    on_falsified: "<stop, and what to derive again>"
risks:
  - id: RK1
    severity: high
    what: "<the risk>"
    mitigation: "<the node or the gate that catches it>"
tasks:
  - id: T1
    name: <short name>
    kind: research
    phase: S1
    depends_on: []
    dispatch: builder
    effort: high
    do: "<the work, in the imperative>"
    touches: [<absolute path>]
    done_when: "<the pass condition, with the file:line where a fact decides it>"
    proof_cmd: "bash <absolute path of the proof script>"
    control: "<what must make the proof fail before the work>"
    on_fail: T1
    note: "reqs: R01; ctx: <n>k"
```

## Complexity Tracking

> Fill ONLY if the Constitution Check has a violation that must be justified.

| Violation | Why Needed | Simpler Alternative Rejected Because |
|-----------|------------|-------------------------------------|
````

## Rules

- Keys in the order of the skeleton, which is the order of the schema. The eight required keys are
  kind, role, task_id, ticket_ref, spec, purpose, created and updated; the schema also lists
  `project_id` and rejects the rest. `purpose` is one sentence; `para` and every Spanish key fail
  both gates. `spec` names an existing `spec.md`. Absolute paths and dates; bump `updated`.
- The headings of the skeleton, in its order and spelled exactly. Drop `## Complexity Tracking`
  when the Constitution Check has no violation. Every fact carries a mark, defined under the title.
- One `yaml graph` block of at most 15 task nodes; split the task beyond that. Each node carries
  `id`, `name`, `depends_on`, `done_when`, `proof_cmd`, `phase`, a `control` (what must make the
  proof fail) and a `note` with `reqs: R<nn>; ctx: <n>k`, each id a `- **R<nn>**` bullet of the
  spec. `kind` is research, change, verify, gate or synthesize; `effort` low to max.
- A `proof_cmd` exits non-zero when `done_when` is false, asserts a durable output (a file, a
  commit on a branch, a query result, never the working tree) and fails once before its work.
- Research and change never share a node, and a real run comes early. No status in the plan: the
  state is `plan-graph <plan> --run` plus `logbook.jsonl`; `tasks.md` comes from `--tasks`.
- A Spanish key, heading, value, sentence or quote fails the gate; a quote of the owner in Spanish goes only in a block quote, with its English translation in the line below.

## Gate

A file is done only when both commands exit 0, in this order:

1. `python3 -B /Users/you/.devwork/bin/lang-check <file>`: a finding is one line.
2. `/Users/you/.devwork/bin/doc-gate <file>`: the front matter against `plan-doc.schema.json`,
   then `/Users/you/work/umbrella/.devwork/bin/plan-graph <file>` on the graph.

A rule the gate does not test is checked by hand: the headings, and that each proof failed first.

## Regenerate the vocabulary

Counts only, over the task folders of both homes:

```bash
python3 -I -c '
import re,glob,collections as C
tx=[open(f,encoding="utf-8",errors="replace").read() for f in glob.glob("/Users/you/.devwork/tasks/*/plan.md")+glob.glob("/Users/you/work/umbrella/.devwork/tasks/*/plan.md")]
k=C.Counter(m for t in tx for m in re.findall(r"^([a-z_]+):",t.split("\n---",1)[0],re.M))
g=C.Counter(m for t in tx for b in re.findall(r"^```yaml graph\n(.*?)^```",t,re.S|re.M) for m in re.findall(r"^    ([a-z_]+):",b,re.M))
print(len(tx),"files");print("keys",k.most_common(20));print("node fields",g.most_common(20))'
```

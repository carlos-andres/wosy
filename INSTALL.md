# Installing wosy 3.1.1

macOS or Linux. The files are copied, not linked; there is no installer script.

Coming from 2.1.0: do not copy 3.1.1 over it. Read the upgrade notes of `CHANGELOG.md` first, then follow every step below.

## 1. Prerequisites

`bash` 5+, `python3` 3.9+, `jq`, `rg` (ripgrep), `fd`, `yq`, `check-jsonschema`, Go 1.21+ for `brain`, and `~/.local/bin` on `PATH`. `gitleaks` is recommended.

## 2. Back up your Claude home

```bash
cp -Rp ~/.claude ~/.claude.bak-$(date +%Y%m%d)
```

## 3. Point the files at your machine, then copy them

Coming from a 3.x release before 3.1.0, first remove the files that 3.1.0 replaces or no longer ships. A copy adds and overwrites files; it removes none.

```bash
rm -f ~/.claude/hooks/{dispatch-bash,validate-bash,skill-consistency,catalogue-loader}.sh \
  ~/.claude/hooks/{budget-record,qa-record}.py \
  ~/.devwork/bin/{audit-wiring,check-toolchain}.sh \
  ~/.devwork/bin/{protocolo,encuadre,grafo,encargo-check}
```

The last four names come back with the copy below, as alias links to `task-protocol`, `task-frame`, `graph-page` and `assignment-check`.

The tools carry absolute paths of the form `/Users/you/...` and call `/opt/homebrew/bin/python3`. Rewrite both in this clone, before copying (`git checkout .` undoes it):

```bash
rg -l -uu -e '/Users/you' -e '/opt/homebrew/bin/python3' claude devwork \
  | xargs sed -i.bak -e "s#/Users/you#$HOME#g" -e "s#/opt/homebrew/bin/python3#$(command -v python3)#g"
fd -u -t f -e bak . claude devwork -x rm
cp -Rp claude/. ~/.claude/
mkdir -p ~/.devwork && cp -Rp devwork/. ~/.devwork/
```

`claude/CLAUDE.md` replaces your own global file in that copy. Merge the two by hand when you already have one, and keep no Subagent classifier table in it: the classifier is `~/.claude/hooks/classifier.tsv`.

After the rewrite, paths under `$HOME/work/...` name an optional work area that `task-protocol`, `task-frame` and `briefing-check` read; set them to your own or leave them unused.

## 4. Wire the hooks

Merge `hooks`, `permissions` and `statusLine` from `claude/settings.example.json` into `~/.claude/settings.json`. Keep your own `env`, `model` and plugins. The example wires 11 hook scripts over 8 events:

- PreToolUse: `dispatch-bash.py` on Bash, `secret_guard.py`, `gate.py` and `orchestrator.py`
- PostToolUse: `secret_guard.py` on Bash, the output filter, and `round-record.py` on AskUserQuestion
- UserPromptSubmit: `secret_guard.py` and `anchor.py`
- SessionStart: `skill-consistency.py`, and `catalogue-loader.py` on startup and clear
- SubagentStart: `badge.py`; SubagentStop: `dispatch-record.py`
- Stop: `orchestrator.py`; SessionEnd: `session-audit.py`

`rtk-stage.py` and `validate-bash.py` are not wired on their own: `dispatch-bash.py` runs them as stages of `~/.claude/hooks/dispatch-bash.stages`, with `secret_guard.py` and `gate.py`. The `rtk-stage.py` stage is optional and passes when `rtk` is not installed. The task hooks do nothing in a session that is not bound to a task, except rule P90 of `orchestrator.py`.

## 5. Build brain

```bash
cd brain && go build -o "$HOME/.local/bin/brain" ./cmd/brain
```

## 6. Verify

```bash
for f in ~/.claude/hooks/*.py; do python3 -B -c 'import ast, sys; ast.parse(open(sys.argv[1]).read())' "$f" || echo "parse error: $f"; done
python3 ~/.claude/hooks/secret_guard.py self-test          # passed N   failed 0
python3 -I ~/.claude/hooks/validate-bash.test.py           # exit 0
~/.devwork/bin/task-protocol --selftest
~/.devwork/bin/ctx --selftest
brain version
```

The first line prints nothing when every hook parses. In a new Claude Code session, run a harmless `git push --dry-run`: `validate-bash.py` must refuse it. Dispatch a `general-purpose` subagent without `model: opus`: `secret_guard.py` must deny it.

## Customize

- `claude/hooks/classifier.tsv` is the owner's table. Change a row there, and keep an agent file under `~/.claude/agents/` for every agent a row names.
- `claude/hooks/pii_columns.txt` is an example subset. Generate yours from your own schema: `column<TAB>family`, one per line.
- `RTK.md` matters only if you use the rtk command proxy; add `@RTK.md` to `CLAUDE.md` then.

## Uninstall

Restore the backup from step 2 and remove `~/.devwork` and `~/.local/bin/brain`.

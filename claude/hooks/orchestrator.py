#!/usr/bin/env python3
"""orchestrator.py: the orchestrator protocol of a task-bound session (harness v2 R30; research/close/30-protocol-steps.tsv).

PreToolUse on Bash, and Stop. One function per approved row, named by its id. The deny row P90 exits 2 with the reason
on stderr. The warn row P84 never changes the decision: Stop gets a top-level systemMessage. An unbound session is
judged by the UNBOUND rules only; the binding lookup is anchor.py's (gate.py's). It fails open: bad input exits 0 with
one line on stderr, and a rule that raises is skipped with one line on stderr while every other rule still judges the
call. The home is $CLAUDE_CONFIG_DIR, else the home holding this file; classifier.tsv and anchor.py sit in its hooks/.
"""
import json, os, re, shlex, sys

TRIAL_NAMES = ("trial", "ensayo")  # old name, kept for one cycle

sys.dont_write_bytecode = True
HOME = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOOKS = os.path.join(HOME, "hooks")
CONTEXT_CUT = 450000  # about 45 % of a 1M window, the cut point of protocol section 8 step 7
SEPS = set("&|;()")
ASSIGN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
# Words that run the command after them, with the options of each that take the next word as their value.
WRAP = {"env": {"-u", "--unset", "-C", "--chdir", "-S", "--split-string"}, "sudo": {"-u", "-g", "-h", "-p", "-C", "-D", "-r",
        "-t", "-U"}, "xargs": {"-I", "-J", "-L", "-n", "-P", "-s", "-E", "-d", "-a", "-R", "-S"}, "nice": {"-n"},
        "timeout": {"-s", "-k", "--signal", "--kill-after"}, "time": {"-o", "-f"}, "exec": {"-a"},
        **dict.fromkeys(("rtk", "proxy", "command", "nohup", "builtin", "!", "{", "if", "then", "do", "else", "elif", "while",
                         "until"), set())}


# The v1 parser is pre2's, kept verbatim but for the _v1 names.
def unheredoc_v1(cmd):
    """The command with heredoc bodies removed: their lines are data, not commands."""
    out, lines, i = [], cmd.split("\n"), 0
    while i < len(lines):
        out.append(lines[i])
        ends = re.findall(r"<<-?\s*['\"]?([A-Za-z_][A-Za-z0-9_]*)['\"]?", lines[i])
        i += 1
        for e in ends:
            while i < len(lines) and lines[i].strip() != e:
                i += 1
            i += 1
    return "\n".join(out)


def segments_v1(cmd):
    """The word lists of each simple command, line by line; heredoc bodies, comments and redirection targets are dropped,
    and the body of a backtick pair is judged as a command line of its own."""
    segs = []
    for line in unheredoc_v1(cmd).split("\n"):
        for part in [line] + re.findall(r"`([^`]*)`", line):
            segs += line_segments(part)
    return segs


def uncomment(line):
    """The line up to its comment: an unquoted # at the start of a word. A # in quotes or inside a word is text."""
    quote, prev, i = None, " ", 0
    while i < len(line):
        ch = line[i]
        if quote:
            if ch == quote:
                quote = None
            elif ch == "\\" and quote == '"':
                i += 1
        elif ch == "\\":
            i += 1
        elif ch in "'\"":
            quote = ch
        elif ch == "#" and (prev.isspace() or prev in ";&|()<>"):
            return line[:i]
        prev = line[i] if i < len(line) else prev
        i += 1
    return line


def line_segments(line):
    line = uncomment(line)
    try:
        lex = shlex.shlex(line, posix=True, punctuation_chars=True)
        lex.whitespace_split, lex.commenters = True, ""
        toks = list(lex)
    except ValueError:
        # Unbalanced quotes: a plain split on whitespace and separators still shows the command words.
        toks = re.findall(r"[;&|()<>]+|[^\s;&|()<>]+", line)
    segs, cur, skip = [], [], False
    for tok in toks:
        if tok and set(tok) <= SEPS | {"<", ">"}:
            if "<" in tok or ">" in tok:
                skip = True
            else:
                segs.append(cur)
                cur = []
            continue
        if skip:
            skip = False
        else:
            cur.append(tok)
    return [s for s in segs + [cur] if s]


def head(w):
    """The words from the command itself on, past VAR=value, wrappers, their options and a timeout duration; a lookup such
    as `command -v rm` runs nothing and yields no words."""
    i, opts, duration = 0, None, False
    while i < len(w):
        x = w[i]
        if x == "command" and w[i + 1:i + 2] and w[i + 1][:2] in ("-v", "-V"):
            return []
        if x in WRAP:
            opts, duration = WRAP[x], x == "timeout"
        elif opts is not None and x in opts:
            i += 1
        elif not ASSIGN.match(x) and not (opts is not None and x.startswith("-")):
            if not (duration and re.fullmatch(r"\d+(\.\d+)?[smhd]?", x)):
                break
            duration = False
        i += 1
    return w[i:]


class Ctx:
    def __init__(self, ev):
        self.ev = ev
        self.inp = ev.get("tool_input") if isinstance(ev.get("tool_input"), dict) else {}
        self.tp = ev.get("transcript_path") if isinstance(ev.get("transcript_path"), str) else ""
        self.segs = [head(s) for s in segments_v1(self.inp.get("command") or "")] if ev.get("tool_name") == "Bash" else []


def rule_P90(c):
    for w in c.segs:
        a = w[1:w.index("--")] if "--" in w else w[1:]
        if not (w and os.path.basename(w[0]) in ("claude", *TRIAL_NAMES) and {"-p", "--print"} & set(a)) or "--help" in a:
            continue
        model = any(x == "--model" and "".join(a[i + 1:i + 2])[:1] not in ("", "-") or x.startswith("--model=") and x[8:]
                    for i, x in enumerate(a))
        if "--strict-mcp-config" not in a or not model:
            return ("deny", "a one-shot call without --strict-mcp-config and a model sends every MCP tool schema inline "
                            "(it can cost hundreds of thousands of uncached tokens per call). Add "
                            f"`--strict-mcp-config --model <row model>` from {os.path.join(HOOKS, 'classifier.tsv')}.")
    return None


def rule_P84(c):
    """Warn once per session, on Stop, when the last main turn passes CONTEXT_CUT tokens of context."""
    tp, sid = c.tp, re.sub(r"[^A-Za-z0-9_-]", "", str(c.ev.get("session_id")))
    marker = os.path.join(HOME, "state", f"orchestrator-P84-{sid}")
    if os.path.exists(marker) or not os.path.isfile(tp):
        return None
    with open(tp, "rb") as f:
        f.seek(max(0, os.path.getsize(tp) - 4000000))
        tail = f.read().decode("utf-8", "replace").splitlines()
    for line in reversed(tail):
        try:
            d = json.loads(line)
        except ValueError:
            continue
        u = (d.get("message") or {}).get("usage") if d.get("type") == "assistant" and not d.get("isSidechain") else None
        if isinstance(u, dict):
            used = sum(int(u.get(k) or 0) for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
            if used <= CONTEXT_CUT:
                return None
            os.makedirs(os.path.dirname(marker), exist_ok=True)
            open(marker, "w").write(f"{used}\n")
            return ("warn", f"the last turn used {used:,} context tokens, past {CONTEXT_CUT:,}. A clean cut is due: close "
                            "the phase, write the handoff and continue in a fresh session.")
    return None


RULES = {  # rule id: the tools it judges, one line per rule, run in this order
    "P84": ("Stop",),
    "P90": ("Bash",),
}
UNBOUND = {"P90"}  # the rules that also judge an unbound session


def main():
    ev = json.loads(sys.stdin.read())
    if not isinstance(ev, dict):
        raise ValueError("stdin holds no JSON object")
    sys.path.insert(0, HOOKS)
    from anchor import state
    st = state(ev.get("session_id"))
    hook = ev.get("hook_event_name")
    bound = bool(st) and not st["error"]
    if hook not in ("PreToolUse", "Stop"):
        return
    tool = "Stop" if hook == "Stop" else ev.get("tool_name")
    c, deny, warn = Ctx(ev), [], []
    for rid, tools in RULES.items():
        if tool not in tools or not (bound or rid in UNBOUND):
            continue
        try:
            got = globals()[f"rule_{rid}"](c)
        except Exception as e:
            print(f"orchestrator: rule {rid} not judged, {type(e).__name__}: {' '.join(str(e).split())[:200]}", file=sys.stderr)
            continue
        if got:
            (deny if got[0] == "deny" else warn).append(f"[{rid}] {got[1]}")
    if deny:
        print("BLOCKED by orchestrator " + "\nBLOCKED by orchestrator ".join(deny), file=sys.stderr)
        sys.exit(2)
    if warn:
        print(json.dumps({"systemMessage": "\n".join("orchestrator warning " + x for x in warn)}))


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as e:
        print(f"orchestrator: not judged, {type(e).__name__}: {' '.join(str(e).split())[:300]}", file=sys.stderr)
    sys.exit(0)

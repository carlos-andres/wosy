#!/opt/homebrew/bin/python3
"""SessionStart hook: inject the wosy catalogue from the brain store (port of catalogue-loader.sh).

Fires on source startup or clear, walks up from the event cwd to the nearest .devwork/, follows
wosy.yml `hub:`, and runs `brain query` from the hub parent. Above 2,000 tokens (chars/4) it injects
nothing and says so on stderr. Test form: catalogue-loader.py --print <dir>."""
import json
import os
import re
import subprocess
import sys

CEILING = 2000
# BSD sed [[:space:]] under en_US.UTF-8, measured: Python isspace() minus U+001C..U+001F and U+0085
SPACE = "\t\v\f\r   " + "".join(map(chr, range(0x2000, 0x200B))) + "    　"
HUB_LINE = re.compile(f"[{re.escape(SPACE)}]*hub:[{re.escape(SPACE)}]*")
JSON_SPACE = re.compile(r"[ \t\n\r]*")
HIGH = re.compile("[\ud800-\udbff]")
LOW = re.compile("[\udc00-\udfff]")
FALLBACK_BRAIN = "/Users/you/.local/bin/brain"
SQL_WORLDS = "SELECT printf('  %-12s %s', id, root_path) FROM project ORDER BY id"
SQL_TERMS = "SELECT group_concat(term, ', ') FROM (SELECT DISTINCT term FROM synonym ORDER BY 1)"
SQL_FAMS = ("SELECT group_concat(n, ' · ') FROM (SELECT count(DISTINCT to_id)||' '||substr(to_id,1,instr(to_id,':')-1)||'s' AS n "
            "FROM edge WHERE rel='about' AND instr(to_id,':')>0 GROUP BY substr(to_id,1,instr(to_id,':')-1))")
SQL_SHAPE = ("SELECT (SELECT count(*) FROM edge)||' edges · '||(SELECT count(*) FROM lesson)||' lessons · '"
             "||(SELECT count(*) FROM ruled_out)||' ruled_out · '||(SELECT count(*) FROM query_pointer)||' query pointers'")


def say(line, msg):
    sys.stderr.write(f"{sys.argv[0]}: line {line}: {msg}\n")


def fail(msg):
    say(18, msg)
    sys.exit(1)


def block(tokens):
    sys.stderr.write(f"catalogue-loader: {tokens} tokens > {CEILING} ceiling (srs A2); nothing injected\n")
    sys.exit(0)


def subst(text, line):
    """What bash $(...) keeps: NUL bytes dropped with its warning, trailing newlines stripped."""
    if "\0" in text:
        say(line, "warning: command substitution: ignored null byte in input")
        text = text.replace("\0", "")
    return text.rstrip("\n")


def has_high(v):
    if isinstance(v, str):
        return bool(HIGH.search(v))
    if isinstance(v, dict):
        return any(has_high(k) or has_high(x) for k, x in v.items())
    return isinstance(v, list) and any(map(has_high, v))


def jq_field(text, key):
    """`jq -r '.key // empty'` over a stream of JSON values; a parse error keeps what came before it."""
    dec, out, i = json.JSONDecoder(), [], 1 if text.startswith("﻿") else 0
    while True:
        i = JSON_SPACE.match(text, i).end()
        if i == len(text):
            break
        try:
            v, i = dec.raw_decode(text, i)
        except (ValueError, RecursionError):
            break
        # jq refuses a high surrogate escape with no low one after it, and turns a lone low one into U+FFFD
        if has_high(v):
            break
        x = v.get(key) if isinstance(v, dict) else None
        if x is not None and x is not False:
            out.append(LOW.sub("�", x) if isinstance(x, str) else json.dumps(x, indent=2, ensure_ascii=False))
    return "".join(s + "\n" for s in out)


def brain_path():
    if os.environ.get("BRAIN_BIN"):
        return os.environ["BRAIN_BIN"]
    # bash `command -v`: first executable; else the first non-executable file met, unless that was a folder
    lose = None
    for p in os.environ.get("PATH", "").split(":"):
        f = (p or ".") + "/brain"
        if os.path.isfile(f) and os.access(f, os.X_OK):
            return f
        if lose is None and os.path.exists(f):
            lose = f
    return lose if lose and not os.path.isdir(lose) else FALLBACK_BRAIN


def q(brain, base, sql, line):
    """(cd base && brain query sql 2>/dev/null | sed '1d;$d') inside $(...)."""
    if not base:
        say(40, "cd: null directory")
        return ""
    here = os.getcwd()
    try:
        os.chdir(base)
    except OSError as e:
        say(40, f"cd: {base}: {e.strerror}")
        return ""
    try:
        out = subprocess.run([brain, "query", sql], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL).stdout
    except OSError:
        out = b""
    finally:
        os.chdir(here)
    lines = out.split(b"\n")
    if lines[-1] == b"":
        lines.pop()
    return subst(b"".join(l + b"\n" for l in lines[1:-1]).decode("utf-8", "surrogateescape"), line)


def utc_stamp():
    try:
        out = subprocess.run(["date", "-u", "+%Y-%m-%dT%H:%MZ"], stdout=subprocess.PIPE).stdout
    except OSError:
        say(47, "date: command not found")
        out = b""
    return subst(out.decode("utf-8", "surrogateescape"), 47)


def main():
    brain = brain_path()
    if sys.argv[1:2] == ["--print"]:
        if len(sys.argv) < 3 or not sys.argv[2]:
            fail("2: dir")
        cwd, source, print_only = sys.argv[2], "startup", True
    else:
        data = subst(sys.stdin.buffer.read().decode("utf-8", "replace"), 21)
        cwd, source, print_only = subst(jq_field(data, "cwd"), 22), subst(jq_field(data, "source"), 23), False
    if not cwd or source not in ("startup", "clear"):
        return

    devwork, d = "", cwd[:-1] if cwd.endswith("/") else cwd
    while d and d != "/":
        if os.path.isdir(d + "/.devwork"):
            devwork = d + "/.devwork"
            break
        parent = d[:d.rfind("/")] if "/" in d else d
        if parent == d:
            break
        d = parent
    if not devwork:
        return
    try:
        wosy = open(devwork + "/wosy.yml", "rb").read().decode("utf-8", "surrogateescape")
    except OSError:
        wosy = ""
    hub = next((h for l in wosy.split("\n") for m in [HUB_LINE.match(l)] if m
                for h in [l[m.end():].rstrip(SPACE)] if h), "")
    if not (hub and os.path.isdir(hub)):
        hub = devwork
    hub = hub[:-1] if hub.endswith("/") else hub
    if not os.access(brain, os.X_OK):
        return

    base = hub[:-len("/.devwork")] if hub.endswith("/.devwork") else hub
    worlds = q(brain, base, SQL_WORLDS, 41)
    if not worlds:
        return
    terms = q(brain, base, SQL_TERMS, 43)
    fams = q(brain, base, SQL_FAMS, 44)
    shape = q(brain, base, SQL_SHAPE, 45)

    ctx = f"""[catalogue-loader] wosy catalogue, generated {utc_stamp()} from {hub}/brain.db. Nothing below is project knowledge; resolve a world first (srs A3).
worlds, one line each (brain project ids):
{worlds}
terms that locate (synonym): {terms or "none"}
nodes reachable by about: {fams or "none"} · store: {shape}
read protocol: before you open a master.md, a flow or code, run `brain pallet <term>` with the world id or a synonym term you were given. It returns one gated JSON pallet: the pointer set over the five layers, the five fields, and the gaps named. A term it does not know is refused (exit 1). For a ticket key or a merchant id run `brain query "SELECT from_id, rel, to_id FROM edge WHERE to_id='ticket:<KEY>' OR to_id='merchant:<ID>'"` and pallet the world it points at. Read-only SQL: `brain query "<SELECT>"`. What no query answers is for the interview."""

    tokens = len(ctx) // 4
    if tokens > CEILING:
        block(tokens)
    if print_only:
        sys.stdout.buffer.write((ctx + "\n").encode("utf-8", "surrogateescape"))
        sys.stderr.write(f"-- {tokens} tokens\n")
        return
    text = ctx.encode("utf-8", "surrogateescape").decode("utf-8", "replace")
    out = {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": text}}
    # jq escapes DEL, json.dumps does not; every other byte of the two encoders matches (measured)
    sys.stdout.buffer.write((json.dumps(out, ensure_ascii=False, separators=(",", ":")).replace("\x7f", "\\u007f") + "\n").encode())


if __name__ == "__main__":
    main()

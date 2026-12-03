#!/opt/homebrew/bin/python3
"""Bash stage: `rtk hook claude`, with its rewrite kept only for a simple command that rtk took whole.

rtk 1.3.0 reads `F=<dir>/task; ... $F` as a command and rewrites it to `rtk F=...`, so the shell never
sets F; and a rewrite of a segment inside a compound command (`cd x && rtk git status`) costs auto mode
its verdict. So the rewrite is kept only for a command with no unquoted ; & | or newline that does not
begin with an assignment, and only when the rewrite begins with `rtk `. Exit code and stderr of rtk pass
through unchanged; no rtk on PATH is a silent pass, as the optional `?rtk` stage line was."""
import json
import re
import shlex
import shutil
import subprocess
import sys


def command(text):
    try:
        c = json.loads(text)
        c = c.get("tool_input", c.get("hookSpecificOutput", {}).get("updatedInput", {})).get("command")
    except (ValueError, AttributeError):
        return None
    return c if isinstance(c, str) else None


def simple(c):
    """True for one command, no assignment first, that is not git history: the plain output of git log, show, blame
    and shortlog reaches the people mask of secret_guard.py, and rtk's does not."""
    lex = shlex.shlex(c, posix=True, punctuation_chars=";&|\n")
    lex.whitespace, lex.whitespace_split = " \t\r", True
    try:
        toks = list(lex)
    except ValueError:
        return False
    if any(t and set(t) <= set(";&|\n") for t in toks) or re.match(r"\s*[A-Za-z_][A-Za-z0-9_]*=", c):
        return False
    i = 1
    while toks[:1] == ["git"] and i < len(toks) and toks[i].startswith("-"):
        i += 2 if toks[i] in ("-C", "-c", "--git-dir", "--work-tree", "--namespace") else 1
    return not (toks[:1] == ["git"] and toks[i:i + 1] and toks[i] in ("log", "show", "blame", "shortlog"))


event = sys.stdin.buffer.read()
rtk = shutil.which("rtk")
if not rtk:
    sys.exit(0)
r = subprocess.run([rtk, "hook", "claude"], input=event, capture_output=True)
sys.stderr.buffer.write(r.stderr)
old, new = command(event) or "", command(r.stdout)
if r.returncode != 0 or new is None or new.startswith("rtk ") and simple(old):
    sys.stdout.buffer.write(r.stdout)
sys.exit(r.returncode)

#!/opt/homebrew/bin/python3
"""Toolchain inventory: exit 0 when every required tool resolves on PATH, else 1 after the install line.

Presence follows bash `command -v`: nothing is run, so no database client is ever invoked."""
import os
import pwd
import re
import stat
import sys

# name | brew formula | tier | why, tied to a measurement
ROWS = [
    "jq|jq|required|Reads the 873 JSONL transcripts and every judge event log. Used by every instrument here.",
    "rg|ripgrep|required|The search path for the whole corpus. The bare grep in a Claude call is ugrep with ignore-file semantics, so rg is the one with predictable flags.",
    "fd|fd|required|File discovery. The corpus miner walks 27 project directories with it.",
    "python3|python@3.14|required|Every checker under bin/protocol/ is python3 or bash. check-closures.py, check-ledger.py, check-decides.py.",
    "sqlite3|sqlite|required|The archaeologist's index. 873 transcripts indexed once answers 'was this command already run' in one query instead of 36 reconstruction calls. Keg-only: confirm it is on PATH.",
    "pandoc|pandoc|required|Markdown to AST. The closure checker produced a false positive on 2026-09-16 because a quoted strike-through inside backticks parsed as a real closure. An AST makes that a type check instead of a regex guess.",
    "difft|difftastic|required|Structural diff. Inserting text into dist/schema.md on 2026-09-16 moved every line below it and silently broke every schema.md:N citation. difft reports value changes without line-move noise.",
    "lychee|lychee|candidate|External URL checker only. Measured 2026-09-16: it finds 0 links in COMPASS.md because this corpus cites paths in backticked code spans, not markdown link syntax. It is NOT the path checker. pandoc reads code spans and is.",
    "check-jsonschema|check-jsonschema|useful|Turns the 8-key frontmatter envelope from 144 lines of bash regex into a declared schema. done_when 3 needs the validation layer under 500 lines and it sits at 1574.",
    "watchexec|watchexec|useful|Runs the startup chain on save. CLAUDE.md states hooks are deterministic and advice is not, and the chain went red once today for a citation added without declaring it.",
    "yq|yq|useful|Frontmatter is YAML. The 8-key envelope check reads it.",
    "qsv|qsv|useful|The hole catalogue and the coverage table are CSV-shaped and large.",
    "sd|sd|useful|Literal find-and-replace. sed BSD flags differ from GNU and that has cost repairs here.",
    "delta|git-delta|useful|Readable diffs when reviewing a document change.",
    "bat|bat|useful|Paged reads with syntax, cheaper than dumping a file into context.",
    "hyperfine|hyperfine|useful|Required by the measurement rule: measure the old version warm, first run discarded. The 7.05s per-turn baseline was taken that way.",
    "tokei|tokei|useful|Line counts by language. done_when 3 measures the validation layer and wc -l over a glob is fragile.",
    "fzf|fzf|useful|Interactive selection when the conductor must pick from many task folders.",
    "uv|uv|useful|Fast python environments if any instrument grows a dependency.",
    "duckdb|duckdb|candidate|Queries JSONL in place with SQL, no index build. The alternative to sqlite3 for one-off archaeology.",
    "fastgron|fastgron|useful|C++ reimplementation of gron. On the 873-file corpus the size difference matters, so the archaeologist calls this one.",
    "gron|gron|useful|Flattens JSON to greppable lines. Makes rg usable on transcripts without writing a jq expression first.",
    "mlr|miller|candidate|Record-stream processing. The hole catalogue is a record stream.",
    "jd|jd|candidate|Structural JSON diff. difft covers text, this covers the judge event logs.",
    "ast-grep|ast-grep|candidate|Structural search in code, for when rg patterns stop being enough.",
]

# What bash 5.3 uses when PATH is unset.
DEFAULT_PATH = "/usr/local/bin:/usr/local/sbin:/usr/bin:/usr/sbin:/bin:/sbin:."
ENV = os.environ
POSIX = "POSIXLY_CORRECT" in ENV or "POSIX_PEDANTIC" in ENV or "posix" in ENV.get("SHELLOPTS", "").split(":")


def out(text):
    sys.stdout.buffer.write((text + "\n").encode("utf-8"))


def fail(text):
    out(text)
    sys.exit(1)


def tilde(folder):
    """Bash expands a leading ~ in each PATH element, outside posix mode; a failed expansion stays literal."""
    if POSIX or not folder.startswith("~"):
        return folder
    user, slash, rest = folder[1:].partition("/")
    home = None
    if user == "":
        home = ENV["HOME"] if "HOME" in ENV else pwd.getpwuid(os.getuid()).pw_dir
    elif user == "+":
        home = os.getcwd()
    elif user == "-":
        old = ENV.get("OLDPWD")
        home = old if old is not None and os.path.isdir(old) else None
    elif re.fullmatch(r"[+-]?[0-9]+[ \t]*", user):
        # A fresh shell's directory stack holds only the working folder: index 0 from either end.
        home = os.getcwd() if int(user.strip(" \t")) == 0 else None
    else:
        try:
            home = pwd.getpwnam(user).pw_dir
        except KeyError:
            pass
    return folder if home is None else home + slash + rest


def resolves(name):
    """`command -v` takes the first existing non-directory, executable or not; an empty element is the working folder."""
    for folder in ENV.get("PATH", DEFAULT_PATH).split(":"):
        try:
            mode = os.stat(os.path.join(tilde(folder or "."), name)).st_mode
        except OSError:
            continue
        if not stat.S_ISDIR(mode):
            return True
    return False


def main():
    out("%-10s %-8s %-14s %s" % ("TOOL", "STATUS", "FORMULA", "WHY"))
    out("-" * 72)
    missing_required, missing_optional = [], []
    for row in ROWS:
        name, formula, tier, why = row.split("|", 3)
        status = "OK"
        if not resolves(name):
            status = "MISSING"
            (missing_required if tier == "required" else missing_optional).append(formula)
        out("%-10s %-8s %-14s %s" % (name, status, formula, why[:96]))
    out("")
    if missing_required:
        out("REQUIRED missing — the design depends on these:")
        out("  brew install " + " ".join(missing_required))
    if missing_optional:
        out("OPTIONAL missing — install what the next measurement asks for, not all of it:")
        out("  brew install " + " ".join(missing_optional))
    if missing_required:
        fail("TOOLCHAIN INCOMPLETE")
    out("TOOLCHAIN OK — every required tool resolves.")


main()

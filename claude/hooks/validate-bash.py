#!/opt/homebrew/bin/python3
"""PreToolUse hook for Bash: block dangerous commands. Exit 0 allows, exit 2 blocks with the reason on stderr.

Python port of validate-bash.sh. It keeps the decisions of the tools the shell version ran: jq's input
stream, the C library's character classes, grep's line-by-line matching and bash's pathname expansion."""
import decimal
import functools
import json
import locale
import math
import os
import re
import shlex
import sys

SPACE = r" \t\n\v\f\r\xa0  -     　"
SPACES = frozenset(" \t\n\v\f\r\xa0     　") | {chr(c) for c in range(0x2000, 0x200B)}
COLL = functools.cmp_to_key(locale.strcoll)
LIBC = None


def block(reason):
    sys.stderr.write(f"BLOCKED by validate-bash: {reason}\n")
    sys.exit(2)


def ere(p, flags=0):
    """A POSIX ERE as grep, sed and bash read it here, for text passed through words()."""
    p = p.replace("[:space:]", SPACE).replace("[:alnum:]", "0-9A-Za-zé").replace(r"\s", f"[{SPACE}]")
    # BSD grep's \b also holds at both ends of a line, whatever character stands there.
    return re.compile(p.replace(r"\b", r"(?:\b|^|$)"), flags)


def words(s):
    """Each non-ASCII character becomes what the C library's [[:alnum:]] and [[:space:]] see in it."""
    if s.isascii():
        return s
    return "".join(c if c < "\x80" or c in SPACES else "é" if LIBC.iswalnum(ord(c)) else "\x01" for c in s)


def grep(p, text, flags=0):
    rx = ere(p, flags) if isinstance(p, str) else p
    return any(rx.search(line) for line in text.split("\n"))


def substituted(text, line):
    """What bash keeps of a $(...) result: NUL bytes dropped with a warning, trailing newlines cut."""
    if "\x00" in text:
        sys.stderr.write(f"{sys.argv[0]}: line {line}: warning: command substitution: ignored null byte in input\n")
    return text.replace("\x00", "").rstrip("\n")


class Num(str):
    pass


NUM = re.compile(r"[+-]?(?:(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?|(?i:inf|infinity|s?nan0*))\Z")
ESC = {'"': '"', "\\": "\\", "/": "/", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t"}
HEX4 = re.compile(r"[0-9a-fA-F]{4}")
PLAIN = re.compile(r'[^"\\\x00-\x1f]*')
BLANK = re.compile(r"[ \t\r\n]*")
TOKEN = re.compile(r'[^ \t\r\n\[\]{}:,"]*')
STACK = 10000


def jq_values(text):
    """Each JSON value of the stream as jq 1.8 reads it, with the index of the character after it."""
    n, out = len(text), []

    def string(i):
        buf, i = [], i + 1
        while True:
            m = PLAIN.match(text, i)
            buf.append(m.group())
            i = m.end()
            if i >= n or text[i] < " ":
                raise ValueError
            if text[i] == '"':
                return "".join(buf), i + 1
            e = text[i + 1:i + 2]
            if e in ESC:
                buf.append(ESC[e])
                i += 2
                continue
            if e != "u" or not HEX4.fullmatch(text, i + 2, i + 6):
                raise ValueError
            u, i = int(text[i + 2:i + 6], 16), i + 6
            if 0xD800 <= u < 0xDC00:
                lo = int(text[i + 2:i + 6], 16) if text[i:i + 2] == "\\u" and HEX4.fullmatch(text, i + 2, i + 6) else 0
                if not 0xDC00 <= lo < 0xE000:
                    raise ValueError
                u, i = 0x10000 + ((u - 0xD800) << 10) + (lo - 0xDC00), i + 6
            elif 0xDC00 <= u < 0xE000:
                u = 0xFFFD
            buf.append(chr(u))

    def value(i, depth):
        c = text[i] if i < n else ""
        if c in "{[":
            # jq's parser stack holds each open container, and an object's key while its value is read.
            if depth >= STACK:
                raise ValueError
            close, box = ("}", {}) if c == "{" else ("]", [])
            i = BLANK.match(text, i + 1).end()
            if i < n and text[i] == close:
                return box, i + 1
            while True:
                if close == "}":
                    if i >= n or text[i] != '"':
                        raise ValueError
                    k, i = string(i)
                    i = BLANK.match(text, i).end()
                    if i >= n or text[i] != ":":
                        raise ValueError
                    box[k], i = value(BLANK.match(text, i + 1).end(), depth + 2)
                else:
                    v, i = value(i, depth + 1)
                    box.append(v)
                i = BLANK.match(text, i).end()
                if i < n and text[i] == ",":
                    i = BLANK.match(text, i + 1).end()
                elif i < n and text[i] == close:
                    return box, i + 1
                else:
                    raise ValueError
        if c == '"':
            return string(i)
        j = TOKEN.match(text, i).end()
        tok = text[i:j]
        if tok in ("true", "false", "null"):
            return {"true": True, "false": False, "null": None}[tok], j
        if NUM.match(tok):
            return Num(tok), j
        raise ValueError

    i = 1 if text.startswith("﻿") else 0
    while (i := BLANK.match(text, i).end()) < n:
        v, i = value(i, 0)
        out.append((v, i))
    return out


def kind(v):
    if isinstance(v, Num):
        return "number"
    return {str: "string", list: "array", bool: "boolean", dict: "object"}[type(v)]


def number(t):
    try:
        d = decimal.Decimal(t)
    except decimal.InvalidOperation:
        # An exponent past decNumber's range: jq prints the largest double, or a zero.
        neg = "-" if t.startswith("-") else ""
        return neg + ("0E-1147483646" if re.search(r"[eE]-", t) else "1.7976931348623157e+308")
    if d.is_nan():
        return "null"
    return ("-" if d < 0 else "") + "1.7976931348623157e+308" if d.is_infinite() else str(d)


def dump(v, ind):
    if isinstance(v, (dict, list)):
        if not v:
            return "{}" if isinstance(v, dict) else "[]"
        pad = " " * (ind + 2)
        items = [f"{pad}{dump(k, 0)}: {dump(x, ind + 2)}" for k, x in v.items()] if isinstance(v, dict) else [pad + dump(x, ind + 2) for x in v]
        return ("{\n" if isinstance(v, dict) else "[\n") + ",\n".join(items) + "\n" + " " * ind + ("}" if isinstance(v, dict) else "]")
    if isinstance(v, Num):
        return number(v)
    if isinstance(v, str):
        return json.dumps(v, ensure_ascii=False).replace("\x7f", "\\u007f")
    return {True: "true", False: "false", None: "null"}[v]


def jq(values, path, text=None):
    """jq -r '.a.b // empty': the text it prints, and whether its last input failed. With text, errors are reported."""
    out, failed, lines, seen_to = [], False, 0, 0
    for v, end in values:
        for key in path:
            if isinstance(v, dict):
                v = v.get(key)
            elif v is not None:
                if text is not None:
                    # jq hands a value over when it reads the character after it, so that newline counts.
                    lines, seen_to = lines + text.count("\n", seen_to, end + 1), max(seen_to, end + 1)
                    sys.stderr.write(f'jq: error (at <stdin>:{lines}): Cannot index {kind(v)} with string ("{key}")\n')
                failed = True
                break
        else:
            failed = False
            if v is not None and v is not False:
                out.append((number(v) if isinstance(v, Num) else v if isinstance(v, str) else dump(v, 0)) + "\n")
    return "".join(out), failed


def pwd():
    p = os.environ.get("PWD", "")
    try:
        if p.startswith("/") and os.path.samefile(p, "."):
            return p
    except OSError:
        pass
    return os.getcwd()


STAR = object()


def gmatch(toks, s):
    ti = si = 0
    star = mark = -1
    while si < len(s):
        t = toks[ti] if ti < len(toks) else None
        if t is STAR:
            star, mark, ti = ti, si, ti + 1
        elif t == s[si]:
            ti, si = ti + 1, si + 1
        elif star >= 0:
            mark += 1
            ti, si = star + 1, mark
        else:
            return False
    return all(t is STAR for t in toks[ti:])


def expand(word):
    """A superset of bash's pathname expansion of one unquoted word: dot files need a literal dot, no match keeps the word.
    A component with ?, [ or a backslash, or with * and a non-ASCII character, stands for every name in its folder and
    for the word itself: bash's classes, collation and precomposed names are not copied."""
    comps = word.split("/")
    if not any(c in "*?[\\" for c in word):
        return [word]
    paths, every = [""], False
    for n, comp in enumerate(comps):
        last, found = n == len(comps) - 1, []
        anything = any(c in "?[\\" for c in comp) or ("*" in comp and not comp.isascii())
        every |= anything
        toks = [STAR if c == "*" else c for c in comp]
        for pre in paths:
            if not anything and STAR not in toks:
                found.append(pre + comp + ("" if last else "/"))
                continue
            try:
                names = os.listdir(pre or ".")
            except OSError:
                continue
            for name in names:
                if anything or ((name[:1] != "." or comp[:1] == ".") and gmatch(toks, name)):
                    if last:
                        found.append(pre + name)
                    elif os.path.isdir(pre + name):
                        found.append(pre + name + "/")
        paths = found
    if not any(c in "*?[\\" for c in comps[-1]):
        paths = [p for p in paths if os.path.lexists(p)]
    return sorted(paths + [word] * every, key=COLL) or [word]


# "(^|[[:space:];&|(])([^[:space:]]*/)?git" holds exactly when the character before "git" is one of these.
# Only the longest option chain can be followed by the push word, so the chain is possessive.
PUSH_START = ere(r"(?:^|(?<=[[:space:];&|(/]))git(?:[[:space:]]+(?:-C|-c)[[:space:]]+[^[:space:]]+|[[:space:]]+--[^[:space:]]+)*+")
PUSH_TAIL = ere(r"[[:space:]]+push(?:[[:space:];&|)]|$)")
COMMENT = ere(r"[[:space:]]*#")
REF = ere(r"""(~|\.{1,2})?/[^[:space:]"';|&)]+""")
SYSTEM = re.compile(r"/(usr|bin|sbin|System|Library|dev|opt/homebrew)/")
HOME = os.environ.get("HOME", "")
seen = {}


def pushes(line):
    """The old script's PUSH_RE search. A failed start resumes after its option chain: a git that ends a word inside the chain
    has the rest of the same chain, and any other git inside it fails at once."""
    i = 0
    while m := PUSH_START.search(line, i):
        if PUSH_TAIL.match(line, m.end()):
            return True
        i = m.end()
    return False


def script_pushes(f, depth):
    if not (os.path.isfile(f) and os.access(f, os.R_OK)) or seen.get(f, -1) >= depth:
        return False
    seen[f] = depth
    try:
        if os.path.samefile(f, __file__):
            return False
    except OSError:
        pass
    if os.lstat(f).st_size >= 1048576:
        return False
    with open(f, "rb") as fh:
        data = fh.read(2)
        if not (f.endswith(".sh") or f.endswith(".bash") or substituted(data.decode("utf-8", "replace"), 87) == "#!"):
            # The test does not depend on the depth, and a second test would print its warning again.
            seen[f] = math.inf
            return False
        data += fh.read()
    # BSD grep prints this one line in place of a file with a NUL byte in its first 32 KiB.
    text = f"Binary file {f} matches" if b"\x00" in data[:32768] else data.decode("utf-8", "surrogateescape")
    lines = [line for line in text.split("\n") if not COMMENT.match(line)]
    if any(pushes(line) for line in lines):
        return True
    if depth <= 0:
        return False
    refs = substituted("\n".join(m.group() for line in lines for m in REF.finditer(line)), 90)
    for word in sorted(set(refs.split("\n")) - {""}, key=COLL):
        for ref in expand(word):
            ref = HOME + ref[1:] if ref.startswith("~") else ref
            ref = ref if ref.startswith("/") else os.path.dirname(f) + "/" + ref
            if os.access(ref, os.X_OK) and not SYSTEM.match(ref) and script_pushes(ref, depth - 1):
                return True
    return False


SSH_MUTATES = ere("|".join([
    r"(^|[^[:alnum:]_])(rm|rmdir|mv|cp|chmod|chown|chgrp|mkdir|touch|truncate|dd|tee|ln)[[:space:]]",
    r"(^|[^[:alnum:]_])(sed|perl)[[:space:]]+-i",
    r"(^|[^[:alnum:]_])(apt|apt-get|yum|dnf|apk|brew)[[:space:]]+(install|remove|purge|upgrade)",
    r"(^|[^[:alnum:]_])(npm|pnpm|yarn|composer|pip|pip3)[[:space:]]+(install|update|remove|uninstall)",
    r"(^|[^[:alnum:]_])(kill|pkill|killall)[[:space:]]",
    r"(^|[^[:alnum:]_])git[[:space:]]+(push|pull|reset|checkout|clean|merge|rebase|commit|stash)",
    r"(INSERT|UPDATE|DELETE|DROP|ALTER|TRUNCATE|GRANT|REVOKE)[[:space:]]",
    r"(^|[^[:alnum:]_])artisan[[:space:]]+(migrate|db:seed|[a-z]+:clear|[a-z]+:cache|queue:restart|down|up)",
    r"(^|[^[:alnum:]_])crontab[[:space:]]",
]))
# "A.*B" is searched as A, then B after the end of the first A, so a long line costs no backtracking.
SSH_THEN = [(ere(r"(^|[^[:alnum:]_])(systemctl|service)[[:space:]]"), ere(r"start|stop|restart|reload|enable|disable|mask")),
            (ere(r"(^|[^[:alnum:]_])redis-cli[[:space:]]"), ere(r"SET|DEL|FLUSHALL|FLUSHDB|EXPIRE|RENAME"))]
FORCE = (ere(r"git\s+push\s"), ere(r"--force|-f\b"), ere(r"\b(release|main|master|production|prod)\b"))
# Two patterns are searched on the reversed line, where their optional path cannot be retried at every start.
PIPE_SHELL_REV = ere(r"\b(hsab|hs|hsz)\s*\|[^|]*(lruc|tegw)")
DB_CLIENT_REV = ere(r"(?:^|(?<=[[:space:]]))(lqsym|plqsym|lqsp)(/[^[:space:];&|]*)?[[:space:]]*([;&|(]|$)")
DB_LOCAL = ere(r"(mysqlp[[:space:]]+|--login-path=)local([[:space:]]|$)")
DB_WRITE = ere(r"(^|[^[:alnum:]_])(INSERT|UPDATE|DELETE|DROP|ALTER|TRUNCATE|GRANT|REVOKE|CREATE|REPLACE|RENAME)[[:space:]]", re.I)
DB_FED = ere(r"<|(^|[^|])\|[[:space:]]*([^[:space:];&|]*/)?(mysql|mysqlp|psql)([[:space:]]|$)")
# The second alternative consumes a digit run that no redirection follows, which sed would also skip.
DEVNULL = ere(r"[0-9]*>>?[[:space:]]*/dev/null|[0-9]+")
DUP = re.compile(r"[0-9]*>&[0-9]|[0-9]+")


def then(first, second, line):
    m = first.search(line)
    return bool(m and second.search(line, m.end()))


def force_push(line):
    """git\\s+push\\s+(.*--force|.*-f\\b).*\\b(branch)\\b as three searches, each from the end of the one before."""
    m = FORCE[0].search(line)
    f = m and FORCE[1].search(line, m.end())
    return bool(f and FORCE[2].search(line, f.end()))


def unredirected(m):
    return "" if ">" in m.group() else m.group()


def gnu_form(command):
    """The BSD form of a GNU-only `sed -i` with no suffix argument or `cat -A`, else None. Quoted text is not a command."""
    lex = shlex.shlex(command, posix=True, punctuation_chars=";&|()\n")
    lex.whitespace, lex.whitespace_split = " \t\r", True
    try:
        toks = list(lex)
    except ValueError:
        return None
    seg = []
    for t in toks + [";"]:
        if t and set(t) <= set(";&|()\n"):
            i = 0
            while i < len(seg) and re.match(r"[A-Za-z_][A-Za-z0-9_]*=", seg[i]) or seg[i:i + 1] and seg[i] in ("exec", "env", "nohup", "time", "command", "sudo"):
                i += 1
            name, args = (os.path.basename(seg[i]), seg[i + 1:]) if i < len(seg) else ("", [])
            if name == "sed":
                for k, a in enumerate(args):
                    if a == "--":
                        break
                    if re.fullmatch(r"-[A-Za-z]*i", a) and not (k + 1 < len(args) and re.fullmatch(r"(\.[^/]*)?", args[k + 1])):
                        return "sed -i with no suffix argument is GNU sed; BSD sed reads the next word as the suffix. Write sed -i '' 's/x/y/' f"
            elif name == "cat" and any(re.fullmatch(r"-[A-Za-z]*A[A-Za-z]*", a) for a in args[:args.index("--") if "--" in args else None]):
                return "cat -A is GNU cat; BSD cat has no -A. Write cat -et f"
            seg = []
        else:
            seg.append(t)
    return None


def main():
    global LIBC
    import ctypes
    sys.setrecursionlimit(4 * STACK + 1000)
    try:
        locale.setlocale(locale.LC_ALL, "")
    except locale.Error:
        pass
    LIBC = ctypes.CDLL(None)
    stdin = substituted(sys.stdin.buffer.read().decode("utf-8", "replace"), 19)
    try:
        values = jq_values(stdin)
    except ValueError:
        sys.stderr.write("jq: parse error\n")
        sys.exit(5)
    out, failed = jq(values, ("tool_input", "command"), stdin)
    if failed:
        sys.exit(5)
    command = substituted(out, 23)
    if not command:
        sys.exit(0)
    # Bash drops a backslash newline unless the backslash is itself escaped.
    command = re.sub(r"(?<!\\)((?:\\\\)*)\\\n", r"\1", command)
    cwd = substituted(jq(values, ("cwd",))[0], 31)
    w = words(command)
    lines, wlines = command.split("\n"), w.split("\n")

    if re.search(ere(r'rm[[:space:]]+-(rf|fr)[[:space:]]+"?(/|/\*|~|~/|~/\*|\$HOME|\$\{HOME\})"?([[:space:];&|)]|\Z)'), command):
        block("rm -rf on root or home — refuse")
    dd, chown = command.find("dd "), command.find("chown -R ")
    if "dd of=/dev/" in command or (dd >= 0 and command.find(" of=/dev/", dd + 3) >= 0):
        block("dd to disk device — refuse")
    elif "mkfs." in command or "mkfs " in command:
        block("filesystem creation — refuse")
    elif "fdisk " in command or "parted " in command or "sgdisk " in command:
        block("partitioning — refuse")
    elif "chmod -R 777 /" in command or "chmod -R 777 ~" in command:
        block("chmod -R 777 on root or home — refuse")
    elif chown >= 0 and command.endswith((" /", " ~")) and chown + 9 <= len(command) - 2:
        block("chown -R on root or home — refuse")

    if any(PIPE_SHELL_REV.search(line[::-1]) for line in wlines):
        block("pipe-to-shell pattern — refuse")
    if any(force_push(line) for line in wlines):
        block("git push --force on protected branch — refuse")
    if any(pushes(line) for line in lines):
        block("git push — the owner pushes, never an agent")

    base = cwd or pwd()
    for piece in command.translate(str.maketrans(";&|()", "\n\n\n\n\n")).split("\n"):
        parts = [x for x in re.split("[ \t\n]+", piece) if x]
        at = lambda k: parts[k] if k < len(parts) else ""
        i = 0
        while re.match(r"[A-Za-z_][A-Za-z0-9_]*=", at(i)):
            i += 1
        if at(i) == "cd":
            d = at(i + 1) or HOME
            d = HOME + d[1:] if d.startswith("~") else d
            base = d if d.startswith("/") else f"{base}/{d}"
            continue
        while re.fullmatch(r"bash|sh|zsh|source|\.|exec|env|nohup|time|command|sudo|-c|[A-Za-z_][A-Za-z0-9_]*=.*", at(i)):
            i += 1
        t = at(i).strip("\"'")
        if t == "-n" or "/" not in t:
            continue
        t = HOME + t[1:] if t.startswith("~") else t
        t = t if t.startswith("/") else f"{base}/{t}"
        if script_pushes(t, 2):
            block(f"{t} runs git push — the owner runs push scripts, never an agent")

    if grep(r"git\s+reset\s+--hard\s+origin/(release|main|master|production|prod)", command):
        block("git reset --hard to protected origin branch — refuse")

    tails = [s[m.start():] for line in lines for s in re.split(r";|\|", line) if (m := re.search(r"(^|[ \t;&(])ssh[ \t]", s))]
    for tail in tails:
        wt = words(tail)
        if SSH_MUTATES.search(wt) or any(then(a, b, wt) for a, b in SSH_THEN):
            block("ssh would mutate the remote host, and a prod-touching tool is read-only by default. The session does not run it and does not hand the user a line to run: it reports the command and why it is needed, and the user decides.")
        if ">" in DUP.sub(unredirected, DEVNULL.sub(unredirected, tail)):
            block("ssh would redirect into a file on the remote host, and a prod-touching tool is read-only by default. The session does not run it and does not hand the user a line to run: it reports the command and why it is needed, and the user decides.")

    # The local profile exempts only the call that carries it, so that call is cut and the rest is judged.
    rest = "".join("" if DB_LOCAL.search(c) else c for c in re.split(r"([;&|(\n])", command)).split("\n")
    if any(DB_CLIENT_REV.search(line[::-1]) for line in rest):
        unquoted = "\n".join(re.sub(r'"[^"]*"', "", re.sub(r"'[^']*'", "", line)) for line in rest)
        if grep(DB_WRITE, words("\n".join(rest))) or grep(DB_FED, unquoted):
            block("a database client would write (a SQL write word, or input fed with '<' or a pipe) outside the local profile, and a prod-touching tool is read-only by default. The session does not run it and does not hand the user a line to run: it reports the command and why it is needed, and the user decides.")
    # A warning, not a denial: only additionalContext reaches the model when the hook exits 0.
    if gnu := gnu_form(command):
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": f"validate-bash: {gnu}"}}))
    if grep(r"rm\s+-rf\s+\.\b", w):
        sys.stderr.write("WARN validate-bash: rm -rf in cwd — allowed but verify scope\n")
    sys.exit(0)


try:
    main()
except Exception as e: block(f"the hook itself failed with {type(e).__name__}, so the command is not judged")

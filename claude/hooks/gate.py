#!/usr/bin/env python3
"""gate.py: the phase gate of a task-bound session (harness v2 R02, R03, R08, R09, R22; A4, A10).

PreToolUse on Write, Edit, MultiEdit, NotebookEdit and AskUserQuestion, and a stage of dispatch-bash.sh for Bash.
Exit 0 allows, exit 2 denies with the reason on stderr. A session is bound when <bind dir>/<session_id> names its task
folder; the bind dir is $GATE_BIND_DIR, else $CLAUDE_CONFIG_DIR/state/bind, else state/bind of the home holding this file.
A database client off the local profile (R08) and a delete outside a .devwork folder and the temporary folders (R09) are
judged in every session; nothing else of an unbound session is. A broken binding blocks every write the gate resolves to
a file and lets reads and AskUserQuestion through; a write target the gate cannot resolve is not judged.
"""
import json, os, re, sys

TASK_PROTOCOL = "/Users/you/.devwork/bin/task-protocol"
PROTOCOL_NAMES = ("task-protocol", "protocolo")  # old name, kept for one cycle
ORDER = ("discovery", "planning", "execution", "qa", "closed", "continuity")
PROTECTED = ("gate.json", "gate.json.tmp", "logbook.jsonl", "logbook.seal")
ROUND_MARK = "gate.json.round-failed"
# The options of each deleting or creating command whose value is the next word, so that word is no operand.
VALUE_OPTS = {"rm": (), "truncate": ("-s", "-r"), "touch": ("-r", "-t", "-d"), "mv": ("-t",)}
TAR_VAL = set("fCbTXgKNV")
TAR_LONG = {"--create": "c", "--append": "r", "--update": "u", "--catenate": "A", "--concatenate": "A", "--extract": "x",
            "--get": "x", "--to-stdout": "O", "--file": "f", "--directory": "C"}
INTERP = re.compile(r"^(python[0-9.]*|perl|node|ruby|php)$")
SHELLS = {"bash", "sh", "zsh"}
SKIP = {"rtk", "proxy", "builtin", "export", "declare", "typeset", "local", "readonly",
        "then", "do", "else", "elif", "if", "while", "until", "!", "{", "}"}
# Wrappers that run the command after their options, with the options that take the next word as their value.
WRAPPERS = {"env": {"-u", "--unset", "-C", "--chdir", "-P", "-S", "--split-string"}, "nice": {"-n", "--adjustment"},
            "timeout": {"-s", "--signal", "-k", "--kill-after"}, "nohup": set(), "time": {"-o", "-f", "--output", "--format"},
            "command": set(), "exec": {"-a"}, "stdbuf": {"-i", "-o", "-e", "--input", "--output", "--error"},
            "sudo": {"-u", "-g", "-h", "-p", "-C", "-D", "-r", "-t", "-U", "--user", "--group", "--host", "--prompt"},
            "xargs": {"-I", "-J", "-L", "-n", "-P", "-s", "-E", "-d", "-a", "-R", "-S", "--max-args", "--max-procs",
                      "--max-lines", "--max-chars", "--delimiter", "--arg-file"},
            "uv": {"-w", "--with", "--with-editable", "--with-requirements", "-p", "--python", "--project", "--directory",
                   "--env-file", "--extra", "--group", "--only-group", "--no-group", "--package", "-i", "--index",
                   "--default-index", "--index-url", "--extra-index-url", "-f", "--find-links", "--cache-dir",
                   "--config-file", "--color", "--index-strategy", "--keyring-provider", "--resolution", "--prerelease",
                   "--exclude-newer", "--link-mode", "-P", "--upgrade-package", "--reinstall-package", "-C",
                   "--config-setting", "--python-platform", "--python-preference"}}
FIND_EXEC = {"-exec", "-execdir", "-ok", "-okdir"}
ARG = "$(xargs or find input)"
# A patch with no file named writes the files its diff names.
UNREAD = "the files its diff names, which the gate does not read"
WRITE_OPS = {">", ">>", ">|", "&>", "&>>", ">&"}
OPS = (">>", ">|", ">&", "&>>", "&>", "&&", "||", "|&", "<<<", "<<-", "<<", "<&", ";;", ">", "<", "|", ";", "&", "(", ")", "\n")
SEPS = {";", "&&", "||", "|", "&", "|&", "(", "\n", ";;"}
KEYWORDS = {"if", "then", "else", "elif", "while", "until", "do", "!", "{", "time"}
UNKNOWN = None
# The one test every Bash call pays; only a match runs the R08 and R09 judge.
OWNER_HINT = re.compile(r"(?<![\w-])(?:mysqlp?|psql|rm|rmdir|unlink|shred|clean|trash)(?![\w-])|-delete\b|--del\b")
# validate-bash.sh:180-181, so both hooks see the same client calls and the same local profile.
DB_CLIENT = re.compile(r"(^|[;&|(])[^\S\n]*([^\s;&|]*/)?(mysql|mysqlp|psql)(\s|$)", re.M)
DB_LOCAL = re.compile(r"(mysqlp\s+|--login-path=)local(\s|$)", re.M)
TEMP = ("/tmp", "/private/tmp", "/var/folders", "/private/var/folders")
DB_NAMES = ("mysql", "mysqlp", "psql")
RSYNC_VAL = ("-e", "-f", "-B", "-M", "-T", "--rsh", "--filter", "--exclude", "--include", "--exclude-from", "--include-from",
             "--files-from", "--log-file", "--temp-dir", "--backup-dir", "--partial-dir", "--compare-dest", "--copy-dest",
             "--link-dest", "--chmod", "--chown", "--suffix", "--rsync-path", "--password-file", "--out-format")


class Deny(Exception):
    pass


def deny(rule, msg):
    raise Deny(f"BLOCKED by gate ({rule}): {msg}")


def parens(s):
    out, stack = {}, []
    for j, ch in enumerate(s):
        if ch == "(":
            stack.append(j)
        elif ch == ")" and stack:
            out[stack.pop()] = j
    return out


def arith_end(s, i, match):
    """End of a `(( ... ))` arithmetic command at i, or -1 when the parens close apart, as in the subshell `((cmd) )`."""
    j = match.get(i + 1)
    if j is None or match.get(i) != j + 1 or "$(" in s[i + 2:j] or "`" in s[i + 2:j]:
        return -1
    return j + 2


def sub_end(s, i):
    """Index of the ) or ` that closes the command substitution opening at i, or len(s) when it never closes."""
    n = len(s)
    if s[i] == "`":
        j = i + 1
        while j < n and s[j] != "`":
            j += 2 if s[j] == "\\" else 1
        return min(j, n)
    j, depth = i + 2, 1
    while j < n:
        c = s[j]
        if c == "\\":
            j += 1
        elif c == "'":
            j = s.find("'", j + 1)
            if j < 0:
                return n
        elif c == '"':
            j += 1
            while j < n and s[j] != '"':
                if s[j] == "\\":
                    j += 1
                elif s.startswith("$(", j) or s[j] == "`":
                    j = sub_end(s, j)
                j += 1
        elif s.startswith("$(", j) or c == "`":
            j = sub_end(s, j)
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return j
        j += 1
    return n


def subst(s, i, j):
    """The command bodies of the substitution s[i:j + 1]; `$(( ))` is arithmetic and yields only what it nests."""
    if s[i] == "`":
        return [re.sub(r"\\([\\`$])", r"\1", s[i + 1:j])]
    return subs_in(s[i + 3:j - 1]) if s.startswith("$((", i) and s[j - 1:j] == ")" else [s[i + 2:j]]


def subs_in(s):
    """The command bodies of the substitutions in text where quotes are literal: a heredoc body, an arithmetic."""
    out, i = [], 0
    while i < len(s):
        if s[i] == "\\":
            i += 1
        elif s.startswith("$(", i) or s[i] == "`":
            j = sub_end(s, i)
            out += subst(s, i, j)
            i = j
        i += 1
    return out


def lex(s):
    """Shell words and operators; quotes are removed from words, which come back as ('word', text, substitution
    bodies), and heredoc bodies as ('body', text, n, substitution bodies), none when the delimiter is quoted.
    Inside `[[ ]]` and `(( ))` at command position, < and > compare and are kept as words."""
    toks, word, inword, i, n = [], [], False, 0, len(s)
    want, pending, hd, subs, quoted = False, [], 0, [], False
    cmd, test, match = True, False, parens(s) if "((" in s else {}

    def flush():
        nonlocal word, inword, want, cmd, test, subs, quoted
        if inword:
            w = "".join(word)
            toks.append(("word", w, tuple(subs)))
            if want:
                pending.append((w, toks[-2][1] == "<<-", len(pending) + hd, quoted))
                want = False
            test = cmd and w == "[[" or test and w != "]]"
            cmd = cmd and w in KEYWORDS
        word, inword, subs, quoted = [], False, [], False

    while i < n:
        c = s[i]
        if c == "\\" and i + 1 < n:
            if s[i + 1] != "\n":
                word.append(s[i + 1])
                inword = quoted = True
            i += 2
        elif c == "'":
            j = s.find("'", i + 1)
            j = n if j < 0 else j
            word.append(s[i + 1:j])
            inword, quoted, i = True, True, j + 1
        elif c == '"':
            j, buf = i + 1, []
            while j < n and s[j] != '"':
                if s[j] == "\\" and j + 1 < n and s[j + 1] in '"\\$`\n':
                    buf.append(s[j + 1])
                    j += 2
                elif s.startswith("$(", j) or s[j] == "`":
                    e = sub_end(s, j)
                    subs += subst(s, j, e)
                    buf.append(s[j:e + 1])
                    j = e + 1
                else:
                    buf.append(s[j])
                    j += 1
            word.append("".join(buf))
            inword, quoted, i = True, True, j + 1
        elif c == "$" and s.startswith("$(", i) or c == "`":
            j = sub_end(s, i)
            subs += subst(s, i, j)
            word.append(s[i:j + 1])
            inword, i = True, j + 1
        elif c in " \t":
            flush()
            i += 1
        elif c == "#" and not inword:
            while i < n and s[i] != "\n":
                i += 1
        elif c == "(" and cmd and not inword and s.startswith("((", i) and (e := arith_end(s, i, match)) > 0:
            toks.append(("word", s[i:e], ()))
            cmd, i = False, e
        else:
            op = next((o for o in OPS if s.startswith(o, i)), None)
            if op is None or test and op in ("<", ">"):
                word.append(c)
                inword, i = True, i + 1
                continue
            if op[0] in "<>" and inword and "".join(word).isdigit():
                word, inword = [], False
            flush()
            i += len(op)
            if op == "\n" and pending:
                for delim, dash, k, q in pending:
                    body = []
                    while i < n:
                        j = s.find("\n", i)
                        j = n if j < 0 else j
                        line = s[i:j]
                        i = j + 1
                        if (line.lstrip("\t") if dash else line) == delim:
                            break
                        body.append(line)
                    text = "\n".join(body)
                    toks.append(("body", text, k, () if q else tuple(subs_in(text))))
                hd += len(pending)
                pending = []
            toks.append(("op", op))
            want = op in ("<<", "<<-")
            cmd, test = op in SEPS, test and op in ("&&", "||", "(", ")")
    flush()
    return toks


def segments(toks):
    """Simple commands as words w, redirect targets r, heredoc bodies b, substitution bodies s and the operator op that
    ends them; each ( and ) of a subshell comes back as the marker {"(": True} or {")": True}."""
    new = lambda: {"w": [], "r": [], "b": [], "s": [], "op": None}
    segs, cur, owner, i = [], new(), {}, 0
    hd = 0
    while i < len(toks):
        k, t = toks[i][0], toks[i][1]
        nxt = toks[i + 1] if i + 1 < len(toks) and toks[i + 1][0] == "word" else None
        if k == "body":
            o = owner.get(toks[i][2], cur)
            o["b"].append(t)
            o["s"] += toks[i][3]
        elif k == "word":
            cur["w"].append(t)
            cur["s"] += toks[i][2]
        elif t in WRITE_OPS or t in ("<<", "<<-", "<", "<&", "<<<"):
            if t in ("<<", "<<-"):
                owner[hd], hd = cur, hd + 1
            elif nxt is not None:
                cur["s"] += nxt[2]
                if t in WRITE_OPS and not (t == ">&" and (nxt[1].isdigit() or nxt[1] == "-")):
                    cur["r"].append(nxt[1])
            i += nxt is not None
        else:
            cur["op"] = t
            segs += [cur, {t: True}] if t in ("(", ")") else [cur]
            cur = new()
        i += 1
    segs.append(cur)
    return [s for s in segs if s.get("w") or s.get("r") or s.get("s") or "(" in s or ")" in s]


ASSIGN = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$", re.S)
VAR = re.compile(r"\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?")


def expand(tok, vars_):
    if tok.startswith("~") and (len(tok) == 1 or tok[1] == "/"):
        tok = os.path.expanduser("~") + tok[1:]
    if "$(" in tok or "`" in tok or any("," in b or ".." in b for b in re.findall(r"\{([^{}]*)\}", tok)):
        return UNKNOWN
    miss = []

    def sub(m):
        v = vars_[m[1]] if m[1] in vars_ else os.environ.get("HOME") if m[1] == "HOME" else None
        if v is None or "$" in v:
            miss.append(m[1])
            return ""
        return v
    out = VAR.sub(sub, tok)
    return UNKNOWN if miss or "$" in out else out


def mktemp(text):
    """The path `$(mktemp [-d] [-q] [-u] [-p dir] [-t prefix] [template])` prints, X's kept, else None."""
    m = re.fullmatch(r"\$\(\s*mktemp((?:[ \t]+[^\s$`'\"\\;&|()<>]+)*)[ \t]*\)", text)
    if not m:
        return None
    args, base, tpl, i = m[1].split(), None, [], 0
    while i < len(args):
        a = args[i]
        if a in ("-p", "--tmpdir", "-t"):
            base, i = (args[i + 1] if a != "-t" and i + 1 < len(args) else base), i + 2
            continue
        base = a[9:] if a.startswith("--tmpdir=") else base
        tpl += [] if a.startswith("-") else [a]
        i += 1
    # A template with no -p names its own folder, the cwd when it is relative.
    p = os.path.join(base or "", tpl[0]) if len(tpl) == 1 else \
        os.path.join(base or os.environ.get("TMPDIR") or "/tmp", "tmp.XXXXXXXX") if not tpl else ""
    return os.path.normpath(p) if os.path.isabs(p) else None


def unroll(segs):
    """segs with each `for NAME in words; do ... done` over literal words run once per word, after an assignment of NAME."""
    out, k = [], 0
    while k < len(segs):
        seg, k = segs[k], k + 1
        w = seg.get("w") or []
        j = next((n for n, x in enumerate(w) if x not in KEYWORDS), len(w))
        items = w[j + 3:]
        if w[j:j + 1] != ["for"] or w[j + 2:j + 3] != ["in"] or not re.fullmatch(r"[A-Za-z_]\w*", w[j + 1:j + 2] and w[j + 1] or "") \
                or not items or any(re.search(r"[*?[$`~]", x) for x in items) or k >= len(segs) or (segs[k].get("w") or [""])[0] != "do":
            out.append(seg)
            continue
        e, depth = k, 0
        while e < len(segs):
            sw = segs[e].get("w") or []
            depth += sw[:next((n for n, x in enumerate(sw) if x not in KEYWORDS), len(sw))].count("do")
            depth -= sw[:1] == ["done"]
            if depth == 0:
                break
            e += 1
        body = unroll(segs[k:e])
        if e >= len(segs) or len(items) * len(body) > 2000:
            out.append(seg)
            continue
        out.append(seg)
        for x in items:
            out += [{"w": [f"{w[j + 1]}={x}"], "r": [], "b": [], "s": [], "op": ";"}] + body
        k = e
    return out


def uv_run(argv):
    """Index of `run` in `uv [global options] run ...`, else None."""
    i = 1
    while i < len(argv) and argv[i].startswith("-"):
        i += 2 if argv[i] in WRAPPERS["uv"] else 1
    return i if argv[i:i + 1] == ["run"] else None


def wrapper(argv):
    w = os.path.basename(argv[0])
    return argv[0] in SKIP or w in WRAPPERS and (w != "uv" or uv_run(argv) is not None)


def strip(words, vars_, outs=None):
    """argv after assignments and wrappers (rtk, env, timeout, xargs, uv run...); records VAR=value of a bare assignment
    and of an export or env, and appends the file of `time -o` to outs. xargs appends its input, or puts it at the -I
    string, as an unresolvable ARG."""
    def keep(m):
        v = mktemp(m[2]) or expand(m[2], vars_)
        vars_[m[1]] = v if v is not None else "$" + m[1]
    i = 0
    while i < len(words) and (m := ASSIGN.match(words[i])):
        keep(m)
        i += 1
    argv = words[i:]
    while argv and wrapper(argv):
        w, argv, repl = os.path.basename(argv[0]), argv[1:], None
        if w == "command" and argv[:1] and argv[0] in ("-v", "-V"):
            return []
        if w == "uv":
            argv = argv[uv_run(["uv"] + argv):]
        takes = WRAPPERS.get(w, set())
        while argv and (argv[0].startswith("-") or ASSIGN.match(argv[0])):
            a = argv[0]
            if m := ASSIGN.match(a):
                keep(m)
                argv = argv[1:]
                continue
            if a == "--":
                argv = argv[1:]
                break
            if w == "time" and (m := re.fullmatch(r"-[ahlpqvV]+o(.*)", a)):
                a = "-o" + m[1]
            name, val, used = (a, argv[1] if len(argv) > 1 else "", 2) if a in takes else \
                (*a.split("=", 1), 1) if a.startswith("--") and "=" in a else \
                (a[:2], a[2:], 1) if a[:2] in takes else (a, None, 1)
            argv = argv[used:]
            if w == "time" and name in ("-o", "--output") and outs is not None:
                outs.append(val)
            elif w == "xargs" and (name in ("-I", "-J", "--replace") or name.startswith("-i")):
                repl = val or (name[2:] if name.startswith("-i") else "") or "{}"
            elif w == "env" and name in ("-S", "--split-string"):
                argv = (val or "").split() + argv
        if w == "timeout":
            argv = argv[1:]
        if w == "xargs" and argv:
            argv = [x.replace(repl, ARG) for x in argv] if repl else argv + [ARG]
    return argv


def commands(argv, vars_):
    """argv, then each command its find -exec, -execdir, -ok or -okdir runs, with {} as the unresolvable ARG."""
    out, i = [argv], 0
    while argv and os.path.basename(argv[0]) == "find" and i < len(argv):
        if argv[i] in FIND_EXEC:
            j = next((k for k in range(i + 1, len(argv)) if argv[k] in (";", "+")), len(argv))
            out.append(strip([x.replace("{}", ARG) for x in argv[i + 1:j]], vars_))
            i = j
        i += 1
    return out


# Each path group is greedy over a class that excludes its own terminator, and code_targets strips it, so no
# two quantifiers compete for the same spaces: lazy groups between \s* went super-linear on `open(` + spaces.
CODE_WRITES = [
    (re.compile(r"\bopen\(([^,()]+),\s*(?:mode\s*=\s*)?['\"][rbt]*[wax+]"), 1),
    (re.compile(r"Path\(([^()]+)\)\s*\.\s*(?:write_text|write_bytes|unlink|touch|rename|replace|open\(\s*['\"][rbt]*[wax+])"), 1),
    (re.compile(r"\b(?:shutil\.(?:copy\w*|move)|os\.(?:rename|replace)|copyFile(?:Sync)?|rename(?:Sync)?)\([^,()]+,([^,()]+)[,)]"), 1),
    (re.compile(r"\b(?:os\.(?:remove|unlink)|shutil\.rmtree|(?:writeFile|appendFile|createWriteStream|unlink|rm)(?:Sync)?"
                r"|file_put_contents|File\.write)\(([^,()]+)[,)]"), 1),
    (re.compile(r"\b(?:fopen|File\.open)\(([^,()]+),\s*['\"][rbt]*[wax+]"), 1),
    (re.compile(r"\bos\.open\(([^,()]+),(?!\s*os\.O_RDONLY\s*[,)])"), 1),
    (re.compile(r"\bopen\s*(?:\(\s*)?(?:my\s+)?[$\w]+\s*,\s*['\"]\s*(?:\+?>{1,2}|\+<)([^'\"]*)['\"](?:\s*,([^,()]+)[,)])?"), 2),
]
LITERAL = re.compile(r"""^(['"`])([^'"`$]+)\1$""")


def code_targets(code):
    out = []
    for rx, groups in CODE_WRITES:
        for m in rx.finditer(code):
            first = (m[1] or "").strip()
            raw = (first or (m[2] if groups == 2 else None) or "").strip()
            lit = LITERAL.match(raw)
            out.append(raw if groups == 2 and first and not lit else lit[2] if lit else UNKNOWN)
    return out


def positionals(args, with_arg=()):
    out, i = [], 0
    while i < len(args):
        a = args[i]
        if a in with_arg:
            i += 2
            continue
        if not a.startswith("-") or a == "-":
            out.append(a)
        i += 1
    return out


def opt_files(args, rx):
    """The files of the options rx matches: the value attached in any group, else the next word; `-` is stdout."""
    out = []
    for k, a in enumerate(args):
        if m := re.fullmatch(rx, a):
            v = next((g for g in m.groups() if g), None) or (args[k + 1] if k + 1 < len(args) else "-")
            out += [v] if v != "-" else []
    return out


def awk_targets(code):
    """The files a print or printf of an awk program redirects to with > or >>: a lone string literal, else UNKNOWN."""
    out = []
    for m in re.finditer(r"\bprintf?\b", code):
        j, depth, n = m.end(), 0, len(code)
        while j < n and not (depth == 0 and code[j] in ";}\n|"):
            c = code[j]
            if c == '"':
                j += 1
                while j < n and code[j] != '"':
                    j += 2 if code[j] == "\\" else 1
            elif c in "([":
                depth += 1
            elif c in ")]":
                depth -= 1
            elif c == ">" and depth == 0:
                lit = re.match(r'>?\s*"((?:[^"\\]|\\.)*)"\s*(?:$|[;}\n])', code[j + 1:])
                out.append(lit[1] if lit else UNKNOWN)
                break
            j += 1
    return out


def tar_targets(args):
    """The archive tar creates, appends or updates (-f), and the folder it extracts into (-C, else the cwd)."""
    mode, val, i = set(), {}, 0
    old = bool(args) and re.fullmatch(r"[A-Za-z]+", args[0]) is not None
    while i < len(args):
        a, i = args[i], i + 1
        if a.startswith("--"):
            k, eq, v = a.partition("=")
            ch = TAR_LONG.get(k)
            if ch in ("f", "C"):
                if not eq:
                    v, i = (args[i] if i < len(args) else ""), i + 1
                val[ch] = v
            elif ch:
                mode.add(ch)
            continue
        dash = a.startswith("-")
        letters = a[1:] if dash else a if old and i == 1 else ""
        for p, ch in enumerate(letters):
            if ch not in TAR_VAL:
                mode.add(ch)
                continue
            if dash and letters[p + 1:]:
                val[ch] = letters[p + 1:]
            else:
                val[ch], i = (args[i] if i < len(args) else ""), i + 1
            if dash:
                break
    out = [val["f"]] if mode & set("cruA") and val.get("f", "-") != "-" else []
    return out + ([val.get("C") or "."] if "x" in mode and "O" not in mode else [])


def absolute(t, cwd, vars_):
    p = UNKNOWN if t is UNKNOWN else expand(t, vars_)
    if p is UNKNOWN or cwd is UNKNOWN and not os.path.isabs(p):
        return UNKNOWN
    return os.path.normpath(p if os.path.isabs(p) else os.path.join(cwd, p))


def analyse(cmd, cwd, vars_, depth=0, dels=None):
    """(write targets as (absolute path or UNKNOWN, hard-link source), argvs) of a shell command. A cwd the gate cannot
    follow (`cd -`, an unresolved cd, popd) is UNKNOWN, so a later relative target is UNKNOWN; a subshell's cd and
    assignments end at its `)`, and a cd in a pipeline or in the background changes nothing. Every $( ) and backtick
    body is analysed as a command of its own, and a shell -c, eval or ssh command down to three levels of nesting. A dels
    list gets the absolute path, or UNKNOWN, of every operand a deleting command removes, and UNKNOWN for a deeper level
    whose text matches OWNER_HINT."""
    targets, argvs = [], []

    def add(fs, c, src=False):
        for f in fs:
            p = UNKNOWN if f is UNKNOWN or f == UNREAD else expand(f, vars_)
            p = p if p is UNKNOWN or os.path.isabs(p) else UNKNOWN if c is UNKNOWN else os.path.join(c, p)
            targets.append((p, src))

    # Lazy, so a segment's assignments and cd reach only the segments after it.
    def runs():
        nonlocal cwd, targets, argvs
        saved, prev = [], None
        for seg in unroll(segments(lex(cmd))):
            if "(" in seg:
                saved.append((cwd, dict(vars_)))
                prev = None
                continue
            if ")" in seg:
                if saved:
                    cwd, keep = saved.pop()
                    vars_.clear()
                    vars_.update(keep)
                continue
            piped, prev = seg["op"] in ("|", "|&", "&") or prev in ("|", "|&"), seg["op"]
            for body in seg["s"]:
                t2, a2 = analyse(body, cwd, dict(vars_), depth, dels)
                targets += t2
                argvs += a2
            outs = []
            cmds = commands(strip(seg["w"], vars_, outs), vars_)
            add(seg["r"] + outs, cwd)
            for words in cmds:
                yield seg, words, piped
    for seg, words, piped in runs():
        argv = [w if (x := expand(w, vars_)) is UNKNOWN else x for w in words]
        if not argv:
            continue
        argvs.append(argv)
        if dels is not None:
            dels += [absolute(t, cwd, vars_) for t in deletes(argv)]
        name, args, found = os.path.basename(argv[0]), argv[1:], []
        shell_c = next((k for k, a in enumerate(args) if re.fullmatch(r"-[A-Za-z]*c[A-Za-z]*", a)), None) if name in SHELLS else None
        if name in ("cd", "pushd", "popd"):
            pos = positionals(args)
            follow = name != "popd" and len(pos) < 2 and not (pos and re.match(r"-$|~-(/|$)", pos[0])) and \
                (name == "cd" or pos and pos[0][:1] not in "+-")
            # pushd -n only adds to the stack; the cwd stays.
            if not piped and not (name == "pushd" and "-n" in args):
                cwd = UNKNOWN if not follow else absolute(pos[0], cwd, vars_) if pos else os.path.expanduser("~")
        elif name == "tee":
            found += positionals(args)
        elif name == "sed" and any(re.match(r"^-[A-Za-z]*i|^--in-place", a) for a in args):
            script, rest, i = False, [], 0
            while i < len(args):
                a = args[i]
                if a in ("-e", "-f", "--expression", "--file"):
                    script, i = True, i + 2
                    continue
                if a == "-i" and i + 1 < len(args) and (args[i + 1] == "" or re.match(r"^\.[^/]*$", args[i + 1])):
                    i += 2
                    continue
                if not a.startswith("-"):
                    rest.append(a)
                i += 1
            found += rest if script else rest[1:]
        elif name in ("cp", "install", "ln"):
            if "-t" in args and args.index("-t") + 1 < len(args):
                found += [args[args.index("-t") + 1]]
            else:
                pos = positionals(args)
                found += pos[-1:] if len(pos) > 1 else [os.path.basename(p) for p in pos[:1] if name == "ln"]
            # A hard link is a second name of its source, so a write through it writes the source.
            if name == "ln" and not any(a == "--symbolic" or re.fullmatch(r"-[A-Za-z]*s[A-Za-z]*", a) for a in args) or \
                    name == "cp" and any(a == "--link" or re.fullmatch(r"-[A-Za-z]*l[A-Za-z]*", a) for a in args):
                pos = positionals(args, ("-t", "-S"))
                add(pos if "-t" in args else pos[:-1] if len(pos) > 1 else pos, cwd, True)
        elif name == "link":
            found += args[1:2]
            add(args[:1], cwd, True)
        elif name in VALUE_OPTS:
            found += positionals(args, VALUE_OPTS[name])
        elif name == "dd":
            found += [a[3:] for a in args if a.startswith("of=")]
        elif name == "wget":
            for k, a in enumerate(args):
                m = re.fullmatch(r"-[qvdNcSrkKmpxHLFE]*([Ooa])(.*)|--(?:output-document|output-file|append-output)(=?)(.*)", a)
                if m:
                    v = m[2] if m[1] else m[4] if m[3] else ""
                    found += [f for f in [v or (args[k + 1] if k + 1 < len(args) else "-")] if f != "-"]
        elif name == "curl":
            found += opt_files(args, r"-[sSLfkviIlnNqjgG0-46#ZaBpRMVOJ]*o(.*)|--output(?:=(.*))?")
        elif name == "sort":
            found += opt_files(args, r"-[bdfgiMhnRrsuVcCmz]*o(.*)|--output(?:=(.*))?")
        elif name == "rsync":
            pos = positionals(args, RSYNC_VAL)
            # A colon before the first slash names a remote host, as rsync itself reads it.
            found += [p for p in pos[-1:] if len(pos) > 1 and not re.match(r"[^/]*:", p)]
        elif re.fullmatch(r"[gmn]?awk", name):
            code = [args[k + 1] for k, a in enumerate(args[:-1]) if a in ("-e", "--source")]
            if not code and "-f" not in args:
                code = positionals(args, ("-F", "-v"))[:1]
            found += [t for c in code for t in awk_targets(c)]
        elif name == "tar":
            found += tar_targets(args)
        elif name == "patch" and not {"--dry-run", "--check", "-C"} & set(args):
            d = opt_files(args, r"-d(.+)?|--directory(?:=(.*))?")[-1:]
            pos = positionals(args, ("-p", "-d", "-i", "-o", "-r", "-B", "-D", "-F", "-V", "-Y", "-z", "-g", "--directory",
                                     "--input", "--output", "--reject-file", "--prefix", "--suffix"))
            found += [os.path.join(*d, f) for f in opt_files(args, r"-o(.+)?|--output(?:=(.*))?") or pos[:1]] or [UNREAD]
        elif name == "git":
            sub, rest = git_sub(args)
            if sub == "restore" and not ({"-S", "--staged"} & set(rest) and not {"-W", "--worktree"} & set(rest)):
                pre = args[:len(args) - len(rest) - 1]
                base = [pre[k + 1] for k in range(len(pre) - 1) if pre[k] == "-C"]
                paths = positionals(rest, ("-s", "--source")) + \
                    [UNKNOWN for a in rest if a.startswith("--pathspec-from-file")]
                found += [p if p is UNKNOWN else os.path.join(*base, p) for p in paths]
        elif shell_c is not None or name in ("eval", "ssh") and args:
            inner = " ".join(args) if name == "eval" else ssh_command(args) if name == "ssh" else \
                (positionals(args[shell_c + 1:], ("-o", "-O")) or [""])[0]
            # A command ssh runs is judged for R08 and R09 only: its files and its cwd are on the remote host.
            if depth < 3:
                t2, a2 = analyse(inner, UNKNOWN if name == "ssh" else cwd, dict(vars_), depth + 1, dels)
                targets += t2 if name != "ssh" else []
                argvs += a2
            elif dels is not None and OWNER_HINT.search(inner):
                dels.append(UNKNOWN)
        elif INTERP.match(name):
            code = [args[i + 1] for i, a in enumerate(args[:-1]) if a in ("-c", "-e", "-E", "-r")] + seg["b"]
            found += code_targets("\n".join(code))
            if name == "perl" and any(re.match(r"^-[A-Za-z]*i", a) for a in args):
                found += positionals(args, ("-e", "-E"))
        add(found, cwd)
    return targets, argvs


def git_sub(args):
    i = 0
    while i < len(args) and args[i].startswith("-"):
        i += 2 if args[i] in ("-C", "-c", "--git-dir", "--work-tree", "--namespace") else 1
    return (args[i], args[i + 1:]) if i < len(args) else (None, [])


def ssh_command(args):
    """The text of the remote command of `ssh [options] host command...`, else ""."""
    i = 0
    while i < len(args) and args[i].startswith("-"):
        if args[i] == "--":
            i += 1
            break
        i += 2 if re.fullmatch(r"-[46AaCfGgKkMNnqsTtVvXxYy]*[BbcDEeFIiJLlmOoPpQRSWw]", args[i]) else 1
    return " ".join(args[i + 1:])


def deletes(argv):
    """The operands a deleting command removes, else []: rm, rmdir, unlink, trash, shred -u, the start paths of find
    -delete (a find -exec rm runs as an rm of ARG), the pathspecs, else the work tree, of a forced git clean, the pathspecs
    of git rm without --cached, and the destination of rsync with a --delete option (UNKNOWN on a remote host)."""
    name, args = os.path.basename(argv[0]), argv[1:]
    if name in ("rm", "rmdir", "unlink", "trash"):
        return positionals(args)
    if name == "rsync" and any(re.fullmatch(r"--del(ete(-[a-z-]+)?)?", a) for a in args):
        pos = positionals(args, RSYNC_VAL)
        return [UNKNOWN if re.match(r"[^/]*:", p) else p for p in pos[-1:] if len(pos) > 1]
    if name == "shred" and any(a == "--remove" or a.startswith("--remove=") or re.fullmatch(r"-[A-Za-z]*u[A-Za-z]*", a) for a in args):
        return positionals(args, ("-n", "-s"))
    if name == "find" and "-delete" in args:
        out, i = [], 0
        while i < len(args) and args[i] in ("-H", "-L", "-P", "-E", "-X", "-d", "-s", "-x", "-f"):
            out += args[i + 1:i + 2] if args[i] == "-f" else []
            i += 2 if args[i] == "-f" else 1
        while i < len(args) and not args[i].startswith(("-", "(", "!")):
            out, i = out + [args[i]], i + 1
        return out or ["."]
    if name == "git":
        sub, rest = git_sub(args)
        if sub == "clean" and any(a == "--force" or re.fullmatch(r"-[A-Za-z]*f[A-Za-z]*", a) for a in rest):
            pre = args[:len(args) - len(rest) - 1]
            base = [pre[k + 1] for k in range(len(pre) - 1) if pre[k] == "-C"]
            return [os.path.join(*base, p) for p in positionals(rest, ("-e", "--exclude")) or ["."]]
        if sub == "rm" and not {"--cached", "-n", "--dry-run"} & set(rest):
            pre = args[:len(args) - len(rest) - 1]
            base = [pre[k + 1] for k in range(len(pre) - 1) if pre[k] == "-C"]
            return [os.path.join(*base, p) for p in positionals(rest)] + \
                [UNKNOWN for a in rest if a.startswith("--pathspec-from-file")]
    return []


def last_answer(path):
    """(questions, answers, tool_use id) of the last AskUserQuestion answered after the owner's last prompt in the transcript
    tail, or None. A prompt queued during a turn counts as the owner's prompt; a sidechain entry never counts. Answers count
    only for an AskUserQuestion call seen in the tail, and any others fail closed. The questions come from the tool
    result, else from the call. task-protocol carries a copy of this reader; proofs/C6-caller.sh holds the two to one decision."""
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 2_000_000))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return None
    last, asked = None, {}
    for line in lines:
        if '"user"' not in line and '"AskUserQuestion"' not in line and '"queued_command"' not in line:
            continue
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if not isinstance(e, dict) or e.get("isSidechain"):
            continue
        c = (e.get("message") or {}).get("content")
        if e.get("type") == "assistant":
            for b in c if isinstance(c, list) else []:
                if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") == "AskUserQuestion":
                    asked[b.get("id")] = (b.get("input") or {}).get("questions") or []
            continue
        if e.get("type") == "attachment":
            last = None if (e.get("attachment") or {}).get("type") == "queued_command" else last
            continue
        if e.get("type") != "user" or e.get("isMeta"):
            continue
        if isinstance(c, list) and any(isinstance(b, dict) and b.get("type") == "tool_result" for b in c):
            r = e.get("toolUseResult")
            if isinstance(r, dict) and isinstance(r.get("answers"), dict) and r["answers"]:
                ids = [b.get("tool_use_id") for b in c if isinstance(b, dict) and b.get("type") == "tool_result"]
                last = (r.get("questions") or asked[ids[0]], r["answers"], ids[0]) if ids and all(i in asked for i in ids) else None
        elif c:
            last = None
    return last


def named(text, word):
    # A period right after the word counts as a boundary only when it ends a sentence: "planning." yes, "planning.md" no.
    return re.search(r"(?<![\w./-])" + re.escape(word) + r"(?![\w/-]|\.\S)", text) is not None


# The header of an approval question and the option label that approves.
PAIRS = {"Publish": "Publish", "Phase": "Move", "QA": "Record", "Bind": "Bind", "Register": "Record", "SQL": "Run",
         "Delete": "Delete"}


def phase_ask(tid, t, word):
    """How a phase move or a freeze happens: the session asks the owner one Phase question, then runs task-protocol itself."""
    vc = word == "validate-context"
    yes, no, cmd, q = (("approve and freeze", "leave the context unfrozen", f"--validate-context {t}",
                        f"Freeze the context of {tid} (validate-context)?") if vc else
                       ("approve the move", "stay in this phase", f"--phase {t} {word}", f"Move {tid} to {word}?"))
    return (f"the session asks the owner one AskUserQuestion with one question: header `Phase`, a text that names the task id "
            f"`{tid}` and the one word `{word}`, and no other phase and no other task, for example `{q}`, and exactly two "
            f"options, labelled `{PAIRS['Phase']}` ({yes}) and `Parked` ({no}); after `{PAIRS['Phase']}` it runs "
            f"`{TASK_PROTOCOL} {cmd}` itself")


def approval_round(qs):
    """True for a round of exactly one question whose header is a key of PAIRS and that offers its pair's label."""
    return (isinstance(qs, list) and len(qs) == 1 and isinstance(qs[0], dict) and qs[0].get("header") in PAIRS
            and any(isinstance(o, dict) and o.get("label") == PAIRS[qs[0]["header"]] for o in qs[0].get("options") or []))


def move_key(mode, arg):
    """(header, the word the text names, the alternatives of that word) of a gated task-protocol call; the word None
    asks for the task id alone."""
    if mode in ("--bind", "--round", "--answer"):
        return ("Bind" if mode == "--bind" else "Register"), arg if mode == "--answer" else None, ()
    return "Phase", "validate-context" if mode == "--validate-context" else arg, ORDER + ("validate-context",)


def move_approval(path, task_id, mode, arg, spent):
    """The tool_use id that approves `task-protocol <mode> <task> [arg]`, or None: the last AskUserQuestion answered
    after the owner's last prompt has one question with the mode's header, the owner chose its pair's label, the text names the
    task id and the word on word boundaries and no other alternative of the word, and the id is not in spent.
    task-protocol carries a copy of this function."""
    got = last_answer(path)
    if not got or len(got[0]) != 1 or not isinstance(got[0][0], dict) or got[2] in spent:
        return None
    header, word, alts = move_key(mode, arg)
    q, label = got[0][0], PAIRS[header]
    text = str(q.get("question"))
    ok = (word != "" and q.get("header") == header and got[1].get(q.get("question")) in (label, [label])
          and named(text, task_id) and (word is None or named(text, word)) and not any(named(text, x) for x in alts if x != word))
    return got[2] if ok else None


def asked(path, header):
    """The text of the last AskUserQuestion answered after the owner's last prompt when it is one question with this header
    and the owner chose its pair's label, else None."""
    got = last_answer(path)
    if not got or len(got[0]) != 1 or not isinstance(got[0][0], dict) or got[0][0].get("header") != header:
        return None
    q = got[0][0]
    return str(q.get("question")) if got[1].get(q.get("question")) in (PAIRS[header], [PAIRS[header]]) else None


def ask(header, names, example, yes, no, then):
    """How an owner step happens: the session asks the owner one approval question, then runs the command itself."""
    return (f"the session asks the owner one AskUserQuestion with one question: header `{header}`, a text that {names}, for "
            f"example `{example}`, and exactly two options, labelled `{PAIRS[header]}` ({yes}) and `Parked` ({no}); after "
            f"`{PAIRS[header]}` it runs {then} itself")


def bind_ask(tid, t, sid):
    return ask("Bind", f"names the task id `{tid}`", f"Bind this session to {tid}?", "bind the session", "stay as it is",
               f"`{TASK_PROTOCOL} --bind {t} --session {sid}`")


def register_ask(tid, t, qid=None):
    """The Register question of `--round` (qid None) or `--answer <qid>`."""
    if qid is None:
        return ask("Register", f"names the task id `{tid}`", f"Record the last question round of {tid}?", "record it",
                   "record nothing", f"`{TASK_PROTOCOL} --round {t}`")
    return ask("Register", f"names the task id `{tid}` and the question id `{qid}`", f"Record the owner's answer to {qid} of {tid}?",
               "record it", "record nothing", f"`{TASK_PROTOCOL} --answer {t} {qid} \"<answer>\"`")


def free(p):
    """True for a path strictly under a folder named .devwork or under a temporary folder, by its real path."""
    r = os.path.realpath(p)
    roots = {os.path.realpath(t) for t in TEMP + ((os.environ["TMPDIR"],) if os.environ.get("TMPDIR") else ())}
    return ".devwork" in r.split(os.sep)[:-1] or any(r.startswith(t + os.sep) for t in roots if t != os.sep)


def task_of(ref, cwd):
    """The real path of the task folder a task-protocol argument names, the folder or its context.md, else None."""
    p = os.path.realpath(os.path.join(cwd or "/", ref)) if ref else None
    return os.path.dirname(p) if p and os.path.basename(p) == "context.md" else p


def task_gate(folder):
    """(task id, spent approvals) of a task folder as task-protocol reads them: its gate.json, else the folder name."""
    try:
        g = json.load(open(os.path.join(folder, "gate.json"), encoding="utf-8"))
        return str(g["task_id"]), g.get("approvals") or []
    except (OSError, ValueError, KeyError, TypeError):
        return os.path.basename(folder or "") or "<task id>", []


def one_writer(p, st, via):
    if os.path.basename(p).lower() in PROTECTED or p.startswith(st["bind"] + os.sep) or p == st["bind"]:
        deny("R22 one writer", f"{via} writes {p}. gate.json, the ledger and the bind index are written only by task-protocol, "
             f"in every phase. Record an event with `{TASK_PROTOCOL} --event <logbook.jsonl> <type> \"<text>\"`; for a phase move "
             + phase_ask((st["gate"] or {}).get("task_id") or "<task id>", st["task"] or "<task>", "<phase>") + ".")


def check_path(path, st, via):
    if path is UNKNOWN or path in ("/dev/null", "/dev/stdout", "/dev/stderr", "/dev/tty") or path.startswith("/dev/fd/"):
        return
    p = os.path.realpath(path)
    one_writer(p, st, via)
    if st["error"]:
        deny("gate state", f"{st['error']} The write to {p} was not judged, so it is blocked.")


def judge_owner(cmd, cwd, transcript):
    """R08 and R09, in every session: a database client off the local profile, and a delete of a path outside a .devwork
    folder and the temporary folders, also behind a wrapper (rtk, env, timeout, sudo, ssh...), run only after the owner's
    answer to one approval question that names them. A write off the local profile never reaches here: validate-bash.sh,
    an earlier stage, refuses it whatever the answer. Outside both rules: a client or a delete inside a script file, a
    database driver or a delete in inline interpreter code, a delete behind an alias, a move out of a folder, and a
    truncation by a redirect."""
    whole = " ".join(cmd.split())
    dels = []
    _, argvs = analyse(cmd, cwd or UNKNOWN, {}, dels=dels)
    if (DB_CLIENT.search(cmd) or any(os.path.basename(a[0]) in DB_NAMES for a in argvs)) and not DB_LOCAL.search(cmd):
        text = asked(transcript, "SQL")
        if text is None or whole not in " ".join(text.split()):
            deny("R08 sql", "this command runs a database client on a profile that is not local, and the owner approves every read "
                 "there; a client inside a script file and a database driver in inline interpreter code are outside this "
                 "rule. To run it, " + ask("SQL", f"holds the whole command `{whole}`", f"Run on the remote profile: {whole}?",
                                           "run this read", "do not run it", "the same command") + ".")
    out = [p for p in dels if p is UNKNOWN or not free(p)]
    if not out:
        return
    paths, blind = sorted({p for p in out if p is not UNKNOWN}), UNKNOWN in out
    text = asked(transcript, "Delete")
    if text is None or not all(named(text, p) for p in paths) or blind and whole not in " ".join(text.split()):
        what = ", ".join(f"`{p}`" for p in paths) + (" and " if paths and blind else "") + ("a target the gate cannot resolve" * blind)
        names = (f"names every path it deletes, {', '.join(paths)}" if paths else "") + (", and " if paths and blind else "") \
            + (f"holds the whole command `{whole}`" if blind else "")
        deny("R09 delete", f"this command deletes {what}, outside a .devwork folder and the temporary folders, and the owner approves "
             "every such delete; a delete inside a script file, behind an alias or in inline interpreter code, a move out of "
             "a folder and a truncation by a redirect are outside this rule. To run it, "
             + ask("Delete", names, f"Delete {', '.join(paths) or whole}?", "delete it", "keep it", "the same command")
             + ".")


def judge_bash(cmd, cwd, st, transcript):
    targets, argvs = analyse(cmd, cwd or st.get("task") or "/", {})
    for argv in argvs:
        name = os.path.basename(argv[0])
        pr = positionals(argv[1:], ("-W", "-X", "-c", "-m"))[:1] if INTERP.match(name) else argv[:1]
        if not (pr and os.path.basename(pr[0]).lower() in PROTOCOL_NAMES):
            continue
        rest = argv[argv.index(pr[0]) + 1:]
        for mode in ("--bind", "--round", "--answer"):
            if mode not in rest:
                continue
            ref = (rest[rest.index(mode) + 1:][:1] or [""])[0]
            qid = (rest[rest.index(mode) + 2:][:1] or [""])[0] if mode == "--answer" else None
            target = task_of(ref, cwd or st["task"])
            # A bind may name another task; it is approved by that task's id and spent into that task's gate.json.
            tid, spent = task_gate(target) if mode == "--bind" else (
                (st["gate"]["task_id"], st["gate"].get("approvals") or []) if not st["error"] else ("<task id>", []))
            if (mode == "--bind" or not st["error"]) and move_approval(transcript, tid, mode, qid, spent):
                if mode == "--bind" or target == st["task"]:
                    continue
                deny("R02 own task", f"task-protocol {mode} names {ref}, which is not the bound task folder {st['task']}; an "
                     f"approval for {tid} records only in {tid}.")
            how = bind_ask(tid, ref or "<task>", "<session id>") if mode == "--bind" else \
                register_ask(tid, st["task"] or "<task>", None if qid is None else qid or "<Qn>")
            deny(f"R02 {move_key(mode, qid)[0].lower()}", f"task-protocol {mode} writes gate.json"
                 f"{' and the bind index' if mode == '--bind' else ''}, and the owner approves it. To run it, {how}.")
        flags = sorted(a for a in rest if a.startswith("-"))
        task = st["task"] or "<task>"
        # Any redirect, pipe, list or substitution is refused on the raw text, so 2>&1 is caught with no file target.
        alone = len(argvs) == 1 and not re.search(r"[$`<>|&;]", cmd)
        own = lambda mode: bool(st["task"] and (w := rest[rest.index(mode) + 1:][:1]) and os.path.isabs(w[0])
                                and os.path.realpath(w[0]) == st["task"])
        how = (f"the whole command, on its own task folder written as an absolute path: no second command, no other option, "
               "no redirect, and no $, backtick, <, >, |, & or ; in the text")
        modes = [m for m in ("--question", "--measured") if m in argv]
        if modes and (len(modes) > 1 or not alone or not own(modes[0]) or flags not in (
                [modes[0]], sorted([modes[0], {"--question": "--owner", "--measured": "--pointer"}[modes[0]]]))):
            deny("R03 question register", f"a bound session runs, as {how}, either `{TASK_PROTOCOL} --question {task} \"<text>\" "
                 f"--owner claude|user` or `{TASK_PROTOCOL} --measured {task} <Qn> \"<result>\" --pointer <file in the task>`.")
        for mode in ("--phase", "--validate-context"):
            if mode not in argv:
                continue
            arg = "" if mode == "--validate-context" else (rest[rest.index(mode) + 2:][:1] or [""])[0]
            # The owner approves only the freeze and the moves into execution and closed; a target the gate cannot read is
            # still gated, and so is any move of a broken binding.
            if mode == "--phase" and arg in ORDER and arg not in ("execution", "closed") and not st["error"]:
                continue
            _, word, _ = move_key(mode, arg)
            tid = st["gate"]["task_id"] if not st["error"] else "<task id>"
            if not st["error"] and move_approval(transcript, tid, mode, arg, st["gate"].get("approvals") or []):
                ref = (rest[rest.index(mode) + 1:][:1] or [""])[0]
                if task_of(ref, cwd or st["task"]) == st["task"]:
                    continue
                deny("R02 own task", f"task-protocol {mode} names {ref or 'no task'}, which is not the bound task folder "
                     f"{st['task']}; an approval for {tid} moves only {tid}.")
            deny("R02 phase moves", f"task-protocol {mode} changes gate.json, and only the owner approves it. To run it, "
                 f"{phase_ask(tid, task, word or '<target>')}.")
    for path, src in targets:
        if not src:
            check_path(path, st, "This Bash command")
        elif path is not UNKNOWN:
            one_writer(os.path.realpath(path), st, "This Bash command's hard link (ln without -s)")


def judge_ask(inp, st):
    qs = inp.get("questions") or []
    if len(qs) > 4:
        deny("R03 question rounds", f"{len(qs)} questions in one round; the cap is 4. Keep the 4 that only the owner can answer.")
    if st["error"]:
        return
    g = st["gate"]
    # The round rules are discovery's; an approval round asks the owner to decide an action, never to answer research.
    if g["phase"] != "discovery" or approval_round(qs):
        return
    mark = os.path.join(st["task"], ROUND_MARK)
    if os.path.lexists(mark):
        deny("R03 question rounds", f"{mark} says the last AskUserQuestion round was not recorded, so the round count is "
             f"unknown. To record it, {register_ask(g['task_id'], st['task'])}, which also removes the mark.")
    rounds = g.get("rounds") or 0
    if rounds >= 2:
        deny("R03 question rounds", f"gate.json records rounds={rounds}; the cap is 2, so no third AskUserQuestion round. "
             "Decide from the evidence and state the assumption; the owner opens another round himself if he wants one.")
    for q in g.get("questions") or []:
        if q.get("owner") == "claude" and q.get("status") == "open":
            deny("R03 research before questions", f"{q.get('id')} is measurable and still open: {q.get('q')} Measure it first, write the "
                 f"measurement to a file in the task, and close it with `{TASK_PROTOCOL} --measured {st['task']} {q.get('id')} "
                 f"\"<result>\" --pointer <that file>`; to record the owner's own answer instead, "
                 f"{register_ask(g['task_id'], st['task'], q.get('id'))}.")


def state(sid):
    bind = os.environ.get("GATE_BIND_DIR") or os.path.join(
        os.environ.get("CLAUDE_CONFIG_DIR") or os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "state", "bind")
    if not sid or not re.fullmatch(r"[A-Za-z0-9_-]+", sid):
        return None
    idx = os.path.join(bind, sid)
    try:
        raw = open(idx, encoding="utf-8").read().strip()
    except FileNotFoundError:
        return None
    st = {"bind": os.path.realpath(bind), "task": None, "gate": None, "error": None}
    fix = f"To re-bind, {bind_ask('<task id>', '<task>', sid)}; or the owner removes {idx} to unbind."
    if not raw or not os.path.isdir(raw):
        st["error"] = f"The bind index {idx} names no task folder ({raw or 'empty'}). {fix}"
        return st
    st["task"] = os.path.realpath(raw)
    gp = os.path.join(st["task"], "gate.json")
    try:
        g = json.load(open(gp, encoding="utf-8"))
        if not isinstance(g, dict) or g.get("phase") not in ORDER:
            raise ValueError(f"phase {g.get('phase') if isinstance(g, dict) else '?'!r} is not one of {', '.join(ORDER)}")
    except (OSError, ValueError) as e:
        st["error"] = f"{gp} is unreadable ({type(e).__name__}: {e}). {fix}"
        return st
    if sid not in (g.get("sessions") or []):
        st["error"] = f"{gp} does not list session {sid} in sessions, so the bind index is stale. {fix}"
        return st
    st["gate"] = g
    return st


def main():
    ev = json.loads(sys.stdin.read() or "null")
    if not isinstance(ev, dict):
        deny("gate input", "the hook received no JSON object, so the call was not judged.")
    tool, inp = ev.get("tool_name"), ev.get("tool_input") or {}
    if tool == "Bash" and OWNER_HINT.search(inp.get("command") or ""):
        judge_owner(inp.get("command") or "", ev.get("cwd"), ev.get("transcript_path") or "")
    st = state(ev.get("session_id"))
    if st is None:
        return
    if tool == "Bash":
        judge_bash(inp.get("command") or "", ev.get("cwd"), st, ev.get("transcript_path") or "")
    elif tool in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
        path = inp.get("file_path") or inp.get("notebook_path") or ""
        check_path(path if os.path.isabs(path) else os.path.join(ev.get("cwd") or "/", path), st, tool)
    elif tool == "AskUserQuestion":
        judge_ask(inp, st)


if __name__ == "__main__":
    try:
        main()
    except Deny as d:
        print(d, file=sys.stderr)
        sys.exit(2)
    except Exception as e:
        print(f"BLOCKED by gate (internal error): {type(e).__name__}: {e}. The call was not judged, so it is blocked; "
              f"report this line. The owner can unbind the session by removing its file under the bind dir.", file=sys.stderr)
        sys.exit(2)
    sys.exit(0)

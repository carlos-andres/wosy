#!/opt/homebrew/bin/python3
"""audit-wiring: audit a Claude Code home for wiring defects (LEAK, DUPLICATE, OVERLAP, ORDER). Read-only.

Usage: audit-wiring.py [--selftest | /path/to/.claude]   default $CLAUDE_HOME, $CLAUDE_CONFIG_DIR, $HOME/.claude"""
import functools
import itertools
import json
import locale
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

try:
    locale.setlocale(locale.LC_ALL, "")
except locale.Error:
    pass
sys.stdout.reconfigure(encoding="utf-8", errors="surrogateescape")
sys.stderr.reconfigure(encoding="utf-8", errors="surrogateescape")

# Read from the environment because Python coerces a C LC_CTYPE to C.UTF-8 (PEP 538) and the shell tools do not.
CTYPE = next((v for k in ("LC_ALL", "LC_CTYPE", "LANG") if (v := os.environ.get(k)) and not (k == "LC_CTYPE" and v == "C.UTF-8")), "")
# [[:space:]] of grep and sed on this machine: Python's isspace() minus U+001C-U+001F and U+0085.
SP = " \t\n\v\f\r" + ("\xa0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000" if re.search("utf-?8", CTYPE, re.I) else "")
BLANK = re.compile(f"[{SP}]*")
COMMENT = re.compile(f"[{SP}]*#")
PATHTOK = re.compile(r"\.sh\Z|\.py\Z|\A/")
LIBRE = re.compile(rb"\$\{HOME\}/\.claude/hooks/lib/[A-Za-z0-9_.-]+\.sh")
COLL = functools.cmp_to_key(lambda a, b: locale.strcoll(a, b) or (a > b) - (a < b))
HOME = os.environ.get("HOME", "")
FINDINGS = 0


def out(s=""):
    print(s)


def block(msg):
    print(msg, file=sys.stderr)
    sys.exit(1)


def fail(kind, text):
    global FINDINGS
    FINDINGS += 1
    out(f"  [{kind}] {text}")


class JqError(Exception):
    pass


def jtype(v):
    return {type(None): "null", bool: "boolean", int: "number", float: "number", str: "string", list: "array", dict: "object"}[type(v)]


def idx(v, k):
    if v is None:
        return None
    if isinstance(v, dict) and isinstance(k, str):
        return v.get(k)
    if isinstance(v, list) and isinstance(k, int):
        return v[k] if -len(v) <= k < len(v) else None
    raise JqError(f"Cannot index {jtype(v)} with {jtype(k)}")


def each(v):
    if isinstance(v, (dict, list)):
        return list(v.values()) if isinstance(v, dict) else v
    raise JqError(f"Cannot iterate over {jtype(v)}")


def keys(v):
    if isinstance(v, (dict, list)):
        return list(v) if isinstance(v, dict) else list(range(len(v)))
    raise JqError(f"{jtype(v)} has no keys")


def alt(v, default):
    return default if v is None or v is False else v


def hooks_of(group):
    h = idx(group, "hooks")
    return each(h) if isinstance(h, (dict, list)) else []


def add(x, y):
    if isinstance(x, list) and isinstance(y, list):
        return x + y
    if isinstance(x, dict) and isinstance(y, dict):
        return {**x, **y}
    raise JqError(f"{jtype(x)} and {jtype(y)} cannot be added")


def mul(x, y):
    if not (isinstance(x, dict) and isinstance(y, dict)):
        raise JqError(f"{jtype(x)} and {jtype(y)} cannot be multiplied")
    r = dict(x)
    for k, v in y.items():
        r[k] = mul(r[k], v) if isinstance(r.get(k), dict) and isinstance(v, dict) else v
    return r


def raw(v):
    return v if isinstance(v, str) else json.dumps(v, indent=2, ensure_ascii=False)


def tsv_field(v):
    if isinstance(v, str):
        return v.replace("\\", "\\\\").replace("\t", "\\t").replace("\n", "\\n").replace("\r", "\\r")
    if v is None or isinstance(v, (bool, int, float)):
        return "" if v is None else json.dumps(v)
    raise JqError(f"{jtype(v)} is not valid in a csv row")


def jq_error(e, where):
    print(f"jq: error (at {where}:0): {e}", file=sys.stderr)


def parse(path):
    """The JSON documents of a file as jq reads them, or None when jq would reject it."""
    try:
        text = open(path, "rb").read().decode("utf-8", "replace")
        docs, i, dec, ws = [], 0, json.JSONDecoder(), re.compile(r"[ \t\n\r]*")
        while (i := ws.match(text, i).end()) < len(text):
            v, i = dec.raw_decode(text, i)
            docs.append(v)
        return docs
    except (OSError, ValueError, RecursionError):
        return None


def truthy(docs):
    return bool(docs) and docs[-1] is not None and docs[-1] is not False


def merge(a, b):
    ah, bh = alt(idx(a, "hooks"), {}), alt(idx(b, "hooks"), {})
    hooks = {}
    for ev in sorted(set(keys(ah) + keys(bh)), key=lambda k: (isinstance(k, str), k)):
        if not isinstance(ev, str):
            raise JqError("Cannot index object with number")
        hooks[ev] = add(alt(idx(ah, ev), []), alt(idx(bh, ev), []))
    return mul(a, {"hooks": hooks})


def flatten(docs):
    rows = []
    for doc in docs:
        try:
            h = alt(idx(doc, "hooks"), {})
            for ev in keys(h):
                for g in each(idx(h, ev)):
                    m = alt(idx(g, "matcher"), "<none>")
                    for hk in hooks_of(g):
                        rows.append("\t".join(tsv_field(x) for x in (ev, m, alt(idx(hk, "command"), ""))))
        except JqError as e:
            jq_error(e, "merged.json")
    return rows


def bash_group(docs):
    """The Bash group commands as output lines, and False when jq would fail on a document (pipefail)."""
    lines, ok = [], True
    for doc in docs:
        try:
            cmds = []
            for g in each(alt(idx(idx(doc, "hooks"), "PreToolUse"), [])):
                if idx(g, "matcher") == "Bash":
                    cmds += [c for c in (idx(hk, "command") for hk in hooks_of(g)) if c is not None and c is not False]
            for c in cmds:
                lines += raw(c).split("\n")
        except JqError:
            ok = False
    return lines, ok


def read_tab(line, n):
    """bash `IFS=$'\\t' read -r` into n names: tabs are IFS whitespace, so runs of them collapse."""
    s = line.strip("\t")
    parts = re.split(r"\t+", s, maxsplit=n - 1) if s else []
    return parts + [""] * (n - len(parts))


def awk_fields(s):
    s = s.strip(" \t\n")
    return re.split(r"[ \t\n]+", s) if s else []


def runs(items):
    return [(k, len(list(g))) for k, g in itertools.groupby(sorted(items, key=COLL))]


def hook_files(hooks_dir, ext):
    try:
        names = os.listdir(hooks_dir)
    except OSError:
        return []
    return sorted((n for n in names if n.endswith(ext) and not n.startswith(".")), key=COLL)


def lines_of(text):
    parts = text.split("\n")
    return parts[:-1] if parts[-1] == "" else parts


def section(title):
    out(f"\n== {title} ==")
    return FINDINGS


def closing(start):
    if FINDINGS == start:
        out("  none")


def audit(home):
    settings, stages, local = f"{home}/settings.json", f"{home}/hooks/dispatch-bash.stages", f"{home}/settings.local.json"
    if not os.path.isfile(settings):
        block(f"[FAIL] no settings.json at {settings}")
    sdocs = parse(settings)
    if sdocs is None or not truthy(sdocs):
        block(f"[FAIL] {settings} is not valid JSON")

    state, merged = "absent", sdocs
    if os.path.isfile(local):
        ldocs = parse(local)
        if ldocs is not None and truthy(ldocs):
            state, both = "read", sdocs + ldocs
            try:
                merged = [merge(both[0], both[1] if len(both) > 1 else None)]
            except JqError as e:
                jq_error(e, local)
                merged = []
        else:
            state = "unparseable"

    out(f"Auditing {home}")
    rows = flatten(merged)
    group, ok = bash_group(merged)
    owns = ok and any("dispatch-bash.sh" in line or "dispatch-bash.py" in line for line in group)
    from_stages = owns and os.access(stages, os.R_OK)
    if from_stages:
        try:
            text = open(stages, "rb").read().decode("utf-8", "surrogateescape")
        except OSError:
            text = ""
        chain = [l for l in (l[1:] if l[:1] in "?!" else l for l in lines_of(text)) if not COMMENT.match(l) and not BLANK.fullmatch(l)]
    else:
        chain = [l for l in group if not BLANK.fullmatch(l)]
    cmds = [r.split("\t")[2] for r in rows] + chain
    out(f"Wired hook entries: {len(rows)}")

    out("\n== SOURCES - what this audit read, and what it cannot see ==")
    out(f"  read: {settings}")
    if from_stages:
        out(f"  read: {stages}")
        out("        the dispatcher owns the Bash group, so the stage list IS the effective chain")
    else:
        out("  read: the Bash group inside settings.json, which is the effective chain here")
        if os.path.exists(stages):
            if owns:
                out(f"  IGNORED: {stages} exists but is NOT READABLE, so the chain falls back to settings.json")
            else:
                out(f"  IGNORED: {stages} exists but no dispatcher owns the Bash group, so it is not the chain")
    if state == "read":
        out(f"  read: {local}")
        out("        its hooks fire alongside settings.json, so they are counted here")
    elif state == "unparseable":
        out(f"  IGNORED: {local} exists but is NOT VALID JSON, so its hooks are NOT counted")
    else:
        out(f"  absent: {local}, so this home has no local hook overlay")
    out("  NOT read: plugin configuration. This audit cannot see a hook that a plugin wires,")
    out("            because a plugin hook never appears in settings.json.")
    out("  NOT read: skills, agents and output styles. None of them wires a hook.")
    out("  The verdict below covers the sources listed as read. It is not a claim that nothing else runs.")

    start = section("LEAK - wired but missing on disk")
    for row in rows:
        ev, m, cmd = row.split("\t")
        lex = shlex.shlex(cmd, posix=True)
        # No escape character: the row is tsv-escaped, so a backslash in it is literal text.
        lex.whitespace_split, lex.commenters, lex.escape = True, "", ""
        try:
            words = list(lex)
        except ValueError:
            words = cmd.replace('"', "").replace("'", "").split(" ")
        toks = [t for t in words if PATHTOK.search(t)]
        if not toks:
            continue
        path = toks[-1]
        path = HOME + path[7:] if path.startswith("${HOME}") else path
        path = HOME + path[1:] if path.startswith("~") else path
        if path.startswith("/") and not os.path.exists(path):
            fail("LEAK", f"{ev}/{m}: points at a missing file -> {path}")
    closing(start)

    hooks_dir = f"{home}/hooks"
    start = section("LEAK - present on disk, wired nowhere")
    if os.path.isdir(hooks_dir):
        for n in hook_files(hooks_dir, ".sh") + hook_files(hooks_dir, ".py"):
            if os.path.exists(f"{hooks_dir}/{n}") and not any(re.search(rf"(?<![\w.-]){re.escape(n)}(?![\w.-])", c) for c in cmds):
                fail("LEAK", f"hooks/{n} exists but nothing wires it")
    closing(start)

    start = section("DUPLICATE - same command twice in one matcher group")
    for row, n in runs(rows):
        if n > 1:
            fail("DUPLICATE", f"{' '.join(awk_fields(row))} -> wired {n} times in the same group, so it runs {n}x per call")
    closing(start)

    start = section("OVERLAP - one tool matched by two groups in the same event")
    seen, tools = set(), []
    for row in rows:
        ev, m = row.split("\t")[:2]
        if (ev, m) not in seen:
            seen.add((ev, m))
            tools += [f"{ev}\t{p}" for p in m.split("|") if p not in ("", "<none>")]
    for line, n in runs(tools):
        if n > 1:
            w = awk_fields(line) + ["", ""]
            _, ev, tool = read_tab(f"{n}\t{w[0]}\t{w[1]}", 3)
            fail("OVERLAP", f"{ev}: tool '{tool}' is matched by {n} groups - every hook in all {n} fires on one call")
    closing(start)

    start = section("ORDER - PreToolUse Bash chain")
    first, last = (chain[0], chain[-1]) if chain else ("", "")
    depth = len([l for l in chain if l])
    out(f"  chain length: {depth}")
    if any("rtk hook claude" in c for c in cmds):
        if first == "rtk hook claude":
            out("  rtk is first")
        else:
            fail("ORDER", f"rtk is wired but not first (first is: {first or '<none>'}) - later guards judge a command that never runs")
    if any("secret_guard.py" in c for c in cmds):
        if "secret_guard.py" in last:
            out("  secret_guard.py is last")
        else:
            fail("ORDER", f"secret_guard.py is wired but not last (last is: {last or '<none>'})")
    if depth > 8:
        fail("OVERLAP", f"Bash chain is {depth} hooks deep - every Bash call pays all of them")
    closing(start)

    start = section("LEAK - hook sources a missing library")
    if os.path.isdir(hooks_dir):
        for n in hook_files(hooks_dir, ".sh"):
            f = f"{hooks_dir}/{n}"
            try:
                data = open(f, "rb").read() if os.path.exists(f) else b""
            except OSError:
                data = b""
            libs = [x.decode("utf-8", "surrogateescape") for x in LIBRE.findall(data)]
            if libs and b"\0" in data:
                libs = [f"Binary file {f} matches"]
            for lib in sorted(set(libs), key=COLL):
                resolved = HOME + lib[7:] if lib.startswith("${HOME}") else lib
                if not os.path.exists(resolved):
                    fail("LEAK", f"hooks/{n} sources a missing lib -> {resolved}")
    closing(start)

    out("\n----------------------------------------")
    out(f"CLEAN. {len(rows)} wired entries, 0 findings." if FINDINGS == 0 else f"{FINDINGS} finding(s) across {len(rows)} wired entries.")
    sys.exit(0 if FINDINGS == 0 else 1)


def selftest():
    me = os.path.abspath(__file__)
    base = os.confstr(65537)  # _CS_DARWIN_USER_TEMP_DIR: BSD `mktemp -d` puts its folder here whatever TMPDIR says
    temps, failed = [], 0

    def home():
        temps.append(tempfile.mkdtemp(prefix="tmp.", dir=base))
        return temps[-1] + "/.claude"

    def put(path, text, mode=None):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)
        if mode is not None:
            os.chmod(path, mode)

    def st(label, got, want):
        nonlocal failed
        if got == want:
            out(f"  [OK]   control: {label} -> {got}, expected {want}")
        else:
            out(f"  [FAIL] control: {label} -> {got}, expected {want}")
            failed += 1

    disp = '{"hooks":{"PreToolUse":[{"matcher":"Bash","hooks":[{"type":"command","command":"bash %s/hooks/dispatch-bash.sh"}]}]}}\n'
    try:
        A, B, C, E, D = home(), home(), home(), home(), home()
        for h, stage_mode in ((A, None), (C, 0)):
            put(f"{h}/hooks/dispatch-bash.sh", "#!/bin/sh\nexit 0\n", 0o755)
            put(f"{h}/hooks/dispatch-bash.stages", "# stages\n", stage_mode)
            put(f"{h}/settings.json", disp % h)
        put(f"{B}/settings.json", "{}\n")
        gone = f"'{E}/hooks/gone.sh'"
        put(f"{E}/settings.json", '{"hooks":{"PostToolUse":[{"matcher":"Edit","hooks":[{"type":"command","command":"[ ! -f %s ] || %s hook"}]}]}}\n' % (gone, gone))
        os.makedirs(f"{E}/hooks", exist_ok=True)
        put(f"{D}/hooks/local-probe.sh", "#!/bin/sh\nexit 0\n", 0o755)
        put(f"{D}/settings.local.json", '{"hooks":{"SessionStart":[{"hooks":[{"type":"command","command":"%s/hooks/local-probe.sh"}]}]}}\n' % D)
        put(f"{D}/settings.json", "{}\n")

        o = {h: subprocess.run([sys.executable, me, h], stdout=subprocess.PIPE, stderr=subprocess.STDOUT).stdout.decode("utf-8", "surrogateescape") for h in (A, B, C, D, E)}
        has = lambda h, s: "yes" if s in o[h] else "no"

        st("a home with a stage list reports it READ", has(A, f"read: {A}/hooks/dispatch-bash.stages"), "yes")
        st("a home with no stage list does NOT report it read", has(B, "hooks/dispatch-bash.stages"), "no")
        st("a home with no stage list names settings.json as the chain source", has(B, "the Bash group inside settings.json"), "yes")
        st("a home WITH a stage list does not also claim settings.json is the chain source", has(A, "the Bash group inside settings.json"), "no")
        st("each home names its OWN settings.json", has(A, f"read: {A}/settings.json"), "yes")
        st("one home never names the other home", has(A, B), "no")
        st("an unreadable stage list is reported as unreadable", has(C, "is NOT READABLE"), "yes")
        st("an unreadable stage list is not blamed on a missing dispatcher", has(C, "no dispatcher owns the Bash group"), "no")
        st("the plugin boundary is stated", has(A, "cannot see a hook that a plugin wires"), "yes")
        st("the verdict is scoped to the listed sources", has(A, "not a claim that nothing else runs"), "yes")
        st("a home with settings.local.json reports it READ", has(D, f"read: {D}/settings.local.json"), "yes")
        st("its hook is counted, so the overlay is parsed and not just named", has(D, "Wired hook entries: 1"), "yes")
        st("a home without one says so instead of staying silent", has(A, "so this home has no local hook overlay"), "yes")
        st("a quoted path to a missing file is reported, not skipped", has(E, "points at a missing file"), "yes")
    finally:
        for t in temps:
            shutil.rmtree(t, ignore_errors=True)
    out()
    if failed == 0:
        out("SELFTEST OK. 14 controls, 0 failed.")
        sys.exit(0)
    out(f"SELFTEST FAILED. {failed} of 14 controls failed.")
    sys.exit(1)


if __name__ == "__main__":
    args = sys.argv[1:]
    if args[:1] == ["--selftest"]:
        selftest()
    audit((args[0] if args else "") or os.environ.get("CLAUDE_HOME") or os.environ.get("CLAUDE_CONFIG_DIR") or f"{HOME}/.claude")

#!/opt/homebrew/bin/python3
"""Run the Bash PreToolUse stages in order inside one hook entry (port of dispatch-bash.sh).

The stage list, the verdicts and every message are the old script's. Where the old script
leaned on jq 1.8, GNU timeout or bash 5.3, their observable behaviour is reproduced here."""
import decimal
import errno
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile

SELF = b""
NOV = object()
JOB = b'timeout "${STAGE_TIMEOUT}" ${line} < "${TMP}/in.json" > "${TMP}/out" 2> "${TMP}/err"'
# `command -v` finds these without a file: bash 5.3 builtins, keywords, and the script's function.
BASH_NAMES = set(b". : [ alias bg bind break builtin caller cd command compgen complete compopt continue declare dirs "
                 b"disown echo enable eval exec exit export false fc fg getopts hash help history jobs kill let local "
                 b"logout mapfile popd printf pushd pwd read readarray readonly return set shift shopt source suspend "
                 b"test times trap true type typeset ulimit umask unalias unset wait if then else elif fi case esac for "
                 b"select while until do done in function time { } ! [[ ]] coproc block".split())
TRY_HELP = b"Try 'timeout --help' for more information.\n"
UNIT = {b"": 1, b"s": 1, b"m": 60, b"h": 3600, b"d": 86400}


def say(data):
    try:
        sys.stderr.buffer.write(data)
        sys.stderr.buffer.flush()
    except (OSError, AttributeError, ValueError):
        pass


def block(msg):
    say(b"BLOCKED by bash-chain: " + msg + b"\n")
    sys.exit(2)


def deny(msg):
    say(msg + b"\n")
    sys.exit(2)


def subst(data, line):
    """What `$(...)` keeps: NUL bytes dropped with bash's warning, trailing newlines stripped."""
    if b"\0" in data:
        say(SELF + b": line %d: warning: command substitution: ignored null byte in input\n" % line)
        data = data.replace(b"\0", b"")
    return data.rstrip(b"\n")


# jq 1.8.2: its parser, its number literals, its dump and the three filters the old script ran.

class JqError(Exception):
    pass


class JqIndex(Exception):
    pass


class Key:
    def __init__(self, k):
        self.k = k


class Num:
    # decNumber's context in jq: Etiny of this context is jq's -1147483646.
    CTX = decimal.Context(prec=147483648, Emax=999999999, Emin=-999999999, rounding=decimal.ROUND_HALF_UP, traps=[])
    SYNTAX = re.compile(rb"[+-]?(?:(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?|(?i:inf(?:inity)?|s?nan))")

    def __init__(self, lit):
        self.d = self.CTX.create_decimal(lit.decode())

    def __str__(self):
        if self.d.is_nan():
            return "null"
        if self.d.is_infinite():
            return ("-" if self.d < 0 else "") + "1.7976931348623157e+308"
        return str(self.d)


ESC = {98: b"\b", 102: b"\f", 116: b"\t", 110: b"\n", 114: b"\r"}
HEX4 = re.compile(rb"[0-9a-fA-F]{4}")
STR_SPECIAL = re.compile(rb"[\x00-\x1f\\]")
STR_RUN = re.compile(rb'["\\]')


def jq_utf8(b):
    try:
        return b.decode("utf-8")
    except UnicodeDecodeError:
        pass
    out, i, n = [], 0, len(b)
    while i < n:
        c = b[i]
        size = 1 if c < 0x80 else 2 if 0xC2 <= c <= 0xDF else 3 if 0xE0 <= c <= 0xEF else 4 if 0xF0 <= c <= 0xF4 else 0
        if size == 1:
            out.append(chr(c))
            i += 1
            continue
        if size == 0 or i + size > n:
            out.append("\ufffd")
            i = i + 1 if size == 0 else n
            continue
        cp, k = c & (0xFF >> (size + 1)), 1
        while k < size and 0x80 <= b[i + k] <= 0xBF:
            cp = cp << 6 | b[i + k] & 0x3F
            k += 1
        bad = k < size or cp < (0, 0, 0x80, 0x800, 0x10000)[size] or 0xD800 <= cp <= 0xDFFF or cp > 0x10FFFF
        out.append("\ufffd" if bad else chr(cp))
        i += k
    return "".join(out)


class Parser:
    def __init__(self):
        self.stack, self.next, self.tok, self.st, self.line, self.col, self.at_eof = [], NOV, bytearray(), 0, 1, 0, False

    def err(self, msg):
        raise JqError("%s at %sline %d, column %d" % (msg, "EOF at " if self.at_eof else "", self.line, self.col))

    def value(self, v):
        if self.next is not NOV:
            self.err("Expected separator between values")
        self.next = v

    def done(self, out):
        if not self.stack and self.next is not NOV:
            out, self.next = self.next, NOV
        return out

    def literal(self):
        t = bytes(self.tok)
        if not t:
            return
        if t[:1] == b"'":
            self.err("Invalid string literal; expected \", but got '")
        pattern = {b"t": b"true", b"f": b"false"}.get(t[:1]) or (b"null" if t[:2] == b"nu" else None)
        if pattern:
            if t != pattern:
                self.err("Invalid literal")
            v = {b"true": True, b"false": False, b"null": None}[pattern]
        elif Num.SYNTAX.fullmatch(t):
            v = Num(t)
        else:
            self.err("Invalid numeric literal")
        self.value(v)
        self.tok.clear()

    def string(self):
        t, out, i = bytes(self.tok), bytearray(), 0
        while i < len(t):
            m = STR_SPECIAL.search(t, i)
            out += t[i:m.start() if m else len(t)]
            if not m:
                break
            i = m.start() + 1
            if t[m.start()] != 92:
                self.err("Invalid string: control characters from U+0000 through U+001F must be escaped")
            if i >= len(t):
                self.err("Expected escape character at end of string")
            c = t[i]
            i += 1
            if c in b'\\"/':
                out.append(c)
            elif c in ESC:
                out += ESC[c]
            elif c == 117:
                if i + 4 > len(t):
                    self.err("Invalid \\uXXXX escape")
                if not HEX4.fullmatch(t[i:i + 4]):
                    self.err("Invalid characters in \\uXXXX escape")
                cp = int(t[i:i + 4], 16)
                i += 4
                if 0xD800 <= cp <= 0xDBFF:
                    lo = int(t[i + 2:i + 6], 16) if t[i:i + 2] == b"\\u" and HEX4.fullmatch(t[i + 2:i + 6]) else -1
                    if not 0xDC00 <= lo <= 0xDFFF:
                        self.err("Invalid \\uXXXX\\uXXXX surrogate pair escape")
                    i += 6
                    cp = 0x10000 + ((cp - 0xD800) << 10 | (lo - 0xDC00))
                out += chr(cp).encode("utf-8", "surrogatepass")
            else:
                self.err("Invalid escape")
        self.value(jq_utf8(bytes(out)))
        self.tok.clear()

    def token(self, ch):
        s, n = self.stack, self.next
        if ch in b"[{":
            if len(s) >= 10000:
                self.err("Exceeds depth limit for parsing")
            if n is not NOV:
                self.err("Expected separator between values")
            s.append([] if ch == 91 else {})
        elif ch == 58:
            if n is NOV:
                self.err("Expected string key before ':'")
            if not s or type(s[-1]) is not dict:
                self.err("':' not as part of an object")
            if type(n) is not str:
                self.err("Object keys must be strings")
            s.append(Key(n))
            self.next = NOV
        elif ch == 44:
            if n is NOV:
                self.err("Expected value before ','")
            if not s:
                self.err("',' not as part of an object or array")
            if type(s[-1]) is list:
                s[-1].append(n)
            elif type(s[-1]) is Key:
                k = s.pop()
                s[-1][k.k] = n
            else:
                self.err("Objects must consist of key:value pairs")
            self.next = NOV
        elif ch == 93:
            if not s or type(s[-1]) is not list:
                self.err("Unmatched ']'")
            if n is not NOV:
                s[-1].append(n)
            elif s[-1]:
                self.err("Expected another array element")
            self.next = s.pop()
        else:
            if not s:
                self.err("Unmatched '}'")
            if n is not NOV:
                if type(s[-1]) is not Key:
                    self.err("Objects must consist of key:value pairs")
                k = s.pop()
                s[-1][k.k] = n
            else:
                if type(s[-1]) is not dict:
                    self.err("Unmatched '}'")
                if s[-1]:
                    self.err("Expected another key-value pair")
            self.next = s.pop()

    def scan(self, ch):
        self.col += 1
        if ch == 10:
            self.line += 1
            self.col = 0
        out = NOV
        if self.st == 0:
            if ch in b' \t\r\n"[,]{:}':
                self.literal()
                out = self.done(out)
                if ch == 34:
                    self.st = 1
                elif ch in b"[,]{:}":
                    self.token(ch)
                out = self.done(out)
            else:
                self.tok.append(ch)
        elif ch == 34 and self.st == 1:
            self.string()
            self.st = 0
            out = self.done(out)
        else:
            self.tok.append(ch)
            self.st = 2 if ch == 92 and self.st == 1 else 1
        return out

    def eof(self):
        self.at_eof = True
        if self.st != 0:
            self.err("Unfinished string")
        self.literal()
        if self.stack:
            self.err("Unfinished JSON term")
        return self.next


def jq_values(data):
    """Yield (value, input line count) per value of a jq input stream; a parse error raises JqError."""
    i = b = 0
    while i < len(data) and b < 3:
        if data[i] == b"\xef\xbb\xbf"[b]:
            i, b = i + 1, b + 1
        elif b == 0:
            b = 3
        else:
            raise JqError("Malformed BOM")
    p, lines, pos = Parser(), 0, 0
    # jq reads its input with fgets into a 4092-byte buffer and counts a line per chunk with a newline.
    while pos < len(data):
        nl = data.find(b"\n", pos, pos + 4091)
        end = nl + 1 if nl >= 0 else min(pos + 4091, len(data))
        lines += nl >= 0
        j = max(pos, i)
        while j < end:
            if p.st == 1:
                m = STR_RUN.search(data, j, end)
                k = m.start() if m else end
                if k > j:
                    p.tok += data[j:k]
                    last = data.rfind(b"\n", j, k)
                    p.line, p.col = (p.line + data.count(b"\n", j, k), k - last - 1) if last >= 0 else (p.line, p.col + k - j)
                    j = k
                    continue
            v = p.scan(data[j])
            j += 1
            if v is not NOV:
                yield v, lines
        pos = end
    v = p.eof()
    if v is not NOV:
        yield v, lines


def kind(v):
    return {type(None): "null", bool: "boolean", Num: "number", str: "string", list: "array", dict: "object"}[type(v)]


def jstr(s):
    return '"' + re.sub(r'[\x00-\x1f"\\\x7f]', lambda m: ESC_OUT.get(m.group(), "\\u%04x" % ord(m.group())), s) + '"'


ESC_OUT = {'"': '\\"', "\\": "\\\\", "\b": "\\b", "\f": "\\f", "\n": "\\n", "\r": "\\r", "\t": "\\t"}


def dump(v, pretty=False):
    parts = []
    put(v, pretty, 0, parts)
    return "".join(parts)


def put(v, pretty, lvl, parts):
    if v is None or v is True or v is False:
        parts.append({None: "null", True: "true", False: "false"}[v])
    elif type(v) is str:
        parts.append(jstr(v))
    elif type(v) is Num:
        parts.append(str(v))
    elif not v:
        parts.append("[]" if type(v) is list else "{}")
    else:
        o, c = "[]" if type(v) is list else "{}"
        pad = "\n" + "  " * (lvl + 1) if pretty else ""
        parts.append(o)
        for n, x in enumerate(v):
            parts.append(("," if n else "") + pad)
            if type(v) is dict:
                parts.append(jstr(x) + (": " if pretty else ":"))
                x = v[x]
            put(x, pretty, lvl + 1, parts)
        parts.append(("\n" + "  " * lvl if pretty else "") + c)


def get_path(v, keys):
    for k in keys:
        if v is None:
            continue
        if type(v) is not dict:
            raise JqIndex(kind(v), k)
        v = v.get(k)
    return v


def set_path(v, keys, val):
    if v is None:
        v = {}
    elif type(v) is not dict:
        raise JqIndex(kind(v), keys[0])
    v[keys[0]] = val if len(keys) == 1 else set_path(v.get(keys[0]), keys[1:], val)
    return v


def jq_valid(data):
    """`jq -e .` exits 0."""
    last = NOV
    try:
        for last, _ in jq_values(data):
            pass
    except JqError:
        return False
    return last is not NOV and last is not None and last is not False


def jq_command(data):
    """`jq -r '.hookSpecificOutput.updatedInput.command // empty' 2>/dev/null` stdout."""
    out = []
    try:
        for v, _ in jq_values(data):
            try:
                c = get_path(v, ("hookSpecificOutput", "updatedInput", "command"))
            except JqIndex:
                continue
            if c is not None and c is not False:
                out.append((c if type(c) is str else dump(c, True)) + "\n")
    except JqError:
        pass
    return "".join(out).encode()


def jq_rewrite(cur, cmd):
    """`printf '%s' CUR | jq -c --arg c CMD '.tool_input.command = $c' 2>/dev/null || printf '%s' CUR`."""
    out, failed = [], False
    try:
        for v, _ in jq_values(cur):
            try:
                out.append(dump(set_path(v, ("tool_input", "command"), cmd)) + "\n")
                failed = False
            except JqIndex:
                failed = True
    except JqError:
        failed = True
    return "".join(out).encode() + (cur if failed else b"")


def jq_final(data, cmd):
    """The final `jq -c --arg c LAST_CMD` envelope print; its errors reach stderr, its exit code is ignored."""
    out = []
    try:
        for v, line in jq_values(data):
            try:
                v = set_path(v, ("hookSpecificOutput", "hookEventName"), "PreToolUse")
            except JqIndex as e:
                say(b"jq: error (at <stdin>:%d): Cannot index %s with string (%s)\n" % (line, e.args[0].encode(), jstr(e.args[1]).encode()))
                continue
            hso = v["hookSpecificOutput"]
            if cmd and (hso.get("updatedInput") is None or hso.get("updatedInput") is False):
                hso["updatedInput"] = {"command": cmd}
            out.append(dump(v) + "\n")
    except JqError as e:
        say(b"jq: parse error: %s\n" % str(e).encode())
    return "".join(out).encode()


def path_dirs(default=b""):
    return [d or b"." for d in os.environb.get(b"PATH", default).split(b":")]


def command_v(name):
    if not name:
        return False
    if name in BASH_NAMES:
        return True
    if b"/" in name:
        return os.access(name, os.X_OK) and not os.path.isdir(name)
    return any(os.path.exists(os.path.join(d, name)) and not os.path.isdir(os.path.join(d, name)) for d in path_dirs())


def expand(line):
    """`${line}` unquoted, with no glob character left: IFS splitting only."""
    return [w for w in re.split(rb"[ \t\n]+", line) if w]


def spawn(words, **kw):
    """execvp as macOS libc runs it for timeout: PATH order, /bin/sh for ENOEXEC, EACCES kept for the end."""
    name, eacces = words[0], False
    for bp in [name] if b"/" in name else [os.path.join(d, name) for d in path_dirs(b"/usr/bin:/bin")] if name else []:
        try:
            return subprocess.Popen(words, executable=bp, **kw)
        except OSError as e:
            err = e.errno
        if err == errno.ENOEXEC:
            return subprocess.Popen([b"sh", bp] + words[1:], executable="/bin/sh", **kw)
        if err in (errno.ELOOP, errno.ENAMETOOLONG, errno.ENOENT, errno.ENOTDIR) or not os.path.exists(bp):
            continue
        if err == errno.EACCES:
            eacces = True
            continue
        raise OSError(err, os.strerror(err))
    err = errno.EACCES if eacces else errno.ENOENT
    raise OSError(err, os.strerror(err))


def signal_group(pid, sig):
    try:
        os.killpg(pid, sig)
    except OSError:
        pass


def run_stage(words, secs, env, fin, fout, ferr):
    """Run one stage as `timeout` did; return its exit code with timeout's 124/125/126/127 meanings."""
    if not words:
        ferr.write(TRY_HELP)
        return 125
    try:
        p = spawn(words, stdin=fin, stdout=fout, stderr=ferr, env=env, process_group=0)
    except OSError as e:
        ferr.write(b"timeout: failed to run command \xe2\x80\x98%s\xe2\x80\x99: %s\n" % (words[0], os.strerror(e.errno).encode()))
        return 127 if e.errno == errno.ENOENT else 126
    try:
        rc = p.wait(timeout=secs)
    except subprocess.TimeoutExpired:
        signal_group(p.pid, signal.SIGTERM)
        signal_group(p.pid, signal.SIGCONT)
        try:
            p.wait(timeout=2)
        except subprocess.TimeoutExpired:
            # GNU timeout without -k waits forever here; a hook that hangs is a hook Claude Code ignores.
            signal_group(p.pid, signal.SIGKILL)
            p.wait()
        return 124
    if rc < 0:
        if -rc == signal.SIGTERM:
            say(b"Terminated: 15".ljust(27) + JOB + b"\n")
        elif -rc not in (signal.SIGINT, signal.SIGPIPE):
            say(SELF + b": line 125: %5d " % p.pid + signal.strsignal(-rc).encode().ljust(27) + JOB + b"\n")
        rc = 128 - rc
    return rc


def main(tmp):
    global SELF
    SELF = os.fsencode(sys.argv[0])
    env = os.environb
    here = os.path.dirname(SELF) or b"."
    stages = env.get(b"STAGES") or here + b"/dispatch-bash.stages"
    timeout = env.get(b"STAGE_TIMEOUT") or b"5"
    child = dict(env)
    for k, v in ((b"STAGES", stages), (b"STAGE_TIMEOUT", timeout), (b"TMP", os.fsencode(tmp))):
        if k in child:
            child[k] = v

    event = subst(sys.stdin.buffer.read(), 40)
    if event == b"":
        block(b"the hook received empty input, so no stage could judge the command.")
    if not jq_valid(event):
        block(b"the hook received input that is not valid JSON, so no stage could judge the command.")
    if not os.access(stages, os.R_OK):
        block(b"the stage list at %s is missing or unreadable, so no gate ran. Re-run the bash-chain installer." % stages)
    # The old script exits 1 here, which Claude Code reads as allow.
    if os.path.isdir(stages):
        block(b"the stage list at %s is a folder, so no gate ran. Re-run the bash-chain installer." % stages)
    with open(stages, "rb") as f:
        lines = f.read().replace(b"\0", b"").split(b"\n")

    plan = []
    for line in lines:
        if line == b"" or line[:1] == b"#":
            continue
        optional = line[:1] == b"?"
        if line[:1] in b"?!":
            line = line[1:]
        if line[:1] == b" ":
            line = line[1:]
        if line:
            plan.append((optional, line))
    for optional, line in plan:
        if re.search(rb"[*?[\\]", line):
            block(b"the stage line '%s' holds a glob character or a backslash, so no gate ran. The bash-chain expands no file names." % line)
    unit = re.fullmatch(rb"[0-9]{1,9}(?:\.[0-9]{1,9})?([smhd]?)", timeout)
    if not unit:
        block(b"STAGE_TIMEOUT '%s' is not a number with an optional unit s, m, h or d, so no gate ran." % timeout)
    tilde = next((d for d in path_dirs() if d[:1] == b"~"), None)
    bare = next((n for n in (line.split(b" ", 1)[0] for _, line in plan) if b"/" not in n), None)
    if tilde is not None and bare is not None:
        block(b"PATH holds the entry '%s', which starts with a tilde, and the stage '%s' is found through PATH, so no gate ran. Write the entry as an absolute path." % (tilde, bare))
    secs = float(timeout.rstrip(b"smhd")) * UNIT[unit.group(1)] or None

    cur, last_json, last_cmd, gates = event, b"", b"", 0
    for optional, line in plan:
        gates += not optional
        bin_ = line.split(b" ", 1)[0]
        if not command_v(bin_) and not os.access(bin_, os.X_OK):
            if optional:
                continue
            block(b"gate '%s' is not executable, so the command was never judged." % bin_)

        with open(os.path.join(tmp, "in.json"), "wb") as f:
            f.write(cur)
        with open(os.path.join(tmp, "in.json"), "rb") as fin, open(os.path.join(tmp, "out"), "wb") as fout, \
                open(os.path.join(tmp, "err"), "wb") as ferr:
            rc = run_stage(expand(line), secs, child, fin, fout, ferr)
        with open(os.path.join(tmp, "out"), "rb") as f:
            out = subst(f.read(), 88)
        with open(os.path.join(tmp, "err"), "rb") as f:
            err = subst(f.read(), 89)

        if rc != 0:
            if rc == 2:
                deny(err or b"BLOCKED by " + bin_)
            if optional:
                if err:
                    say(b"%s: %s\n" % (bin_, err))
                continue
            if rc == 124:
                block(b"gate '%s' did not answer within %ss. A gate that cannot judge a command does not pass it." % (bin_, timeout))
            block(b"gate '%s' exited %d. A gate that fails does not pass the command. Its output was: %s" % (bin_, rc, err or b"<empty>"))

        if len(out) >= 2 and out[:1] == b"{" and out[-1:] == b"}":
            last_json = out
            cmd = subst(jq_command(out), 113)
            if cmd:
                last_cmd = cmd
                cur = jq_rewrite(cur, jq_utf8(cmd)).rstrip(b"\n")
        elif out:
            say(b"%s: %s\n" % (bin_, out))
        if err:
            say(b"%s: %s\n" % (bin_, err))

    if gates == 0:
        block(b"the stage list declares no gate, so nothing judged the command. Re-run the bash-chain installer.")
    if last_json:
        sys.stdout.buffer.write(jq_final(last_json, jq_utf8(last_cmd)))
    elif last_cmd:
        sys.stdout.buffer.write(b'{"hookSpecificOutput":{"hookEventName":"PreToolUse","updatedInput":{"command":%s}}}\n' % jstr(jq_utf8(last_cmd)).encode())
    sys.stdout.buffer.flush()
    sys.exit(0)


def work_folder():
    """BSD `mktemp -d`: $TMPDIR, else the per-user temporary folder, which also covers a broken $TMPDIR."""
    bases = [os.environ.get("TMPDIR")]
    try:
        bases.append(os.confstr(65537))
    except (OSError, ValueError):
        pass
    for base in bases + ["/tmp"]:
        try:
            if base:
                return tempfile.mkdtemp(prefix="tmp.", dir=base)
        except OSError:
            pass
    raise OSError("no folder for the work files")


if __name__ == "__main__":
    work = None
    try:
        sys.setrecursionlimit(50000)
        work = work_folder()
        main(work)
    except SystemExit:
        raise
    # A gate that cannot answer must block: exit 1 would read as allow to Claude Code.
    except BaseException as e:  block(b"the dispatcher itself failed (%s), so no gate judged the command." % type(e).__name__.encode())
    finally:
        if work:
            shutil.rmtree(work, ignore_errors=True)

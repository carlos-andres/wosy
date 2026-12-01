#!/opt/homebrew/bin/python3
"""SessionStart hook, non-blocking: report slash commands cited in CLAUDE.md and rules/*.md that are
DANGLING (no skill on disk), OFF-UNMARKED (skillOverrides off) or MODEL-BLIND (disable-model-invocation)
and that no citing line annotates. Always exits 0; zero findings print nothing."""
import json
import locale
import os
import re
import sys

PATH_DENY = set("tmp usr bin opt etc var dev srv home root Users private sbin lib mnt proc sys".split())
BUILTINS = set(("clear compact context config help init loop schedule run design dataviz simplify code-review security-review "
                "update-config keybindings-help claude-api fewer-permission-prompts artifact-design artifact-diagramming "
                "artifact-capabilities agents model memory review resume status cost doctor vim terminal-setup export "
                "permissions hooks mcp ide privacy-settings release-notes bug upgrade login logout add-dir").split())
CITE = re.compile(rb"`(/[a-z][a-zA-Z0-9_-]*)(?=[`\s])")
WS = re.compile(r"[ \t\n\r]*")
ANN_OFF = ("OFF in settings.json", "skillOverrides")
ANN_MANUAL = ("manual-only", "manual `", "never automatic", "cannot self-invoke", "user-invocable", "not a skill")
ASCII_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")
KINDS = ("  DANGLING", "  OFF-UNMARKED", "  MODEL-BLIND", "  RULES-CITE")


def env(name, default):
    return os.environ.get(name) or default


def subst(text, line):
    """What bash command substitution keeps: NUL bytes dropped with one warning, trailing newlines cut."""
    if "\0" in text:
        sys.stderr.write(f"{sys.argv[0]}: line {line}: warning: command substitution: ignored null byte in input\n")
        text = text.replace("\0", "")
    return text.rstrip("\n")


def values(text):
    """The values of a jq input stream, up to the first one that does not parse."""
    dec, i = json.JSONDecoder(), 0
    text = text.removeprefix("\ufeff")
    while True:
        i = WS.match(text, i).end()
        if i == len(text):
            return
        try:
            v, i = dec.raw_decode(text, i)
        except (ValueError, RecursionError):
            return
        yield v


def tojson(v):
    return json.dumps(v, ensure_ascii=False, separators=(",", ":")).replace("\x7f", "\\u007f")


def read(path):
    try:
        with open(path, "rb") as f:
            return f.read()
    except OSError:
        return None


def arith(s):
    s = s.strip(" \t\n")
    sign, s = (-1, s[1:]) if s[:1] == "-" else (1, s.lstrip("+"))
    try:
        if s[:2].lower() == "0x":
            return sign * int(s[2:], 16)
        return sign * int(s, 8 if len(s) > 1 and s[0] == "0" else 10)
    except ValueError:
        return 0


def ere(ctx, alts, fold):
    """bash =~ on literal alternatives. macOS regexec fails when it meets invalid UTF-8, and it reads
    two characters past the end of the first match."""
    try:
        text, limit = ctx.decode(), None
    except UnicodeDecodeError as e:
        text = ctx[:e.start].decode()
        limit = len(text)
    if fold:
        text = text.translate(ASCII_LOWER)
    ends = [i + len(a) for a in alts if (i := text.find(a)) >= 0]
    return bool(ends) and (limit is None or min(ends) + 2 <= limit)


def main():
    cc_home = os.environ.get("CLAUDE_CONFIG_DIR") or os.environ["HOME"] + "/.claude"
    claude_md = env("SKILL_CONSISTENCY_CLAUDE_MD", cc_home + "/CLAUDE.md")
    skills_dir = env("SKILL_CONSISTENCY_SKILLS_DIR", cc_home + "/skills")
    settings = env("SKILL_CONSISTENCY_SETTINGS", cc_home + "/settings.json")
    rules_dir = env("SKILL_CONSISTENCY_RULES_DIR", cc_home + "/rules")
    max_context = env("SKILL_CONSISTENCY_MAX_CONTEXT", "10000")

    stdin = subst(sys.stdin.buffer.read().decode("utf-8", "replace"), 76)
    out = [(v["source"] if isinstance(v["source"], str) else tojson(v["source"])) + "\n"
           for v in values(stdin) if isinstance(v, dict) and v.get("source") not in (None, False)]
    if subst("".join(out), 77) not in ("startup", "clear"):
        return
    if not os.path.isfile(claude_md) or not os.path.isdir(skills_dir):
        return

    lines = []
    for v in values((read(settings) or b"").decode("utf-8", "replace")):
        o = v.get("skillOverrides") if isinstance(v, dict) else None
        o = {} if o is None or o is False else o
        if isinstance(o, (dict, list)):
            items = o.items() if isinstance(o, dict) else enumerate(o)
            lines += [f"{k}={x if isinstance(x, str) else tojson(x)}" for k, x in items]
    overrides = subst("\n".join(lines), 89)

    scan = [claude_md]
    if os.path.isdir(rules_dir):
        try:
            names = os.listdir(rules_dir)
        except OSError:
            names = []
        try:
            locale.setlocale(locale.LC_COLLATE, "")
        except locale.Error:
            pass
        for n in sorted((n for n in names if n.endswith(".md") and not n.startswith(".")), key=locale.strxfrm):
            if os.path.isfile(f"{rules_dir}/{n}"):
                scan.append(f"{rules_dir}/{n}")

    records = []
    for path in scan:
        parts = (read(path) or b"").split(b"\n")
        for no, raw in enumerate(parts, 1):
            last = no == len(parts)
            seen = set()
            for m in CITE.finditer(raw if last else raw + b"\n"):
                tok = m.group(1)[1:].decode()
                if tok not in seen:
                    seen.add(tok)
                    records.append((tok, path, no, raw))
    if any(b"\0" in r[3] for r in records):
        subst("\0", 113)
    cites, ctxs = {}, {}
    for tok, path, no, raw in records:
        cites.setdefault(tok, []).append(f"{path.rsplit('/', 1)[-1]}:{no}")
        ctxs[tok] = ctxs.get(tok, b"") + raw.replace(b"\0", b"") + b"\n"
    if not cites:
        return

    findings, count = "", 0
    for name, where in cites.items():
        if name in PATH_DENY or name in BUILTINS:
            continue
        where, ctx = ",".join(where), ctxs[name]
        skill_md = f"{skills_dir}/{name}/SKILL.md"
        on_disk = os.path.isfile(skill_md)
        model_blind = False
        if on_disk:
            try:
                with open(skill_md, "rb") as f:
                    head = f.read().split(b"\n")[:40]
                end = next((i for i, h in enumerate(head[1:], 1) if h.rstrip() == b"---"), len(head))
                front = head[1:end] if head[0].rstrip() == b"---" else []
                model_blind = any(h.startswith(b"disable-model-invocation:") and h.partition(b":")[2].strip().lower() != b"false"
                                  for h in front)
            except OSError as e:
                sys.stderr.write(f"{sys.argv[0]}: line 155: {skill_md}: {e.strerror}\n")
        ann_absent = b"is not a skill" in ctx
        ann_off = ere(ctx, ANN_OFF, False)
        ann_manual = ere(ctx, ANN_MANUAL, True)
        if not on_disk and not ann_absent:
            findings += f"  DANGLING      /{name}  cited at {where} — no {skills_dir}/{name}/SKILL.md and not a known built-in.\n"
        elif f"{name}=off" in overrides.split("\n") and not ann_off:
            findings += f"  OFF-UNMARKED  /{name}  cited at {where} — settings.json .skillOverrides sets it to \"off\". No citing line says so.\n"
        elif model_blind and not ann_manual and not ann_off:
            findings += f"  MODEL-BLIND   /{name}  cited at {where} — SKILL.md sets disable-model-invocation, so the user can type it and the model cannot fire it. No citing line says so.\n"
        else:
            continue
        count += 1
    if not findings:
        return

    report = (f"[skill-consistency] {count} finding(s) against {claude_md} and {rules_dir}/*.md\n{findings}\n"
              "Each one is drift between the rules file and what is actually installed. Repair the prose or the\n"
              f"frontmatter, not this hook. Sources read: {claude_md}, {rules_dir}/*.md, {skills_dir}/*/SKILL.md,\n"
              f"{settings} .skillOverrides.")
    cap = arith(max_context)
    if len(report) > cap:
        kept, notice = report, ""
        while kept:
            cut = "\n" in kept
            kept = kept.rpartition("\n")[0] if cut else kept
            shown = sum(line.startswith(KINDS) for line in kept.split("\n"))
            notice = (f"\n  ... TRUNCATED. Showing {shown} of {count} finding(s). A hook output string is capped at\n"
                      f"  {max_context} characters, and past that Claude Code writes it to a file and hands over a path\n"
                      "  instead of showing it. For the full list, run the hook by hand with\n"
                      "  SKILL_CONSISTENCY_MAX_CONTEXT=999999 and source startup.")
            if len(kept) + len(notice) <= cap or not cut:
                break
        report = (kept + notice)[:max(cap, 0)]
    report = report.encode("utf-8", "surrogateescape").decode("utf-8", "replace")
    sys.stdout.buffer.write(('{"hookSpecificOutput":{"hookEventName":"SessionStart","additionalContext":'
                             + tojson(report) + "}}\n").encode())


main()
sys.exit(0)

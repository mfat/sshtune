"""Run inside the bwrap sandbox of test_draft_parity.py (not a test module).

Arguments: the source folder, and a JSON file describing one corpus case:

    {"root": path of the root a launch reads,
     "launch_f": whether a launch passes -F <root>,
     "target": path of the file the draft stands for (the root, or a file
               the root includes),
     "draft": path of the draft's bytes,
     "queries": [{"host": .., "user": .., "port": ..}, ...],
     "trusted": [commands]}

Every query is first asked of sshtune's draft evaluation, with nothing
saved; then the draft is saved over the target, byte for byte, and every
query is asked of plain ``ssh -G``, the way a launch reads the file.

Then each line sshtune makes a claim about is altered on disk, one at a
time, and ``ssh -G`` asked again: a line named as the source of a value
(or as collected with others) must move that value; a line named as
shadowed by another, or as in a block that does not apply, must not. A
line is altered by giving it a marker value OpenSSH accepts where one is
known (so a change cannot be missed for a value equal to the one behind
it), else by blanking it. Nothing here uses sshtune's own reading of the
files: keywords are split with a regular expression of this script's own.

Both sets of answers are printed as JSON on the last line of stdout.
"""
import json
import re
import subprocess
import sys

sys.path.insert(0, sys.argv[1])

from sshtune.core.ssh_config_draft import DraftContext, evaluate_draft  # noqa: E402
from sshtune.models import EvaluateSshConfigDraftRequest  # noqa: E402

#: A value for the keyword that OpenSSH accepts and no corpus case uses.
MARKERS = {
    "port": "54321",
    "user": "marker-user",
    "hostname": "marker.invalid",
    "serveraliveinterval": "4321",
    "serveralivecountmax": "4321",
    "connecttimeout": "4321",
    "identityfile": "~/.ssh/marker_key",
    "certificatefile": "~/.ssh/marker-cert.pub",
    "userknownhostsfile": "~/.ssh/marker_known",
    "controlpath": "~/.ssh/marker-cm",
    "loglevel": "DEBUG3",
    "proxyjump": "marker-jump",
    "proxycommand": "marker-command %h",
    "sendenv": "MARKER_ENV",
    "setenv": "MARKER=1",
    "localforward": "54321 localhost:1",
    "remoteforward": "54322 localhost:2",
    "dynamicforward": "54323",
    "localcommand": "marker-command",
}
#: Spellings ssh -G prints under another keyword.
ALIASES = {
    "challengeresponseauthentication": "kbdinteractiveauthentication",
    "skeyauthentication": "kbdinteractiveauthentication",
    "tisauthentication": "kbdinteractiveauthentication",
    "dsaauthentication": "pubkeyauthentication",
}
_LINE_RE = re.compile(r"[^\n]*\n|[^\n]+\Z")
_KEYWORD_RE = re.compile(r"^([ \t]*)([A-Za-z][A-Za-z0-9]*)(?=[ \t=]|\r?\n?\Z)")

with open(sys.argv[2]) as handle:
    case = json.load(handle)
with open(case["draft"], "rb") as handle:
    draft_bytes = handle.read()
draft = draft_bytes.decode("utf-8")
target_is_root = case["target"] == case["root"]
context = DraftContext(case["root"], None if target_is_root else case["target"])


def as_pairs(text):
    # ssh -G prints one keyword in mixed case; keywords are compared lower-case.
    pairs = []
    for line in text.splitlines():
        line = line.strip()
        if line:
            key, _, value = line.partition(" ")
            pairs.append([key.lower(), value])
    return pairs


def ssh_g(query):
    args = ["ssh"]
    if case["launch_f"]:
        args += ["-F", case["root"]]
    if query.get("user") is not None:
        args += ["-l", query["user"]]
    if query.get("port") is not None:
        args += ["-p", str(query["port"])]
    return subprocess.run(
        [*args, "-G", query["host"]], capture_output=True, text=True,
        stdin=subprocess.DEVNULL, timeout=30,
    )


def values_of(pairs, key):
    return [value for name, value in pairs if name == key]


def keyword_of(path, number):
    with open(path, "rb") as handle:
        lines = _LINE_RE.findall(handle.read().decode("utf-8"))
    if not 1 <= number <= len(lines):
        return None
    match = _KEYWORD_RE.match(lines[number - 1])
    return match.group(2).lower() if match else None


def altered(path, number, keyword, before):
    """The file's bytes, and its bytes with line *number* altered: a marker
    value, the other of yes/no, or blanked."""
    with open(path, "rb") as handle:
        original = handle.read()
    lines = _LINE_RE.findall(original.decode("utf-8"))
    line = lines[number - 1]
    body = line.rstrip("\r\n")
    end = line[len(body):]
    indent = _KEYWORD_RE.match(line).group(1)
    marker = MARKERS.get(ALIASES.get(keyword, keyword))
    if marker is None and before in (["yes"], ["no"]):
        marker = "no" if before == ["yes"] else "yes"
    lines[number - 1] = f"{indent}{keyword} {marker}{end}" if marker else end
    return original, "".join(lines).encode("utf-8"), marker is not None


answers = []
for query in case["queries"]:
    evaluation = evaluate_draft(
        EvaluateSshConfigDraftRequest(
            text=draft, host=query["host"], user=query.get("user"),
            port=query.get("port"),
            file="" if target_is_root else case["target"],
        ),
        context, tuple(case["trusted"]), execute=True,
    )
    claims = []         # (file, line, claim, key from sshtune or None)
    for source in evaluation.sources:
        claims.append((source.file or case["target"], source.line, "source", source.key))
    for line in evaluation.lines:
        if line.state.value in ("applied", "accumulated"):
            claims.append((case["target"], line.line, "moves", None))
        elif line.state.value in ("shadowed", "inactive"):
            claims.append((case["target"], line.line, line.state.value, None))
    answers.append({
        "values": [[v.key, v.value] for v in evaluation.values],
        "errors": [e.diagnostic for e in evaluation.errors],
        "pending": list(evaluation.pending_exec),
        "blocked": list(evaluation.blocked_exec),
        "sources_complete": evaluation.sources_complete,
        "claims": claims,
    })

with open(case["target"], "wb") as handle:        # save: the draft's own bytes
    handle.write(draft_bytes)

for query, answer in zip(case["queries"], answers):
    launched = ssh_g(query)
    answer["launch_status"] = launched.returncode
    answer["launch_stderr"] = launched.stderr.strip()
    answer["launched"] = as_pairs(launched.stdout) if launched.returncode == 0 else []

    checks = []
    seen = set()
    for path, number, claim, key in answer["claims"] if launched.returncode == 0 else ():
        keyword = keyword_of(path, number)
        if keyword is None or keyword in ("include", "host", "match"):
            continue
        printed = key or ALIASES.get(keyword, keyword)
        expect = "changes" if claim in ("source", "moves") else "same"
        if (path, number, printed, expect) in seen:
            continue
        seen.add((path, number, printed, expect))
        before_values = values_of(answer["launched"], printed)
        original, changed, marked = altered(path, number, keyword, before_values)
        with open(path, "wb") as handle:
            handle.write(changed)
        try:
            after = ssh_g(query)
        finally:
            with open(path, "wb") as handle:
                handle.write(original)
        after_values = values_of(as_pairs(after.stdout), printed) if after.returncode == 0 else None
        checks.append({
            "file": path, "line": number, "keyword": keyword, "key": printed,
            "claim": claim, "expect": expect, "marked": marked,
            "before": before_values, "after": after_values,
            "after_error": after.stderr.strip() if after.returncode else "",
        })
    answer["checks"] = checks

print(json.dumps(answers))

"""The oracle the conformance tests share: OpenSSH itself, asked about files
saved on disk, with nothing of sshtune's own reading in between.

* :func:`as_pairs` reads ``ssh -G`` output.
* :func:`claims_of` lists what an evaluation says about lines.
* :func:`check_claims` alters each such line on disk, one at a time, asks
  ``ssh -G`` again and records whether the value moved: a line named as a
  value's source, or as collected with others, must move it; one named as
  shadowed, or as in a block that does not apply, must not. A line is
  altered by giving it a marker value OpenSSH accepts where one is known
  (so a change cannot be missed for a value equal to the one behind it),
  the other of yes/no, else by blanking it. A line named as shadowed of
  an option OpenSSH lists each value of once (:data:`UNIQUE`) is blanked:
  repeating an earlier line's value, it does nothing, though another value
  there would be listed.
* :func:`wrong_claims` keeps the checks that contradict their claim.

Keywords are split with this module's own regular expression.
"""
from __future__ import annotations

import re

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
#: Options OpenSSH lists each value of once, however many lines give it.
UNIQUE = frozenset({"identityfile", "certificatefile", "localforward", "remoteforward",
                    "dynamicforward"})
#: Spellings ssh -G prints under another keyword.
ALIASES = {
    "challengeresponseauthentication": "kbdinteractiveauthentication",
    "skeyauthentication": "kbdinteractiveauthentication",
    "tisauthentication": "kbdinteractiveauthentication",
    "dsaauthentication": "pubkeyauthentication",
}
_LINE_RE = re.compile(r"[^\n]*\n|[^\n]+\Z")
_KEYWORD_RE = re.compile(r"^([ \t]*)([A-Za-z][A-Za-z0-9]*)(?=[ \t=]|\r?\n?\Z)")


def as_pairs(text):
    """``ssh -G`` output as ``[keyword, value]`` pairs, keywords lower-case
    (ssh -G prints one keyword in mixed case)."""
    pairs = []
    for line in text.splitlines():
        line = line.strip()
        if line:
            key, _, value = line.partition(" ")
            pairs.append([key.lower(), value])
    return pairs


def values_of(pairs, key):
    return [value for name, value in pairs if name == key]


def _lines(path):
    with open(path, "rb") as handle:
        return _LINE_RE.findall(handle.read().decode("utf-8"))


def keyword_of(path, number):
    lines = _lines(path)
    if not 1 <= number <= len(lines):
        return None
    match = _KEYWORD_RE.match(lines[number - 1])
    return match.group(2).lower() if match else None


def altered(path, number, keyword, before, values=None, blank=False):
    """The file's bytes, and its bytes with line *number* altered; *values*:
    two values OpenSSH prints differently for the keyword, if known (the
    line then gets the one it does not have); *blank*: blank it instead."""
    with open(path, "rb") as handle:
        original = handle.read()
    lines = _LINE_RE.findall(original.decode("utf-8"))
    line = lines[number - 1]
    body = line.rstrip("\r\n")
    end = line[len(body):]
    indent = _KEYWORD_RE.match(line).group(1)
    marker = None if blank else MARKERS.get(ALIASES.get(keyword, keyword))
    if marker is None and values and not blank:
        current = body[_KEYWORD_RE.match(line).end():].strip(" \t=").strip()
        marker = values[1] if current == values[0] else values[0]
    if marker is None and not blank and before in (["yes"], ["no"]):
        marker = "no" if before == ["yes"] else "yes"
    lines[number - 1] = f"{indent}{keyword} {marker}{end}" if marker else end
    return original, "".join(lines).encode("utf-8"), marker is not None


def claims_of(evaluation, target):
    """``(file, line, claim, key or None)`` for every line *evaluation*
    makes a claim about; *target* is the file the draft stands for."""
    claims = []
    for source in evaluation.sources:
        claims.append((source.file or target, source.line, "source", source.key))
    for line in evaluation.lines:
        if line.state.value in ("applied", "accumulated"):
            claims.append((target, line.line, "moves", None))
        elif line.state.value in ("shadowed", "inactive"):
            claims.append((target, line.line, line.state.value, None))
    return claims


def check_claims(claims, launched_pairs, ask, printed_as=None, values=None):
    """Alter each claimed line on disk and ask again (*ask*: a function
    running ``ssh -G`` for the query, returning a CompletedProcess). Every
    file is restored, byte for byte, after its question. *printed_as*:
    keyword -> the key ssh -G prints it under, as OpenSSH answered it
    (test_every_option.py), beside :data:`ALIASES`; *values*: keyword ->
    two values it prints differently, used where there is no marker."""
    checks = []
    seen = set()
    for path, number, claim, key in claims:
        keyword = keyword_of(path, number)
        if keyword is None or keyword in ("include", "host", "match"):
            continue
        printed = key or (printed_as or {}).get(keyword) or ALIASES.get(keyword, keyword)
        expect = "changes" if claim in ("source", "moves") else "same"
        if (path, number, printed, expect) in seen:
            continue
        seen.add((path, number, printed, expect))
        before = values_of(launched_pairs, printed)
        original, changed, marked = altered(
            path, number, keyword, before, (values or {}).get(keyword),
            blank=claim == "shadowed" and ALIASES.get(keyword, keyword) in UNIQUE,
        )
        try:
            handle = open(path, "r+b")
        except OSError:
            # Outside what the test may alter (Fedora's 50-redhat.conf
            # includes /etc/crypto-policies, read-only in the sandbox):
            # the claim cannot be put to OpenSSH here.
            continue
        with handle:
            handle.truncate(0)
            handle.write(changed)
        try:
            after = ask()
        finally:
            with open(path, "wb") as handle:
                handle.write(original)
        checks.append({
            "file": path, "line": number, "keyword": keyword, "key": printed,
            "claim": claim, "expect": expect, "marked": marked, "before": before,
            "after": values_of(as_pairs(after.stdout), printed)
            if after.returncode == 0 else None,
            "after_error": after.stderr.strip() if after.returncode else "",
        })
    return checks


def wrong_claims(checks):
    """The checks whose outcome contradicts their claim."""
    wrong = []
    for check in checks:
        if check["after"] is None:
            # A marker this OpenSSH refuses says nothing; a blanked line
            # that breaks the file contradicts "this line does nothing".
            if not check["marked"] and check["expect"] == "same":
                wrong.append(check)
            continue
        if check["before"] == [] and check["after"] == []:
            continue        # an option ssh -G does not print (IgnoreUnknown)
        moved = check["after"] != check["before"]
        if moved != (check["expect"] == "changes"):
            wrong.append(check)
    return wrong


def describe(check):
    verb = "did not move" if check["expect"] == "changes" else "moved"
    return (
        f"{check['file']}:{check['line']} ({check['keyword']}) is named "
        f"{check['claim']}, but altering it {verb} {check['key']}: "
        f"{check['before']} -> {check['after']}"
    )

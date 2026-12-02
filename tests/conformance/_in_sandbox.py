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
query is asked of plain ``ssh -G``, the way a launch reads the file; then
each line the evaluation makes a claim about is checked
(:mod:`_openssh_oracle`). The answers are printed as JSON on the last line
of stdout.
"""
import json
import subprocess
import sys

sys.path.insert(0, sys.argv[1])

from _openssh_oracle import as_pairs, check_claims, claims_of  # noqa: E402
from sshtune.core.ssh_config_draft import DraftContext, evaluate_draft  # noqa: E402
from sshtune.models import EvaluateSshConfigDraftRequest  # noqa: E402

with open(sys.argv[2]) as handle:
    case = json.load(handle)
with open(case["draft"], "rb") as handle:
    draft_bytes = handle.read()
draft = draft_bytes.decode("utf-8")
target_is_root = case["target"] == case["root"]
context = DraftContext(case["root"], None if target_is_root else case["target"])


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
    answers.append({
        "values": [[v.key, v.value] for v in evaluation.values],
        "errors": [e.diagnostic for e in evaluation.errors],
        "pending": list(evaluation.pending_exec),
        "blocked": list(evaluation.blocked_exec),
        "claims": claims_of(evaluation, case["target"]),
    })

with open(case["target"], "wb") as handle:        # save: the draft's own bytes
    handle.write(draft_bytes)

for query, answer in zip(case["queries"], answers):
    launched = ssh_g(query)
    answer["launch_status"] = launched.returncode
    answer["launch_stderr"] = launched.stderr.strip()
    answer["launched"] = as_pairs(launched.stdout) if launched.returncode == 0 else []
    answer["checks"] = check_claims(
        answer["claims"], answer["launched"], lambda: ssh_g(query),
    ) if launched.returncode == 0 else []

print(json.dumps(answers))

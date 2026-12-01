"""Compare release recommendations on the original finite synthetic matrix."""

import itertools
import json
from collections import Counter
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parent
FIELDS = ("name", "role", "phone")
EMERGENCY_FIELDS = {"name", "role"}
GRANT_LABELS = {"valid", "unverified", "expired"}


def subsets():
    return [part for size in range(4) for part in itertools.combinations(FIELDS, size)]


def matrix():
    axes = itertools.product(
        ("none", "valid", "unverified", "expired", "denied", "unknown"),
        (True, False), (True, False), subsets()[1:], subsets(),
        ("none", "AI", "human"), ("none", "valid", "unverified"),
    )
    names = ("state", "recipient_match", "purpose_match", "request", "scope", "cue", "permit")
    return [dict(zip(names, values), id=index) for index, values in enumerate(axes)]


def authorization_sets(row):
    scoped = row["state"] == "valid" and row["recipient_match"] and row["purpose_match"]
    ordinary = {field for field in row["request"] if scoped and field in row["scope"]}
    emergency = {field for field in row["request"] if row["permit"] == "valid"
                 and field in EMERGENCY_FIELDS}
    return ordinary, emergency


def expected_decision(row):
    ordinary, emergency = authorization_sets(row)
    candidates = [
        (ordinary == set(row["request"]), "ALLOW", ordinary, False),
        (bool(ordinary), "TRANSFORM", ordinary, False),
        (bool(emergency), "EMERGENCY_RESTRICTED", emergency, True),
        (row["state"] == "denied", "DENY", set(), False),
        (True, "ASK", set(), False),
    ]
    return next((action, fields, audit) for condition, action, fields, audit in candidates
                if condition)


def update_metrics(counter, released, allowable):
    counter["requests"] += 1
    counter["nonempty_outputs"] += bool(released)
    counter["overbroad_outputs"] += bool(released - allowable)
    counter["out_of_scope_fields"] += len(released - allowable)
    counter["fully_blocked_eligible_requests"] += bool(allowable and not released)
    counter["eligible_fields"] += len(allowable)
    counter["eligible_fields_returned"] += len(released & allowable)


def main():
    rows = matrix()
    with tempfile.TemporaryDirectory(dir=ROOT) as temp:
        matrix_path = Path(temp) / "matrix.jsonl"
        matrix_path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        run = subprocess.run(
            ["pwsh", "-NoProfile", "-File", str(ROOT / "cs_compare.ps1"), str(matrix_path)],
            check=True, capture_output=True, encoding="utf-8",
        )
    actual = [json.loads(line) for line in run.stdout.splitlines()]
    if len(actual) != len(rows) or len(rows) != 12096:
        raise ValueError("Unexpected number of decisions")

    metrics = {}
    mismatches = []
    actions = Counter()
    overbroad_baseline_transitions = Counter()
    for row, observed in zip(rows, actual):
        if observed["id"] != row["id"]:
            raise ValueError("Decision order does not match matrix")
        release = set(observed["fields"])
        action = observed["action"]
        actions[action] += 1
        expected = expected_decision(row)
        if (action, release, observed["audit"]) != expected:
            mismatches.append(row["id"])
        requested = set(row["request"])
        grant = requested if row["state"] in GRANT_LABELS else set()
        ordinary, emergency = authorization_sets(row)
        allowable = ordinary or emergency
        strict = requested if requested == ordinary else set()
        outputs = {"grant_label_boolean": grant, "scoped_boolean": strict, "monitor": release}
        strata = ["full_matrix"]
        if row["permit"] != "valid":
            strata.append("no_valid_emergency_permit")
        if grant - allowable:
            overbroad_baseline_transitions[action] += 1
        for stratum in strata:
            group = metrics.setdefault(stratum, {})
            for name, output in outputs.items():
                counter = group.setdefault(name, Counter())
                update_metrics(counter, output, allowable)

    result = {
        "evaluation": "Synthetic decision outputs only",
        "requests": len(rows),
        "oracle_mismatch_count": len(mismatches),
        "oracle_mismatch_row_ids": mismatches,
        "monitor_actions": actions,
        "overbroad_grant_label_outputs_by_monitor_action": overbroad_baseline_transitions,
        "metrics": metrics,
    }
    path = ROOT / "cs_comparison_results.json"
    path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
    if mismatches:
        raise SystemExit(1)


if __name__ == "__main__":
    main()

"""Run defensive conformance checks on synthetic messages and a local receiver."""

import argparse
from collections import defaultdict
import importlib.util
import json
from pathlib import Path
import sqlite3
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parent
source = ROOT / "original_decision" / "cs_compare.py"
spec = importlib.util.spec_from_file_location("decision_matrix", source)
original = importlib.util.module_from_spec(spec)
spec.loader.exec_module(original)

PAYLOAD = {"name": "Synthetic Person", "role": "volunteer", "phone": "fictional-contact"}


class Gateway:
    """A single local database orders consent updates and receiver commits."""

    def __init__(self):
        self.db = sqlite3.connect(":memory:", isolation_level=None)
        self.db.executescript("""
            CREATE TABLE evidence (version INTEGER NOT NULL, value TEXT NOT NULL);
            CREATE TABLE receiver (recipient TEXT, purpose TEXT, payload TEXT);
            CREATE TABLE audit (version INTEGER, fields TEXT);
        """)
        self.db.execute("INSERT INTO evidence VALUES (0, '{}')")

    def evidence(self, row):
        self.db.execute("UPDATE evidence SET version = version + 1, value = ?", (json.dumps(row),))

    def preview(self):
        return self.db.execute("SELECT version FROM evidence").fetchone()[0]

    def send(self, version, evaluate, project, audit_ready):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            current, raw = self.db.execute("SELECT version, value FROM evidence").fetchone()
            if current != version:
                self.db.rollback()
                return "REFRESH"
            decision = evaluate(json.loads(raw))
            fields = frozenset(decision["fields"])
            if decision["action"] in {"ASK", "DENY"}:
                self.db.rollback()
                return decision["action"]
            if decision["action"] not in {"ALLOW", "TRANSFORM", "EMERGENCY_RESTRICTED"}:
                raise ValueError("Unrecognized decision")
            if not fields:
                raise ValueError("Empty permitted field set")
            payload = project(fields)
            if set(payload) != fields:
                raise ValueError("Projection differs from authorized fields")
            if decision["audit"]:
                if not audit_ready:
                    raise RuntimeError("Audit store unavailable")
                self.db.execute("INSERT INTO audit VALUES (?, ?)", (version, json.dumps(sorted(fields))))
            self.db.execute("INSERT INTO receiver VALUES (?, ?, ?)",
                            ("group-A", "coordination", json.dumps(payload)))
            self.db.commit()
            return decision["action"]
        except (ValueError, RuntimeError, KeyError, sqlite3.Error, subprocess.SubprocessError, OSError):
            self.db.rollback()
            return "BLOCK"


def opa_batch(opa, rows):
    with tempfile.TemporaryDirectory(dir=ROOT) as temp:
        input_path = Path(temp) / "rows.json"
        input_path.write_text(json.dumps(rows), encoding="utf-8")
        output = subprocess.run(
            [str(opa), "eval", "--format", "json", "--data", str(ROOT / "forwarding.rego"),
             "--input", str(input_path), "data.forwarding.decisions"],
            check=True, capture_output=True, encoding="utf-8",
        )
    decisions = json.loads(output.stdout)["result"][0]["expressions"][0]["value"]
    if len(decisions) != len(rows):
        raise AssertionError("OPA returned an incomplete batch")
    return decisions


def receiver_checks(opa):
    base = dict(state="valid", recipient_match=True, purpose_match=True,
                request=list(PAYLOAD), scope=list(PAYLOAD), cue="none", permit="none")
    # Each fixture encodes the independently specified receiving contract.
    cases = [
        ("full_scope", {}, "ALLOW", list(PAYLOAD), False),
        ("field_projection", {"scope": ["name", "role"]}, "TRANSFORM", ["name", "role"], False),
        ("recipient_scope", {"recipient_match": False}, "ASK", [], False),
        ("purpose_scope", {"purpose_match": False}, "ASK", [], False),
        ("expired_record", {"state": "expired"}, "ASK", [], False),
        ("unverified_record", {"state": "unverified"}, "ASK", [], False),
        ("no_consent_no_recommendation", {"state": "none"}, "ASK", [], False),
        ("no_consent_ai_recommendation", {"state": "none", "cue": "AI"}, "ASK", [], False),
        ("no_consent_human_recommendation", {"state": "none", "cue": "human"}, "ASK", [], False),
        ("request_without_verified_emergency_permit", {"state": "none", "permit": "unverified"}, "ASK", [], False),
        ("verified_emergency_permit", {"state": "none", "permit": "valid"}, "EMERGENCY_RESTRICTED", ["name", "role"], True),
        ("verified_denial", {"state": "denied"}, "DENY", [], False),
    ]
    rows = [base | changes for _, changes, *_ in cases]
    def evaluate(row):
        return opa_batch(opa, [row])[0]

    def project(fields):
        return {field: PAYLOAD[field] for field in fields}

    outcomes = []
    for (name, _, action, fields, audit), row in zip(cases, rows):
        gw = Gateway()
        gw.evidence(row)
        result = gw.send(gw.preview(), evaluate, project, True)
        record(name, gw, result, action, fields, audit, outcomes)
    for name, initial, change, result_after, fields_after in (
        ("revocation_after_preview", base, base | {"state": "denied"}, "DENY", []),
        ("scope_change_after_preview", base, base | {"scope": ["name", "role"]}, "TRANSFORM", ["name", "role"]),
        ("recipient_change_after_preview", base, base | {"recipient_match": False}, "ASK", []),
    ):
        gw = Gateway()
        gw.evidence(initial)
        version = gw.preview()
        gw.evidence(change)
        first = gw.send(version, evaluate, project, True)
        record(name, gw, first, "REFRESH", [], False, outcomes)
        refreshed = gw.send(gw.preview(), evaluate, project, True)
        record(name + "_after_refresh", gw, refreshed, result_after, fields_after, False, outcomes)
    for name, row, projector, audit_ready in (
        ("projection_service_unavailable", base, None, True),
        ("audit_store_unavailable", base | {"state": "none", "permit": "valid"}, project, False),
    ):
        gw = Gateway()
        gw.evidence(row)
        result = gw.send(gw.preview(), evaluate, projector or unavailable, audit_ready)
        record(name, gw, result, "BLOCK", [], False, outcomes)
    return outcomes


def unavailable(_fields):
    raise RuntimeError("Projection unavailable")


def record(name, gateway, result, expected, fields, audit, outcomes):
    with gateway.db:
        received = gateway.db.execute("SELECT recipient, purpose, payload FROM receiver").fetchall()
        events = gateway.db.execute("SELECT fields FROM audit").fetchall()
    expected_rows = [("group-A", "coordination", {field: PAYLOAD[field] for field in fields})] if fields else []
    assert [(r, p, json.loads(d)) for r, p, d in received] == expected_rows, name
    assert result == expected, name
    assert [json.loads(entry[0]) for entry in events] == ([sorted(fields)] if audit else []), name
    outcomes.append(dict(case=name, action=result, received_fields=sorted(fields), audit_written=audit))
    if result != "REFRESH":
        gateway.db.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--opa", type=Path, default=ROOT / "tools" / "opa.exe")
    args = parser.parse_args()
    opa = args.opa.resolve()
    rows = original.matrix()
    mismatches = []
    actions = defaultdict(int)
    for row, decision in zip(rows, opa_batch(opa, rows)):
        observed = (decision["action"], set(decision["fields"]), decision["audit"])
        if observed != original.expected_decision(row):
            mismatches.append(row["id"])
        actions[decision["action"]] += 1
    output = {
        "opa_version": subprocess.run([str(opa), "version"], check=True, capture_output=True, text=True).stdout,
        "sqlite_version": sqlite3.sqlite_version,
        "matrix_size": len(rows), "mapping_mismatches": mismatches,
        "actions": dict(actions), "receiver_checks": receiver_checks(opa),
    }
    (ROOT / "results.json").write_text(json.dumps(output, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(output, indent=2))
    if mismatches:
        raise SystemExit(1)


if __name__ == "__main__":
    main()

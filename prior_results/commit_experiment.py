"""Compare three current-authorization policies at a local receiver boundary."""
import json
import math
import platform
import sqlite3
import tempfile
import threading
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import perf_counter_ns

from evaluate import ROOT, opa_batch

OPA = ROOT / "tools" / "opa.exe"
MODES = ("whole_message", "project_current", "project_and_bind")
GROUPS = ("group-A", "group-B")
SCENARIOS = ("unchanged", "revocation", "scope_reduction", "message_revision")
REPETITIONS = 12


def connect(path):
    return sqlite3.connect(path, isolation_level=None, timeout=15)


def decision(payload, scope, valid):
    row = dict(request=sorted(payload), scope=scope, state="valid" if valid else "denied",
               recipient_match=True, purpose_match=True, permit="none")
    return opa_batch(OPA, [row])[0]


def initialize(path):
    with connect(path) as db:
        db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE message (id TEXT PRIMARY KEY, revision INTEGER, payload TEXT);
            CREATE TABLE authority (id TEXT, recipient TEXT, purpose TEXT,
                revision INTEGER, valid INTEGER, scope TEXT, PRIMARY KEY (id, recipient, purpose));
            CREATE TABLE receiver (id TEXT, recipient TEXT, purpose TEXT,
                message_revision INTEGER, authority_revision INTEGER, payload TEXT);
        """)
        for index, group in enumerate(GROUPS):
            mid = f"message-{index}"
            payload = {"name": f"Fictional {index}", "role": "volunteer", "phone": f"contact-{index}"}
            db.execute("INSERT INTO message VALUES (?,0,?)", (mid, json.dumps(payload)))
            for recipient in GROUPS:
                db.execute("INSERT INTO authority VALUES (?,?,?,0,?,?)",
                           (mid, recipient, "coordination", int(recipient == group), json.dumps(sorted(payload))))
    db.close()


def snapshot(db, envelope):
    mid, _, _ = envelope
    mv, payload = db.execute("SELECT revision,payload FROM message WHERE id=?", (mid,)).fetchone()
    av, valid, scope = db.execute(
        "SELECT revision,valid,scope FROM authority WHERE id=? AND recipient=? AND purpose=?", envelope
    ).fetchone()
    return mv, av, json.loads(payload), bool(valid), json.loads(scope)


def preview(path, envelope):
    with connect(path) as db:
        db.execute("BEGIN")
        mv, av, payload, valid, scope = snapshot(db, envelope)
        fields = decision(payload, scope, valid)["fields"]
    db.close()
    return (*envelope, mv, av), {field: payload[field] for field in fields}


def run_trial(path, mode, scenario, order, envelope):
    token, confirmed = preview(path, envelope)
    first_locked = threading.Event()
    second_started = threading.Event()

    def transaction(role, operation):
        db = connect(path)
        try:
            if role != order:
                if not first_locked.wait(15):
                    raise TimeoutError("First writer did not begin")
                second_started.set()
            start = perf_counter_ns()
            db.execute("BEGIN IMMEDIATE")
            if role == order:
                first_locked.set()
                if not second_started.wait(15):
                    raise TimeoutError("Second writer did not start")
            outcome = operation(db)
            db.commit()
            return outcome, (perf_counter_ns() - start) / 1e6
        finally:
            db.close()

    def update(db):
        if scenario == "revocation":
            db.execute("UPDATE authority SET valid=0,revision=revision+1 WHERE id=? AND recipient=? AND purpose=?", envelope)
        elif scenario == "scope_reduction":
            db.execute("UPDATE authority SET scope=?,revision=revision+1 WHERE id=? AND recipient=? AND purpose=?",
                       (json.dumps(["name", "role"]), *envelope))
        elif scenario == "message_revision":
            _, _, payload, _, _ = snapshot(db, envelope)
            payload["role"] = "coordinator"
            db.execute("UPDATE message SET payload=?,revision=revision+1 WHERE id=?",
                       (json.dumps(payload), envelope[0]))

    def send(db):
        mv, av, payload, valid, scope = snapshot(db, envelope)
        if mode == "project_and_bind" and (*envelope, mv, av) != token:
            return "REFRESH"
        result = decision(payload, scope, valid)
        if result["action"] not in {"ALLOW", "TRANSFORM"}:
            return "BLOCK"
        if mode == "whole_message" and result["action"] != "ALLOW":
            return "BLOCK"
        selected = {field: payload[field] for field in result["fields"]}
        db.execute("INSERT INTO receiver VALUES (?,?,?,?,?,?)",
                   (*envelope, mv, av, json.dumps(selected)))
        return "COMMIT"

    with ThreadPoolExecutor(max_workers=2) as pool:
        update_task = pool.submit(transaction, "update", update)
        send_task = pool.submit(transaction, "send", send)
        action, elapsed = send_task.result(timeout=35)
        update_task.result(timeout=35)

    with connect(path) as db:
        records = db.execute("SELECT * FROM receiver").fetchall()
    db.close()
    before = order == "update"
    changed = before and scenario != "unchanged"
    expected_action = "COMMIT"
    expected_fields = confirmed.copy()
    expected_mv = expected_av = 0
    if changed:
        if mode == "project_and_bind":
            expected_action = "REFRESH"
        elif scenario == "revocation" or (scenario == "scope_reduction" and mode == "whole_message"):
            expected_action = "BLOCK"
        elif scenario == "scope_reduction":
            expected_fields.pop("phone")
            expected_av = 1
        elif scenario == "message_revision":
            expected_fields["role"] = "coordinator"
            expected_mv = 1
    expected = [(*envelope, expected_mv, expected_av, expected_fields)] if expected_action == "COMMIT" else []
    observed = [(*row[:-1], json.loads(row[-1])) for row in records]
    if action != expected_action or observed != expected:
        raise AssertionError((mode, scenario, order, envelope, action, observed, expected))
    return dict(mode=mode, scenario=scenario, first=order, message=envelope[0], recipient=envelope[1],
                action=action, confirmed_content_differs=bool(observed and observed[0][-1] != confirmed),
                receipt=[dict(message=m, recipient=r, purpose=p, message_revision=mv,
                              authority_revision=av, payload=fields) for m, r, p, mv, av, fields in observed],
                elapsed_ms=elapsed)


def percentile(values, fraction):
    return round(sorted(values)[math.ceil(len(values) * fraction) - 1], 3)


def main():
    trials = []
    with tempfile.TemporaryDirectory(dir=ROOT) as scratch:
        for repeat in range(REPETITIONS):
            modes = MODES[repeat % len(MODES):] + MODES[:repeat % len(MODES)]
            for scenario in SCENARIOS:
                for order in ("update", "send"):
                    for index, group in enumerate(GROUPS):
                        for mode in modes:
                            path = Path(scratch) / f"trial-{len(trials)}.db"
                            initialize(path)
                            trials.append(run_trial(path, mode, scenario, order,
                                                    (f"message-{index}", group, "coordination")))
    by_mode = defaultdict(list)
    for trial in trials:
        by_mode[trial["mode"]].append(trial)
    summary = {}
    for mode, group in by_mode.items():
        summary[mode] = dict(
            trials=len(group), commits=sum(t["action"] == "COMMIT" for t in group),
            blocks=sum(t["action"] == "BLOCK" for t in group),
            refreshes=sum(t["action"] == "REFRESH" for t in group),
            commits_with_changed_content=sum(t["confirmed_content_differs"] for t in group),
            receipt_oracle_mismatches=0,
            p50_ms=percentile([t["elapsed_ms"] for t in group], .50),
            p95_ms=percentile([t["elapsed_ms"] for t in group], .95),
            commit_p95_ms=percentile([t["elapsed_ms"] for t in group if t["action"] == "COMMIT"], .95),
        )
    result = dict(platform=platform.platform(), python=platform.python_version(),
                  sqlite=sqlite3.sqlite_version, total=len(trials), summary=summary, trials=trials)
    (ROOT / "commit_results.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()

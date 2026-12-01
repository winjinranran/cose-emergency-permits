"""Defensive conformance checks for one-use permits in the local prototype."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import sqlite3
import threading

from release_study import ROOT, canonical, digest, rpc

EMERGENCY_FIELDS = frozenset({"name", "role"})


def initialize(stores):
    with closing(sqlite3.connect(stores.authority)) as db, db:
        db.executescript("""
          CREATE TABLE permit (
            id TEXT PRIMARY KEY, envelope TEXT NOT NULL, object_digest TEXT NOT NULL,
            actor TEXT NOT NULL, starts_at INTEGER NOT NULL, expires_at INTEGER NOT NULL,
            active INTEGER NOT NULL DEFAULT 1, used_by TEXT,
            CHECK (starts_at < expires_at));
          CREATE TABLE emergency_audit (
            permit_id TEXT PRIMARY KEY, operation TEXT UNIQUE NOT NULL, accepted_at INTEGER NOT NULL);
        """)


def issue(stores, permit, envelope, source, actor, start, expiry):
    with closing(sqlite3.connect(stores.authority)) as db, db:
        db.execute("""INSERT INTO permit
          (id,envelope,object_digest,actor,starts_at,expires_at) VALUES (?,?,?,?,?,?)""",
                   (permit, canonical(envelope), source, actor, start, expiry))


def emergency_policy(opa_url, obj):
    row = dict(request=list(obj), scope=[], state="none",
               recipient_match=True, purpose_match=True, permit="valid")
    return rpc(opa_url + "/v1/data/forwarding/decisions", {"input": [row]})["result"][0]


def accept(stores, url, token, authenticated_actor, clock, policy, *, on_staged=None):
    operation = digest(token)
    obj = rpc(url + "/object/" + token["object_digest"])
    if authenticated_actor != token["actor"] or obj is None or digest(obj) != token["object_digest"]:
        return "BLOCK"
    response = policy(obj)
    allowed = set(response["fields"])
    if (response["action"] != "EMERGENCY_RESTRICTED" or response["audit"] is not True
            or not allowed or not allowed <= (set(obj) & EMERGENCY_FIELDS)):
        return "BLOCK"
    projected = {field: obj[field] for field in sorted(allowed)}
    if digest(projected) != token["projection_digest"]:
        return "REFRESH"
    try:
        with closing(sqlite3.connect(stores.authority, timeout=10)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("""SELECT envelope, object_digest, actor,
                starts_at, expires_at, active, used_by FROM permit WHERE id=?""",
                (token["permit"],)).fetchone()
            if not row:
                return "BLOCK"
            envelope, source, actor, start, end, active, used_by = row
            if (envelope, source, actor) != (canonical(token["envelope"]), token["object_digest"], authenticated_actor):
                return "BLOCK"
            if used_by is not None:
                return "ALREADY_ACCEPTED" if used_by == operation else "UNAVAILABLE"
            now = clock()
            if not active or not start <= now < end:
                return "UNAVAILABLE"
            db.execute("UPDATE permit SET used_by=? WHERE id=?", (operation, token["permit"]))
            db.execute("INSERT INTO emergency_audit VALUES (?,?,?)", (token["permit"], operation, now))
            item = dict(envelope=token["envelope"], object_digest=source, payload=projected,
                        permit=token["permit"], accepted_at=now)
            db.execute("INSERT INTO outbox VALUES (?,?)", (operation, canonical(item)))
            if on_staged is not None:
                on_staged()
    except sqlite3.Error:
        return "BLOCK"
    return "ACCEPT"


def state(stores, permit, tokens):
    with closing(sqlite3.connect(stores.authority)) as db:
        ids = tuple(digest(token) for token in tokens)
        used_by = db.execute("SELECT used_by FROM permit WHERE id=?", (permit,)).fetchone()[0]
        audits = db.execute("SELECT operation FROM emergency_audit WHERE permit_id=?", (permit,)).fetchall()
        queued = sum(db.execute("SELECT count(*) FROM outbox WHERE id=?", (op,)).fetchone()[0] for op in ids)
    with closing(sqlite3.connect(stores.destination)) as db:
        received = sum(db.execute("SELECT count(*) FROM receipt WHERE id=?", (op,)).fetchone()[0] for op in ids)
    return (int(used_by is not None), len(audits), queued, received)


def run(stores, url, policy, repetitions=16):
    initialize(stores)
    scenario_counts = Counter()
    results = []
    actor = "local-volunteer"
    full = {"name": "Fictional member", "role": "volunteer", "phone": "fictional-contact"}
    projected = {field: full[field] for field in sorted(EMERGENCY_FIELDS)}
    source = stores.add_object(full)
    scenarios = ("same_intent_retry", "distinct_intents", "concurrent_intents",
                 "expires_before_commit", "revoked_before_commit", "write_failure_rolls_back")
    for group in ("group-A", "group-B"):
        for repetition in range(repetitions):
            for scenario in scenarios:
                permit = f"{group}/{repetition}/{scenario}"
                envelope = [permit, group, "incident-coordination"]
                issue(stores, permit, envelope, source, actor, 90, 110)
                base = dict(envelope=envelope, object_digest=source, permit=permit, actor=actor,
                            projection_digest=digest(projected))
                tokens = [dict(base, intent=f"{permit}/{i}") for i in range(2)]

                def send(token, now=100):
                    return accept(stores, url, token, actor, lambda: now, policy)

                if scenario == "same_intent_retry":
                    statuses = [send(tokens[0]), send(tokens[0], 111)]
                    assert statuses == ["ACCEPT", "ALREADY_ACCEPTED"]
                elif scenario == "distinct_intents":
                    statuses = [send(token) for token in tokens]
                    assert statuses == ["ACCEPT", "UNAVAILABLE"]
                elif scenario == "concurrent_intents":
                    ready = threading.Barrier(2, timeout=10)

                    def submit(token):
                        ready.wait()
                        return send(token)

                    with ThreadPoolExecutor(max_workers=2) as pool:
                        statuses = list(pool.map(submit, tokens))
                    assert sorted(statuses) == ["ACCEPT", "UNAVAILABLE"]
                elif scenario == "expires_before_commit":
                    statuses = [send(tokens[0], 110)]
                    assert statuses == ["UNAVAILABLE"]
                elif scenario == "revoked_before_commit":
                    with closing(sqlite3.connect(stores.authority)) as db, db:
                        db.execute("UPDATE permit SET active=0 WHERE id=?", (permit,))
                    statuses = [send(tokens[0])]
                    assert statuses == ["UNAVAILABLE"]
                else:
                    with closing(sqlite3.connect(stores.authority)) as db, db:
                        db.execute("""CREATE TRIGGER fail_append BEFORE INSERT ON outbox
                            BEGIN SELECT RAISE(ABORT,'simulated write failure'); END""")
                    try:
                        assert send(tokens[0]) == "BLOCK"
                        assert state(stores, permit, tokens) == (0, 0, 0, 0)
                    finally:
                        with closing(sqlite3.connect(stores.authority)) as db, db:
                            db.execute("DROP TRIGGER fail_append")
                    statuses = ["BLOCK", send(tokens[0])]
                    assert statuses == ["BLOCK", "ACCEPT"]
                receipts = [stores.deliver(token, url) for token in tokens]
                expected = int("ACCEPT" in statuses)
                for token, receipt in zip(tokens, receipts):
                    if receipt is not None:
                        assert receipt["envelope"] == envelope and receipt["payload"] == projected
                        assert stores.deliver(token, url) == receipt
                observed = state(stores, permit, tokens)
                assert observed == (expected,) * 4
                scenario_counts[scenario] += 1
                results.append(dict(scenario=scenario, recipient=group, repetition=repetition,
                                    statuses=statuses, consumed=observed[0], audit=observed[1],
                                    outbox=observed[2], receipts=observed[3]))
    output = dict(cases=len(results), repetitions=repetitions, scenarios=dict(scenario_counts),
                  receipts=sum(result["receipts"] for result in results), failures=0, trials=results)
    (ROOT / "emergency_results.json").write_text(json.dumps(output, indent=2) + "\n", encoding="utf-8")
    return output

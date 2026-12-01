"""Local study of confirmed release, using only fictional records."""
import hashlib
import itertools
import json
import math
import os
import platform
import socket
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def rpc(url, body=None):
    request = Request(url, None if body is None else canonical(body).encode(),
                      {"Content-Type": "application/json"})
    with urlopen(request, timeout=5) as response:
        return json.load(response)


def record_stage(timing, stage, start_ns):
    now = time.perf_counter_ns()
    timing[stage] = (now - start_ns) / 1_000_000
    return now


class Stores:
    def __init__(self, directory):
        self.records = directory / "messages.db"
        self.authority = directory / "authority.db"
        self.destination = directory / "receipts.db"
        with closing(sqlite3.connect(self.records)) as db, db:
            db.execute("CREATE TABLE object (digest TEXT PRIMARY KEY, body TEXT NOT NULL)")
        with closing(sqlite3.connect(self.authority)) as db, db:
            db.executescript("""
              CREATE TABLE scope (envelope TEXT PRIMARY KEY, revision INTEGER, fields TEXT);
              CREATE TABLE outbox (id TEXT PRIMARY KEY, body TEXT);
            """)
        with closing(sqlite3.connect(self.destination)) as db, db:
            db.execute("CREATE TABLE receipt (id TEXT PRIMARY KEY, body TEXT)")

    def add_object(self, obj):
        key = digest(obj)
        with closing(sqlite3.connect(self.records)) as db, db:
            db.execute("INSERT OR IGNORE INTO object VALUES (?,?)", (key, canonical(obj)))
        return key

    def update(self, envelope, fields):
        with closing(sqlite3.connect(self.authority)) as db, db:
            db.execute("""INSERT INTO scope VALUES (?,0,?)
                ON CONFLICT(envelope) DO UPDATE SET revision=revision+1, fields=excluded.fields""",
                (canonical(envelope), canonical(fields)))

    def current(self, db, token):
        rev, fields = db.execute("SELECT revision,fields FROM scope WHERE envelope=?",
                                 (canonical(token["envelope"]),)).fetchone()
        return rev, json.loads(fields)

    def confirm(self, envelope, key, preview):
        with closing(sqlite3.connect(self.authority)) as db:
            revision, scope = self.current(db, {"envelope": envelope})
        if not preview or not set(preview) <= set(scope):
            raise ValueError("Preview includes fields outside its scope")
        return dict(envelope=envelope, object_digest=key, revision=revision,
                    projection_digest=digest(preview))

    def release(self, token, url, policy, *, timing=None, synchronous=None,
                allow_equivalent_revision=False):
        stamp = time.perf_counter_ns() if timing is not None else 0
        obj = rpc(url + "/object/" + token["object_digest"])
        if timing is not None:
            stamp = record_stage(timing, "object_fetch", stamp)
        if obj is None or digest(obj) != token["object_digest"]:
            return "BLOCK"
        with closing(sqlite3.connect(self.authority)) as db:
            revision, scope = self.current(db, token)
        if timing is not None:
            stamp = record_stage(timing, "scope_read", stamp)
        revision_changed = revision != token["revision"]
        if revision_changed and not allow_equivalent_revision:
            return "REFRESH"
        result = policy(obj, scope)
        if timing is not None:
            stamp = record_stage(timing, "policy", stamp)
        keys = set(result["fields"])
        if result["action"] not in {"ALLOW", "TRANSFORM"} or not keys or not keys <= set(obj) & set(scope):
            return "REFRESH" if revision_changed else "BLOCK"
        projected = {field: obj[field] for field in sorted(keys)}
        if digest(projected) != token["projection_digest"]:
            return "REFRESH"
        item = dict(envelope=token["envelope"], object_digest=token["object_digest"],
                    revision=revision, payload=projected)
        if timing is not None:
            stamp = record_stage(timing, "projection", stamp)
        with closing(sqlite3.connect(self.authority)) as db, db:
            if synchronous is not None:
                if synchronous not in (1, 2):
                    raise ValueError("Expected SQLite NORMAL (1) or FULL (2)")
                db.execute(f"PRAGMA synchronous={synchronous}")
                applied = db.execute("PRAGMA synchronous").fetchone()[0]
                if applied != synchronous:
                    raise RuntimeError("Could not set the requested SQLite synchronous level")
            db.execute("BEGIN IMMEDIATE")
            if self.current(db, token)[0] != revision:
                return "REFRESH"
            db.execute("INSERT OR IGNORE INTO outbox VALUES (?,?)", (digest(token), canonical(item)))
            if timing is not None:
                stamp = record_stage(timing, "authority_write", stamp)
        if timing is not None:
            record_stage(timing, "authority_commit_close", stamp)
        return "ACCEPT"

    def deliver(self, token, url):
        key = digest(token)
        with closing(sqlite3.connect(self.authority)) as db:
            row = db.execute("SELECT body FROM outbox WHERE id=?", (key,)).fetchone()
        target = getattr(self, "receipt_url", url)
        if row is not None:
            rpc(target + "/receipt", {"id": key, "body": json.loads(row[0])})
        return rpc(target + "/receipt/" + key)


def service(stores, role=None, delay_ms=0):
    class Handler(BaseHTTPRequestHandler):
        def reply(self, value):
            body = canonical(value).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            _, kind, key = self.path.split("/")
            if role is not None and kind != role:
                self.send_error(404)
                return
            if delay_ms:
                time.sleep(delay_ms / 1000)
            path, query = {
                "object": (stores.records, "SELECT body FROM object WHERE digest=?"),
                "receipt": (stores.destination, "SELECT body FROM receipt WHERE id=?"),
            }[kind]
            with closing(sqlite3.connect(path)) as db:
                row = db.execute(query, (key,)).fetchone()
            self.reply(json.loads(row[0]) if row else None)

        def do_POST(self):
            if self.path != "/receipt" or role == "object":
                self.send_error(404)
                return
            if delay_ms:
                time.sleep(delay_ms / 1000)
            value = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            with closing(sqlite3.connect(stores.destination)) as db, db:
                db.execute("INSERT OR IGNORE INTO receipt VALUES (?,?)",
                           (value["id"], canonical(value["body"])))
            self.reply(True)

        def log_message(self, *_):
            pass

    return ThreadingHTTPServer(("127.0.0.1", 0), Handler)


def percentile(values, level):
    return round(sorted(values)[math.ceil(len(values) * level) - 1], 3)


def study(stores, url, policy):
    cases = []
    for repeat, recipient in itertools.product(range(48), ("group-A", "group-B")):
        for case in ("complete", "projected", "changes_before_confirmation_commit",
                     "changes_during_policy_evaluation", "changes_after_acceptance", "duplicate_dispatch"):
            env = [f"{case}-{repeat}", recipient, "coordination"]
            obj = {"name": "Fictional member", "role": "volunteer", "phone": "fictional-contact"}
            fields = ["name", "role"] if case == "projected" else list(obj)
            stores.update(env, fields)
            expected = {k: obj[k] for k in fields}
            token = stores.confirm(env, stores.add_object(obj), expected)
            if case == "changes_before_confirmation_commit":
                stores.update(env, [])
            def evaluate(obj, scope):
                result = policy(obj, scope)
                if case == "changes_during_policy_evaluation":
                    stores.update(env, [])
                return result

            status = stores.release(token, url, evaluate)
            if case == "changes_after_acceptance":
                stores.update(env, [])
            receipt = stores.deliver(token, url)
            if case in {"changes_before_confirmation_commit", "changes_during_policy_evaluation"}:
                assert status == "REFRESH" and receipt is None
            else:
                assert status == "ACCEPT" and receipt["payload"] == expected
                assert receipt["envelope"] == env and receipt["revision"] == token["revision"]
            if case == "duplicate_dispatch":
                assert stores.deliver(token, url) == receipt
                with closing(sqlite3.connect(stores.destination)) as db:
                    assert db.execute("SELECT count(*) FROM receipt WHERE id=?", (digest(token),)).fetchone() == (1,)
            cases.append(dict(case=case, repetition=repeat, recipient=recipient,
                              status=status, receipt=receipt))
    return cases


def measure(stores, url, policy, include_samples=False):
    obj = {"name": "Fictional member", "role": "volunteer"}
    key = stores.add_object(obj)
    reference = {"action": "ALLOW", "fields": list(obj)}
    modes = {"fixed_expected_decision": lambda *_: reference, "resident_opa": policy}
    times = {mode: [] for mode in modes}
    for i in range(110):
        for offset in range(2):
            mode = tuple(modes)[(i + offset) % 2]
            env = [f"benchmark-{i}-{mode}", "group-A", "coordination"]
            stores.update(env, list(obj))
            token = stores.confirm(env, key, obj)
            stamp = time.perf_counter()
            assert stores.release(token, url, modes[mode]) == "ACCEPT"
            elapsed = time.perf_counter() - stamp
            if i >= 10:
                times[mode].append(elapsed)
    summary = {mode: dict(n=len(samples), mean_ms=round(statistics.mean(samples)*1000, 3),
                          sd_ms=round(statistics.stdev(samples)*1000, 3),
                          p50_ms=percentile([v*1000 for v in samples], .5),
                          p95_ms=percentile([v*1000 for v in samples], .95),
                          sequential_accepts_per_second=round(len(samples)/sum(samples), 2))
               for mode, samples in times.items()}
    if include_samples:
        return dict(summary=summary, samples_ms={mode: [1000*v for v in samples]
                                                 for mode, samples in times.items()})
    return summary


def main():
    opa = Path(sys.argv[1]).resolve()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    opa_url = f"http://127.0.0.1:{port}"
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
        stores = Stores(Path(tmp))
        with service(stores) as httpd, open(Path(tmp) / "opa.log", "w+") as log:
            url = f"http://127.0.0.1:{httpd.server_port}"
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            proc = subprocess.Popen([str(opa), "run", "--server", "--addr", f"127.0.0.1:{port}",
                                     str(ROOT / "forwarding.rego")], stdout=log, stderr=log, creationflags=flags)
            try:
                for _ in range(100):
                    try:
                        rpc(opa_url + "/health")
                        break
                    except OSError:
                        if proc.poll() is not None:
                            log.seek(0)
                            raise RuntimeError(log.read())
                        time.sleep(.05)
                else:
                    raise TimeoutError("OPA failed to start")

                def policy(obj, scope):
                    row = dict(request=list(obj), scope=scope, state="valid",
                               recipient_match=True, purpose_match=True, permit="none")
                    return rpc(opa_url + "/v1/data/forwarding/decisions", {"input": [row]})["result"][0]

                if "--equivalence-only" in sys.argv[2:]:
                    from revision_equivalence_study import run
                    print(json.dumps(run(stores, url, policy), indent=2))
                    return
                if "--emergency-delayed-crash-only" in sys.argv[2:]:
                    from emergency_crash_study import run_delayed
                    print(json.dumps(run_delayed(opa_url), indent=2))
                    return
                if "--emergency-crash-only" in sys.argv[2:]:
                    from emergency_crash_study import run
                    print(json.dumps(run(stores, url, opa_url), indent=2))
                    return
                if "--emergency-only" in sys.argv[2:]:
                    from emergency_study import emergency_policy, run
                    emergency = run(stores, url, lambda obj: emergency_policy(opa_url, obj))
                    print(json.dumps({k: v for k, v in emergency.items() if k != "trials"}, indent=2))
                    return
                if "--split-only" in sys.argv[2:]:
                    from split_study import split_run
                    print(json.dumps(split_run(stores, policy), indent=2))
                    return
                if "--payload-only" in sys.argv[2:]:
                    from payload_performance import save, size_study
                    result = size_study(stores, url, policy)
                    result["opa"] = subprocess.check_output([str(opa), "version"], text=True).splitlines()[0]
                    save("payload_size_results.json", result)
                    return
                if "--load-only" in sys.argv[2:]:
                    from load_study import load_run
                    print(json.dumps(load_run(stores, url, policy), indent=2))
                    return
                if "--synchronous-study" in sys.argv[2:]:
                    from synchronous_study import run
                    run(stores, url, policy, opa)
                    return
                if "--sequential-only" in sys.argv[2:]:
                    sequence = measure(stores, url, policy, include_samples=True)
                    (ROOT / "sequential_results.json").write_text(
                        json.dumps(sequence, indent=2) + "\n", encoding="utf-8")
                    print(json.dumps(sequence["summary"], indent=2))
                    return

                output = dict(platform=platform.platform(), sqlite=sqlite3.sqlite_version,
                              opa=subprocess.check_output([str(opa), "version"], text=True).splitlines()[0],
                              cases=study(stores, url, policy), timings=measure(stores, url, policy))
                (ROOT / "release_results.json").write_text(json.dumps(output, indent=2) + "\n")
                print(json.dumps(output["timings"], indent=2))
            finally:
                proc.terminate()
                proc.wait(timeout=10)
                httpd.shutdown()


if __name__ == "__main__":
    main()

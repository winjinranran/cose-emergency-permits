"""Measure synthetic message scaling and the durable cost of permit acceptance."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from itertools import product
from pathlib import Path
from statistics import median, quantiles
import json
import platform
import random
import sqlite3
import sys
import tempfile
import time

from emergency_study import initialize, issue
from release_study import ROOT, Stores, canonical, digest, percentile

SIZES = (1024, 16 * 1024, 128 * 1024)
WORKERS = (1, 4, 8)
ROUNDS = 4


def payload(size):
    obj = {"name": "Synthetic transfer record", "role": ""}
    obj["role"] = "x" * (size - len(canonical(obj).encode()))
    assert len(canonical(obj).encode()) == size
    return obj


def distribution(values):
    q1, _, q3 = quantiles(values, n=4, method="inclusive")
    return dict(median=round(median(values), 3), q1=round(q1, 3), q3=round(q3, 3),
                p95=percentile(values, .95))


def record(rows, batch, seconds, values):
    rows.append({**batch, "seconds": seconds, "samples_ms": values})


def measure_batch(execute, requests, workers):
    def timed(request):
        start = time.perf_counter()
        execute(request)
        return 1000 * (time.perf_counter() - start)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        start = time.perf_counter()
        values = list(pool.map(timed, requests))
        return time.perf_counter() - start, values


def summarize(rows, dimensions):
    groups = {}
    for row in rows:
        key = tuple(row[name] for name in dimensions)
        groups.setdefault(key, []).append(row)
    return [
        dict(zip(dimensions, key), n=sum(len(r["samples_ms"]) for r in batch),
             latency_ms=distribution([v for r in batch for v in r["samples_ms"]]),
             operations_per_second=distribution([len(r["samples_ms"]) / r["seconds"]
                                             for r in batch]))
        for key, batch in sorted(groups.items())
    ]


def size_study(stores, url, policy):
    design = list(product(SIZES, WORKERS))
    objects = {size: payload(size) for size in SIZES}
    sources = {size: stores.add_object(obj) for size, obj in objects.items()}
    rng = random.Random(20261201)
    rows = []

    def execute(token):
        assert stores.release(token, url, policy) == "ACCEPT"

    def prepare(size, workers, run, count):
        obj = objects[size]
        tokens = []
        for i in range(count):
            envelope = [f"size/{size}/{workers}/{run}/{i}", "group-A", "coordination"]
            stores.update(envelope, list(obj))
            tokens.append(stores.confirm(envelope, sources[size], obj))
        return tokens

    measure_batch(execute, prepare(SIZES[0], 1, "warmup", 12), 1)
    for run in range(ROUNDS):
        rng.shuffle(design)
        for size, workers in design:
            tokens = prepare(size, workers, run, 24)
            seconds, values = measure_batch(execute, tokens, workers)
            record(rows, dict(size_bytes=size, workers=workers, round=run), seconds, values)
            assert stores.deliver(tokens[0], url)["payload"] == objects[size]
    return dict(rounds=rows, summary=summarize(rows, ("size_bytes", "workers")))


def commit_study():
    modes = ("atomic", "split")
    rows = []
    for size, run in product(SIZES, range(ROUNDS)):
        for mode in modes if run % 2 == 0 else modes[::-1]:
            with tempfile.TemporaryDirectory(dir=ROOT) as directory:
                stores = Stores(Path(directory))
                initialize(stores)
                obj = payload(size)
                source = stores.add_object(obj)
                operations = []
                for i in range(52):
                    permit = f"permit/{i}"
                    envelope = [permit, "group-A", "coordination"]
                    issue(stores, permit, envelope, source, "actor", 0, 200)
                    operation = digest([envelope, source])
                    item = canonical(dict(envelope=envelope, object_digest=source, payload=obj,
                                          permit=permit, accepted_at=100))
                    operations.append((permit, operation, item))
                with closing(sqlite3.connect(stores.authority)) as db:
                    assert db.execute("PRAGMA journal_mode=DELETE").fetchone()[0] == "delete"
                    db.execute("PRAGMA synchronous=FULL")

                    def write(rowspec):
                        permit, operation, item = rowspec
                        statements = (
                            ("UPDATE permit SET used_by=? WHERE id=?", (operation, permit)),
                            ("INSERT INTO emergency_audit VALUES (?,?,?)", (permit, operation, 100)),
                            ("INSERT INTO outbox VALUES (?,?)", (operation, item)),
                        )
                        db.execute("BEGIN IMMEDIATE")
                        for index, (sql, args) in enumerate(statements):
                            if index and mode == "split":
                                db.commit()
                                db.execute("BEGIN IMMEDIATE")
                            db.execute(sql, args)
                        db.commit()

                    for request in operations[:4]:
                        write(request)
                    values = []
                    start_batch = time.perf_counter()
                    for request in operations[4:]:
                        start = time.perf_counter()
                        write(request)
                        values.append(1000 * (time.perf_counter() - start))
                    seconds = time.perf_counter() - start_batch
                    assert db.execute("""SELECT COUNT(*) FROM permit p
                        JOIN emergency_audit a ON a.permit_id=p.id AND a.operation=p.used_by
                        JOIN outbox o ON o.id=p.used_by""").fetchone()[0] == len(operations)
                    record(rows, dict(size_bytes=size, mode=mode, round=run), seconds, values)
    return dict(rounds=rows, summary=summarize(rows, ("size_bytes", "mode")))


def save(filename, result):
    result.update(platform=platform.platform(), python=platform.python_version(),
                  sqlite=sqlite3.sqlite_version)
    (ROOT / filename).write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    if sys.argv[1:] != ["--commit-only"]:
        raise SystemExit("Use --commit-only for the isolated durable-write benchmark.")
    save("commit_cost_results.json", commit_study())

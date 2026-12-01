"""Paired local SQLite synchronization control for the sequential benchmark."""
from contextlib import closing
from itertools import product
from pathlib import Path
from statistics import median
import json
import platform
import sqlite3
import subprocess
import time

ROOT = Path(__file__).resolve().parent
THRESHOLD_MS = 15
WARMUP = 10
MEASURED = 100


def describe(rows):
    if not rows:
        return {"n": 0}
    return {"n": len(rows), "median_total_ms": round(median(r["total_ms"] for r in rows), 3),
            "median_stage_ms": {name: round(median(r["stages_ms"][name] for r in rows), 3)
                                for name in rows[0]["stages_ms"]}}


def run(stores, url, policy, opa):
    with closing(sqlite3.connect(stores.authority)) as db:
        journal = db.execute("PRAGMA journal_mode").fetchone()[0]
        default_sync = db.execute("PRAGMA synchronous").fetchone()[0]
    obj = {"name": "Fictional member", "role": "volunteer"}
    key = stores.add_object(obj)
    fixed = {"action": "ALLOW", "fields": list(obj)}
    methods = {"fixed": lambda *_: fixed, "opa": policy}
    modes = {"FULL": 2, "NORMAL": 1}
    arms = tuple(product(modes, methods))
    # Each arm occurs equally often at each position in a four-block cycle.
    order = ((0, 1, 3, 2), (1, 2, 0, 3), (2, 3, 1, 0), (3, 0, 2, 1))
    rows = []
    for block in range(WARMUP + MEASURED):
        for slot, arm in enumerate(order[block % len(order)]):
            mode, method = arms[arm]
            env = [f"sync-{block}-{mode}-{method}", "group-A", "coordination"]
            stores.update(env, list(obj))
            token = stores.confirm(env, key, obj)
            timing = {}
            start = time.perf_counter_ns()
            status = stores.release(token, url, methods[method],
                                    synchronous=modes[mode], timing=timing)
            total = (time.perf_counter_ns() - start) / 1_000_000
            assert status == "ACCEPT" and 0 < sum(timing.values()) <= total
            if block >= WARMUP:
                rows.append(dict(block=block-WARMUP, slot=slot, synchronous=mode,
                                 policy=method, total_ms=total, stages_ms=timing))
    summary = {}
    for mode, method in arms:
        selected = [r for r in rows if (r["synchronous"], r["policy"]) == (mode, method)]
        assert len(selected) == MEASURED
        summary[f"{mode}_{method}"] = {
            "all": describe(selected),
            "fast": describe([r for r in selected if r["total_ms"] < THRESHOLD_MS]),
            "slow": describe([r for r in selected if r["total_ms"] >= THRESHOLD_MS]),
        }
    result = dict(sqlite=sqlite3.sqlite_version, platform=platform.platform(),
                  opa=subprocess.check_output([str(opa), "version"], text=True).splitlines()[0],
                  journal_mode=journal, default_synchronous=default_sync, threshold_ms=THRESHOLD_MS,
                  warmup_per_arm=WARMUP, measured_per_arm=MEASURED, order=order,
                  summary=summary, samples=rows)
    (ROOT / "synchronous_results.json").write_text(json.dumps(result, indent=2)+"\n", encoding="utf-8")
    print(json.dumps({"journal_mode": journal, "default_synchronous": default_sync,
                      "summary": summary}, indent=2))

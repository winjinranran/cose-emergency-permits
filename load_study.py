"""Closed-loop, concurrent local acceptance workload."""
from concurrent.futures import ThreadPoolExecutor
import json
import platform
import sqlite3
import time

from release_study import ROOT, percentile


def load_run(stores, url, policy):
    obj = {"name": "Fictional member", "role": "volunteer"}
    source = stores.add_object(obj)
    verdict = {"action": "ALLOW", "fields": list(obj)}
    modes = {"fixed_expected_decision": lambda *_: verdict, "resident_opa": policy}
    rows = []
    for workers in (1, 4, 8):
        for round_id in range(3):
            order = tuple(modes)
            if round_id % 2:
                order = order[::-1]
            for label in order:
                tokens = []
                for i in range(24):
                    envelope = [f"load/{workers}/{round_id}/{label}/{i}", "group-A", "coordination"]
                    stores.update(envelope, list(obj))
                    tokens.append(stores.confirm(envelope, source, obj))

                def attempt(token):
                    start = time.perf_counter()
                    assert stores.release(token, url, modes[label]) == "ACCEPT"
                    return 1000 * (time.perf_counter() - start)

                with ThreadPoolExecutor(max_workers=workers) as pool:
                    start = time.perf_counter()
                    samples_ms = list(pool.map(attempt, tokens))
                    batch_seconds = time.perf_counter() - start
                rows.append(dict(workers=workers, round=round_id, mode=label,
                                 seconds=batch_seconds, samples_ms=samples_ms))
    summary = []
    for workers in (1, 4, 8):
        for label in modes:
            rounds = [row for row in rows if row["workers"] == workers and row["mode"] == label]
            latencies = [latency for row in rounds for latency in row["samples_ms"]]
            summary.append(dict(workers=workers, mode=label, n=len(latencies),
                                p95_ms=percentile(latencies, .95),
                                batch_accepts_per_second=round(len(latencies) /
                                                               sum(r["seconds"] for r in rounds), 2)))
    result = dict(platform=platform.platform(), sqlite=sqlite3.sqlite_version,
                  summary=summary, rounds=rows)
    (ROOT / "load_results.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return summary

"""Summarize existing latency runs and bootstrap paired, consecutive rounds."""
from collections import defaultdict
from itertools import chain
import json
from pathlib import Path
from random import Random
from statistics import median, quantiles

ROOT = Path(__file__).resolve().parent
SEED = 20261201
DRAWS = 10_000
BLOCK = 4


def read(name):
    return json.loads((ROOT / name).read_text(encoding="utf-8"))


def describe(values):
    q1, _, q3 = quantiles(values, n=4, method="inclusive")
    return dict(n=len(values), median=median(values), q1=q1, q3=q3, iqr=q3-q1)


def interval(values):
    cutoffs = quantiles(values, n=40, method="inclusive")
    return [cutoffs[0], cutoffs[-1]]


def sequential(columns, comparisons):
    n = len(next(iter(columns.values())))
    assert n % BLOCK == 0 and all(len(values) == n for values in columns.values())
    assert n >= BLOCK
    summaries = {name: describe(values) for name, values in columns.items()}
    boot = defaultdict(list)
    rng = Random(SEED)
    for _ in range(DRAWS):
        # An aligned block spans a full cycle of arm order.
        starts = rng.choices(range(0, n, BLOCK), k=n//BLOCK)
        indices = list(chain.from_iterable(range(start, start+BLOCK) for start in starts))
        medians = {name: median([values[i] for i in indices]) for name, values in columns.items()}
        for name, value in medians.items():
            boot[name].append(value)
        for left, right in comparisons:
            boot[f"{left}_minus_{right}"].append(medians[left]-medians[right])
    for name in columns:
        summaries[name]["median_95_block_bootstrap"] = interval(boot[name])
    contrasts = {}
    for left, right in comparisons:
        k = f"{left}_minus_{right}"
        contrasts[k] = dict(difference_of_medians=summaries[left]["median"]-summaries[right]["median"],
                            difference_95_block_bootstrap=interval(boot[k]))
    return dict(arms=summaries, contrasts=contrasts)


def main():
    initial = read("sequential_results.json")["samples_ms"]
    paired = defaultdict(dict)
    for row in read("synchronous_results.json")["samples"]:
        name = f'{row["synchronous"]}_{row["policy"]}'
        assert row["block"] not in paired[name]
        paired[name][row["block"]] = row["total_ms"]
    assert all(set(rows) == set(range(100)) for rows in paired.values())
    sync = {name: [samples[i] for i in range(100)] for name, samples in paired.items()}
    batches = defaultdict(list)
    for row in read("load_results.json")["rounds"]:
        batches[f'{row["workers"]}_workers_{row["mode"]}'].append(row)
    result = dict(seed=SEED, draws=DRAWS, consecutive_rounds_per_block=BLOCK,
                  initial=sequential(initial, [("resident_opa", "fixed_expected_decision")]),
                  synchronization=sequential(sync, [(f"NORMAL_{p}", f"FULL_{p}") for p in ("fixed", "opa")]),
                  concurrent={name: dict(latency_ms=describe(list(chain.from_iterable(r["samples_ms"] for r in rows))),
                                         per_batch_accepts_per_second=describe([len(r["samples_ms"])/r["seconds"] for r in rows]))
                              for name, rows in batches.items()})
    (ROOT / "latency_uncertainty.json").write_text(json.dumps(result, indent=2)+"\n", encoding="utf-8")
    print(json.dumps(result["initial"], indent=2))


if __name__ == "__main__":
    main()

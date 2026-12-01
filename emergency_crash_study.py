"""Crash-recovery conformance for the local, synthetic emergency fixture."""
from functools import partial
from itertools import product
import json
from multiprocessing import get_context
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from emergency_study import EMERGENCY_FIELDS, accept, emergency_policy, initialize, issue, state
from release_study import ROOT, Stores, digest

BEFORE = "staged_before_commit"
AFTER = "committed_before_reply"
TIMEOUT = 20
COLUMNS = ("consumed", "audit", "outbox", "receipts")


def worker(pipe, paths, url, opa_url, tokens, phase):
    stores = SimpleNamespace(authority=paths[0], destination=paths[1])
    policy = partial(emergency_policy, opa_url)
    first, second = tokens

    def submit(token, on_staged=None):
        return accept(stores, url, token, token["actor"], lambda: 100, policy,
                      on_staged=on_staged)

    def rendezvous():
        # This is a harness signal, separate from the operation result.
        pipe.send(("checkpoint", phase))
        pipe.recv()

    with pipe:
        if phase == BEFORE:
            submit(first, on_staged=rendezvous)
        elif phase == AFTER:
            assert submit(first) == "ACCEPT"
            rendezvous()
        else:
            before = state(stores, first["permit"], tokens)
            pipe.send(("result", before, submit(first), submit(second)))


def run_worker(context, paths, url, opa_url, tokens, phase):
    parent, child = context.Pipe()
    p = context.Process(target=worker, args=(child, paths, url, opa_url, tokens, phase))
    with parent, child:
        p.start()
        child.close()
        try:
            if not parent.poll(TIMEOUT):
                raise TimeoutError(f"Worker timed out at {phase}")
            outcome = parent.recv()
            if phase in (BEFORE, AFTER):
                assert outcome == ("checkpoint", phase) and p.is_alive()
                p.kill()
            p.join(TIMEOUT)
            assert not p.is_alive()
            if phase in (BEFORE, AFTER):
                assert p.exitcode != 0
            else:
                assert p.exitcode == 0 and outcome[0] == "result"
            return outcome
        finally:
            if p.is_alive():
                p.kill()
                p.join()
            p.close()


def observe(stores, url, opa_url, repetitions):
    context = get_context("spawn")
    initialize(stores)
    full = {"name": "Fictional member", "role": "volunteer", "phone": "fictional-contact"}
    projected = {field: full[field] for field in sorted(EMERGENCY_FIELDS)}
    actor, source = "local-volunteer", stores.add_object(full)
    paths = (stores.authority, stores.destination)
    records = []
    for phase, recipient, trial in product((BEFORE, AFTER), ("group-A", "group-B"), range(repetitions)):
        permit = f"restart/{phase}/{recipient}/{trial}"
        envelope = [permit, recipient, "incident-coordination"]
        issue(stores, permit, envelope, source, actor, 90, 110)
        binding = dict(permit=permit, actor=actor, envelope=envelope, object_digest=source,
                       projection_digest=digest(projected))
        tokens = [dict(binding, intent=f"{permit}/{i}") for i in range(2)]
        run_worker(context, paths, url, opa_url, tokens, phase)
        _, recovered, retry, other = run_worker(context, paths, url, opa_url, tokens, "restart")
        expected = ((0, 0, 0, 0), "ACCEPT") if phase == BEFORE else ((1, 1, 1, 0), "ALREADY_ACCEPTED")
        assert (recovered, retry) == expected and other == "UNAVAILABLE"
        receipt = stores.deliver(tokens[0], url)
        assert receipt["payload"] == projected and receipt["envelope"] == envelope
        assert receipt["object_digest"] == source and receipt["permit"] == permit
        assert stores.deliver(tokens[0], url) == receipt
        assert stores.deliver(tokens[1], url) is None
        final = state(stores, permit, tokens)
        assert final == (1, 1, 1, 1)
        records.append(dict(phase=phase, recipient=recipient, repetition=trial,
                            after_restart_before_retry=dict(zip(COLUMNS, recovered)),
                            retry=retry, other_intent=other, final=dict(zip(COLUMNS, final))))
    summary = {phase: sum(row["phase"] == phase for row in records) for phase in (BEFORE, AFTER)}
    return dict(cases=len(records), by_phase=summary, trials=records)


def run(stores, url, opa_url, repetitions=8):
    result = observe(stores, url, opa_url, repetitions)
    (ROOT / "emergency_crash_results.json").write_text(
        json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return dict(cases=result["cases"], by_phase=result["by_phase"])


def run_delayed(opa_url):
    from split_study import worker as endpoint

    conditions = []
    for delay_ms in (0, 10, 30):
        with TemporaryDirectory(dir=ROOT) as folder:
            stores = Stores(Path(folder))
            with endpoint(stores.records, "object", delay_ms) as (url, _):
                with endpoint(stores.destination, "receipt", delay_ms) as (receipt_url, _):
                    stores.receipt_url = receipt_url
                    result = observe(stores, url, opa_url, repetitions=4)
            conditions.append(dict(delay_ms=delay_ms, **result))
    output = dict(cases=sum(group["cases"] for group in conditions), conditions=conditions)
    (ROOT / "emergency_delayed_crash_results.json").write_text(
        json.dumps(output, indent=2) + "\n", encoding="utf-8")
    return {key: value for key, value in output.items() if key != "conditions"}

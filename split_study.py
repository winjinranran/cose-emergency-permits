"""Defensive release checks across separate localhost service processes."""
from collections import Counter
from contextlib import contextmanager
import json
import multiprocessing as mp
from types import SimpleNamespace

from release_study import ROOT, service


def serve(path, role, delay_ms, ready):
    stores = SimpleNamespace(records=path if role == "object" else None,
                             destination=path if role == "receipt" else None)
    with service(stores, role=role, delay_ms=delay_ms) as server:
        ready.send((f"http://127.0.0.1:{server.server_port}", mp.current_process().pid))
        ready.close()
        server.serve_forever()


@contextmanager
def worker(path, role, delay_ms):
    reader, writer = mp.get_context("spawn").Pipe(duplex=False)
    process = mp.get_context("spawn").Process(target=serve, args=(path, role, delay_ms, writer))
    process.start()
    writer.close()
    try:
        if not reader.poll(15):
            raise TimeoutError(f"{role} worker did not start")
        yield reader.recv()
    finally:
        reader.close()
        process.terminate()
        process.join(timeout=10)


def split_run(stores, policy):
    trials = []
    services = []
    content = {"name": "Fictional member", "role": "volunteer", "phone": "fictional-contact"}
    source = stores.add_object(content)
    for delay_ms in (0, 10, 30):
        with worker(stores.records, "object", delay_ms) as source_service, \
                worker(stores.destination, "receipt", delay_ms) as receiver_service:
            object_url, source_pid = source_service
            stores.receipt_url, receiver_pid = receiver_service
            assert source_pid != receiver_pid
            services.append(dict(delay_ms=delay_ms, source_pid=source_pid, receiver_pid=receiver_pid))
            for group in ("group-A", "group-B"):
                for trial in range(16):
                    for order in ("unmodified", "update_before_commit", "update_after_accept"):
                        env = [f"split/{delay_ms}/{group}/{trial}/{order}", group, "coordination"]
                        stores.update(env, list(content))
                        token = stores.confirm(env, source, content)

                        def evaluate(snapshot, scope):
                            result = policy(snapshot, scope)
                            if order == "update_before_commit":
                                stores.update(env, ["name", "role"])
                            return result

                        status = stores.release(token, object_url, evaluate)
                        if order == "update_after_accept":
                            stores.update(env, ["name", "role"])
                        receipt = stores.deliver(token, object_url)
                        if order == "update_before_commit":
                            assert status == "REFRESH" and receipt is None
                        else:
                            assert status == "ACCEPT" and receipt["envelope"] == env
                            assert receipt["payload"] == content and receipt["revision"] == token["revision"]
                        trials.append(dict(delay_ms=delay_ms, recipient=group, repetition=trial,
                                           order=order, status=status, receipt=receipt is not None))
    summary = dict(cases=len(trials), outcomes=dict(Counter(t["status"] for t in trials)),
                   services=services, failures=0)
    (ROOT / "split_results.json").write_text(json.dumps(dict(summary, trials=trials), indent=2) + "\n",
                                             encoding="utf-8")
    return summary

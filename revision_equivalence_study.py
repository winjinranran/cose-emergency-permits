"""Compare conservative and projection-equivalent acceptance on synthetic cases."""
from collections import Counter
from itertools import product
import json

from release_study import ROOT

INITIAL = ("name", "role", "unrequested")
SCENARIOS = {
    "unchanged": None,
    "same_scope_new_revision": INITIAL,
    "drop_field_absent_from_object": ("name", "role"),
    "narrow_confirmed_projection": ("name",),
    "withdraw_all": (),
    "broaden_current_projection": ("name", "role", "phone"),
    "change_after_evaluation": None,
}
EQUIVALENT = {"unchanged", "same_scope_new_revision", "drop_field_absent_from_object"}


def run(stores, url, policy, repetitions=8):
    obj = {"name": "Fictional member", "role": "volunteer", "phone": "fictional-contact"}
    source = stores.add_object(obj)
    confirmed = {"name": obj["name"], "role": obj["role"]}
    rows = []
    for index, (case, recipient) in enumerate(product(SCENARIOS, ("group-A", "group-B"))):
        for iteration in range(repetitions):
            arms = ("strict", "equivalent") if (iteration + index) % 2 == 0 else ("equivalent", "strict")
            for arm in arms:
                env = [f"equivalence/{case}/{recipient}/{iteration}/{arm}", recipient, "coordination"]
                stores.update(env, INITIAL)
                token = stores.confirm(env, source, confirmed)
                if SCENARIOS[case] is not None:
                    stores.update(env, SCENARIOS[case])

                def evaluate(obj, fields):
                    decision = policy(obj, fields)
                    if case == "change_after_evaluation":
                        stores.update(env, ("name",))
                    return decision

                result = stores.release(token, url, evaluate,
                                        allow_equivalent_revision=arm == "equivalent")
                should_accept = case == "unchanged" or (arm == "equivalent" and case in EQUIVALENT)
                assert result == ("ACCEPT" if should_accept else "REFRESH"), (case, arm, result)
                receipt = stores.deliver(token, url)
                if should_accept:
                    assert receipt["envelope"] == env and receipt["object_digest"] == source
                    assert receipt["payload"] == confirmed
                    assert receipt["revision"] == (0 if case == "unchanged" else 1)
                else:
                    assert receipt is None
                rows.append(dict(condition=case, recipient=recipient, repetition=iteration, arm=arm,
                                 status=result, receipt=receipt is not None,
                                 confirmed_match=receipt["payload"] == confirmed if receipt else None))
    summary = {arm: dict(Counter(row["status"] for row in rows if row["arm"] == arm))
               for arm in ("strict", "equivalent")}
    (ROOT / "revision_equivalence_results.json").write_text(
        json.dumps(dict(cases=len(rows), summary=summary, trials=rows), indent=2)+"\n",
        encoding="utf-8")
    return summary

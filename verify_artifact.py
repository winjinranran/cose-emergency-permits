"""Re-run the core conformance checks from a disposable copy of the artifact."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
TLC_HASH = "df7cef5d37bcca879817424c001696e07fd094d68a72690449af3045fd972469"
SCRIPTS = ("release_study.py", "emergency_study.py", "emergency_crash_study.py",
           "revision_equivalence_study.py", "forwarding.rego")
MODELS = (
    ("EmergencyPermit", "EmergencyPermit", "3060 distinct states found", 0),
    ("Release", "Release", "729 distinct states found", 0),
    ("EmergencyPermit", "EmergencyPermitSplit", "Invariant AtomicAcceptance is violated", 12),
    ("EmergencyPermit", "EmergencyPermitSplitSafe", "8748 distinct states found", 0),
    ("EmergencyPermit", "EmergencyPermitNoFresh", "Invariant OneSpend is violated", 12),
    ("EmergencyPermit", "EmergencyPermitNoOutbox", "Invariant ReceiverSafety is violated", 12),
    ("Release", "ReleaseNoRevision", "Invariant ReceiptSafety is violated", 12),
)


def check(condition, description):
    if not condition:
        raise RuntimeError(description)


def run(cmd, directory, expected_code=0):
    result = subprocess.run(cmd, cwd=directory, capture_output=True, text=True, timeout=180)
    if result.returncode != expected_code:
        raise RuntimeError(f"{cmd} exited {result.returncode} (expected {expected_code})\n"
                           f"{result.stdout}\n{result.stderr}")
    return result.stdout


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def lifecycle_signature(data):
    trials = []
    for trial in data["trials"]:
        row = dict(trial)
        row["statuses"] = sorted(row["statuses"])
        trials.append(row)
    return trials


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--opa", type=Path, required=True, help="Path to the OPA 1.23.0 binary")
    parser.add_argument("--tlc", type=Path, required=True, help="Path to the archived TLC build's JAR")
    args = parser.parse_args()
    opa, jar = args.opa.resolve(strict=True), args.tlc.resolve(strict=True)
    check(sha256(jar.read_bytes()).hexdigest() == TLC_HASH, "TLC JAR SHA-256 does not match the archived build")
    check(re.search(r"(?m)^Version: 1\.23\.0\s*$", run([str(opa), "version"], ROOT)),
          "Expected OPA 1.23.0")
    with tempfile.TemporaryDirectory(prefix="cose-verify-") as temp:
        work = Path(temp)
        files = set(SCRIPTS)
        for module, cfg, _, _ in MODELS:
            files.update((f"{module}.tla", f"{cfg}.cfg"))
        for name in files:
            shutil.copy2(ROOT / name, work / name)
        entry = [sys.executable, "-B", "release_study.py", str(opa)]
        runs = (
            ("", "release_results.json", "cases"),
            ("--emergency-only", "emergency_results.json", None),
            ("--emergency-crash-only", "emergency_crash_results.json", "trials"),
            ("--equivalence-only", "revision_equivalence_results.json", "trials"),
        )
        for flag, output, key in runs:
            run(entry + ([flag] if flag else []), work)
            actual, reference = read(work / output), read(ROOT / output)
            matches = actual[key] == reference[key] if key else lifecycle_signature(actual) == lifecycle_signature(reference)
            check(matches, f"Case results differ for {output}")
            print(f"PASS {output}", flush=True)
        for module, cfg, marker, code in MODELS:
            output = run(["java", "-cp", str(jar), "tlc2.TLC", "-workers", "1",
                          "-metadir", str(work / ("states-" + cfg)), "-config", cfg + ".cfg",
                          module + ".tla"], work, code)
            check(marker in output, f"{cfg} did not produce its expected TLC result")
            print(f"PASS {cfg}.cfg", flush=True)


if __name__ == "__main__":
    main()

# Reproduction guide

This repository accompanies *One-Use Emergency Permits for Consent-Scoped Message Forwarding*. It contains synthetic fixtures, the prototype, recorded results, TLA+ models and configurations. The experiments run on one host. Separate services communicate over loopback and use temporary SQLite databases. The authority has one transactional write boundary. The fixtures exercise rollback, retry and gateway process restart on the same SQLite authority database.

## Download the data

The [data directory](data/) provides a downloadable archive, file inventory and SHA-256 checksums for the synthetic run records. The same JSON files are included in this repository next to the scripts that read them.

## Run the core verification

With Python, Java, OPA 1.23.0 and the TLC JAR identified below, run this command from the extracted directory.

    python -B verify_artifact.py --opa path/to/opa --tlc path/to/tla2tools.jar

The verifier checks the tool versions, runs the ordinary receiver, emergency lifecycle, crash recovery and projection equivalence fixtures in a temporary copy, and checks all seven TLC configurations. It compares deterministic fixture outputs with the archive and checks the expected model verdicts. Its comparisons ignore timing and the order in which the two competing intents return.

## Prototype experiments

Use Python 3 and OPA 1.23.0. From the extracted directory, replace path/to/opa with the local executable, including the .exe extension on Windows.

    python -B release_study.py path/to/opa
    python -B release_study.py path/to/opa --emergency-only
    python -B release_study.py path/to/opa --emergency-crash-only
    python -B release_study.py path/to/opa --emergency-delayed-crash-only
    python -B release_study.py path/to/opa --equivalence-only
    python -B release_study.py path/to/opa --split-only
    python -B release_study.py path/to/opa --load-only
    python -B release_study.py path/to/opa --sequential-only
    python -B release_study.py path/to/opa --synchronous-study

These commands run the ordinary acceptance and latency benchmark, emergency permit fixtures, emergency crash recovery, delayed-endpoint crash recovery, projection equivalence, separate service processes, concurrent benchmark, raw sequential timing run and SQLite FULL/NORMAL control, respectively. Run them in a fresh extraction to preserve archived results. For descriptive statistics and paired block-bootstrap intervals, run python -B latency_uncertainty.py. It writes latency_uncertainty.json. Absolute timings depend on the host. The delayed recovery command writes emergency_delayed_crash_results.json. It keeps that run separate from the original crash-recovery result.

## Additional performance benchmarks

    python -B release_study.py path/to/opa --payload-only
    python -B payload_performance.py --commit-only

The first command writes payload_size_results.json for the resident-OPA acceptance workload. The second writes commit_cost_results.json for the isolated SQLite timing control. Supplementary Tables S7–S8 give the distributions and Figure S1 visualizes the latency comparisons. Both benchmarks use new temporary databases and synthetic records.

## Model checking

The runs used TLC2 2026.11.28.004411 (rev. 40a7882). The JAR SHA-256 is DF7CEF5D37BCCA879817424C001696E07FD094D68A72690449AF3045FD972469. Each configuration sets CHECK_DEADLOCK FALSE. Use the following command pattern and give each run its own STATE_DIR.

    java -cp path/to/tla2tools.jar tlc2.TLC -workers 1 -metadir STATE_DIR -config CONFIG MODULE

| Configuration | Module | Expected result |
|---|---|---|
| EmergencyPermit.cfg | EmergencyPermit.tla | Pass, 3,060 distinct states |
| Release.cfg | Release.tla | Pass, 729 distinct states |
| EmergencyPermitSplit.cfg | EmergencyPermit.tla | AtomicAcceptance violation after 2 transitions |
| EmergencyPermitSplitSafe.cfg | EmergencyPermit.tla | Pass with AtomicAcceptance omitted, 8,748 distinct states |
| EmergencyPermitNoFresh.cfg | EmergencyPermit.tla | OneSpend violation after 4 transitions |
| EmergencyPermitNoOutbox.cfg | EmergencyPermit.tla | ReceiverSafety violation after 1 transition |
| ReleaseNoRevision.cfg | Release.tla | ReceiptSafety violation after 2 transitions |

Transition counts exclude the initial state. The normalized logs are tlc_results.txt, emergency_tlc_results.txt, emergency_split_tlc_results.txt and guard_control_tlc_results.txt.

## Additional results and sources

- Supplementary_Results.md contains Tables S1–S8 (related approaches, restart, decision and receiver checks, projection equivalence, model correspondence and additional performance measurements), emergency fixture outcomes and additional latency summaries.
- prior_results/ contains the earlier decision comparison, three-policy experiment and associated source files.
- figures/ contains the publication artwork and manuscript image files.

## Artwork

Figures 1–5 are RGB TIFFs, 7,480 pixels wide at 1,000 dpi. All are intended for colour reproduction at double-column width and remain legible in greyscale.

Each figure has an editable Draw.io source and a vector PDF with embedded fonts. To regenerate the artwork, including the figures that read the recorded fixture counts, install Pillow, ReportLab, pypdfium2 and Arial or Liberation Sans, then run `python build_figures.py`.

# Supplementary Results

## Table S1. Guarantees and storage boundaries in related approaches

The columns compare the guarantee described by each cited approach. Reference numbers match the manuscript. RIFL [11] already commits an RPC completion record with its effects. In forwarding, the permit identifies the privilege shared by different intents, and the operation identifies the acceptance to recover on retry.

| Approach | What is bound | Where one-use is enforced | Storage boundary |
|---|---|---|---|
| Zanzibar / SpiceDB [1, 2] | An authorization check is tied to a snapshot or a minimum authorization revision | The consistency tokens identify revisions and can be reused | Authorization checks can coordinate with separately stored application objects. The application supplies its commit and delivery boundary |
| W3C Secure Payment Confirmation [14] | A signed assertion binds payment details presented to the user to their confirmation | The relying party verifies the challenge. Permit consumption is outside the confirmation API | Browser and relying party exchange evidence. Application storage and delivery commits are outside the API |
| Transactional outbox [38] | A business-state change and its outgoing event share a local commit | Consumers can deduplicate repeated delivery by message identity. Permit consumption is application logic | The producing database commits state and outbox. The broker and consumer process the event asynchronously |
| Break-glass RBAC [31] | An eligible actor invokes a controlled exception to a role-based policy | The exception follows the applicable policy. The cited model does not define a one-use forwarding permit | The reference model defines an access decision and leaves commit and delivery storage to the application |
| OAuth 2.0 authorization code [35] | The authorization server binds the code to the client identifier and redirection URI | The authorization server rejects a second redemption of the same code | The client redeems the code at the authorization server. Resource access follows separately. An application-level outbox can provide atomic acceptance if the same transaction also consumes the permit |
| This work | The confirmed projection binds recipient, purpose, source and field values. The emergency permit binds actor, envelope and source | One authority transaction consumes the permit and stores the audit entry and accepted snapshot. The receiver separately deduplicates receipts | Object, authority and receipt stores are separate. Only the authority commit is atomic across acceptance writes |

Sources: [Zanzibar][s3-zanzibar], [SpiceDB][s3-spicedb], [W3C SPC][s3-spc], [Transactional outbox][s3-outbox], [BTG-RBAC][s3-btg] and [RFC 6749 Section 4.1.2][s3-oauth].

[s3-zanzibar]: https://www.usenix.org/conference/atc19/presentation/pang
[s3-spicedb]: https://authzed.com/docs/spicedb/concepts/read-after-write
[s3-spc]: https://www.w3.org/TR/2026/CRD-secure-payment-confirmation-20261124/
[s3-outbox]: https://docs.aws.amazon.com/prescriptive-guidance/latest/cloud-design-patterns/transactional-outbox.html
[s3-btg]: https://doi.org/10.1109/ACSAC.2009.12
[s3-oauth]: https://www.rfc-editor.org/rfc/rfc6749.html#section-4.1.2

## Table S2. Emergency acceptance across worker termination and restart

Each case uses a fresh permit and a replacement gateway process. Tuples report consumed permits, audit rows, outbox rows and receipts, in that order.

| Termination checkpoint | Cases | Durable counts just after restart | Same-intent retry | Different intent after retry | Counts after repeated dispatch |
|---|---:|---|---|---|---|
| After writes, before commit | 16 | (0, 0, 0, 0) | ACCEPT | UNAVAILABLE | (1, 1, 1, 1) |
| After commit, before result returned | 16 | (1, 1, 1, 0) | ALREADY_ACCEPTED | UNAVAILABLE | (1, 1, 1, 1) |

The receiver matched each archived fixture's expected envelope and restricted projection. The process restart reused on-disk databases. The test leaves the object and receipt endpoints and OPA running.

**Additional delayed-endpoint recovery checks.** Both the object service and the receipt service imposed the listed fixed wait on every HTTP request. The two services ran in separate processes on the same host. Each pre-commit case left zero durable acceptance records before retry and then committed. Each post-commit case recovered the existing acceptance. Different intents were refused after recovery, and repeated dispatch left one matching receipt per case.

| Fixed wait per endpoint (ms) | Terminated before commit | Terminated after commit | Cases with one matching receipt |
|---:|---:|---:|---:|
| 0 | 8 | 8 | 16 |
| 10 | 8 | 8 | 16 |
| 30 | 8 | 8 | 16 |

## Table S3. Decision matrix by policy and permit stratum

| Stratum | Policy | Requests | Outputs with out-of-scope fields | Out-of-scope fields | Eligible requests fully blocked |
|---|---|---:|---:|---:|---:|
| Full matrix | Grant-label baseline | 12,096 | 5,055 | 7,770 | 1,728 |
| Full matrix | Strict whole-message baseline | 12,096 | 0 | 0 | 3,519 |
| Full matrix | Field projection | 12,096 | 0 | 0 | 0 |
| No valid emergency permit | Grant-label baseline | 8,064 | 3,918 | 6,624 | 0 |
| No valid emergency permit | Strict whole-message baseline | 8,064 | 0 | 0 | 108 |
| No valid emergency permit | Field projection | 8,064 | 0 | 0 | 0 |

## Table S4. Receiver checks by experiment and condition

The loopback experiment uses 48 cases for each of two recipients per condition. Its 576 cases are separate from the 576 attempts in the three-policy comparison (Section 5.4).

| Experiment and condition | Cases | Accepted | Receiver rows | Refresh required |
|---|---:|---:|---:|---:|
| Full-scope release | 96 | 96 | 96 | 0 |
| Restricted-field projection | 96 | 96 | 96 | 0 |
| Withdrawal after confirmation and before evaluation | 96 | 0 | 0 | 96 |
| Withdrawal after policy evaluation and before the final revision check | 96 | 0 | 0 | 96 |
| Withdrawal after acceptance and before dispatch | 96 | 96 | 96 | 0 |
| Repeated dispatch of one accepted operation | 96 | 96 | 96 | 0 |
| Loopback receiver experiment total | 576 | 384 | 384 | 192 |
| Separate endpoint processes with fixed waits | 288 | 192 | 192 | 96 |

## Table S5. Refresh and receipt outcomes under projection equivalence

Each arm runs 16 independent fixture cases per condition. Parentheses show accepted receipts followed by required refreshes. All observed receipts matched the confirmed envelope, source and projection.

| Condition | Exact revision (receipts, refreshes) | Projection equivalence (receipts, refreshes) |
|---|---:|---:|
| No change | 16, 0 | 16, 0 |
| New revision, identical scope | 0, 16 | 16, 0 |
| Remove a permission for a field absent from the source | 0, 16 | 16, 0 |
| Remove a confirmed field from scope | 0, 16 | 0, 16 |
| Withdraw the scope | 0, 16 | 0, 16 |
| Broaden the projected output | 0, 16 | 0, 16 |
| Reduce scope after policy evaluation | 0, 16 | 0, 16 |
| Total | 16, 96 | 48, 64 |

## Table S6. Model transitions and implementation observations

| Transition or invariant | Where the implementation exercises it | Observable in the archived checks |
|---|---|---|
| Ordinary Update and Accept | release_study.py changes scope before the final revision check | release_results.json records REFRESH and no receipt |
| Ordinary Deliver | release_study.py dispatches the accepted copy after a later withdrawal, and repeats dispatch | release_results.json records a receipt with the accepted revision and expected projection |
| Emergency Decide and OneSpend | emergency_study.py runs two intents against one permit with independent database connections | emergency_results.json records one ACCEPT and one UNAVAILABLE, with one consumption, audit row and outbox row |
| Emergency AtomicAcceptance | emergency_study.py interrupts outbox insertion. emergency_crash_study.py terminates a worker after the three writes and before commit | emergency_crash_results.json records zero durable rows after restart and before retry. The lifecycle oracle also checks zero rows before retry |
| Emergency Crash, Restart and Retry | emergency_crash_study.py terminates a worker after commit and starts a replacement | emergency_crash_results.json records one consumption, audit and outbox row before retry, then ALREADY_ACCEPTED for the original intent |
| Emergency Deliver and ReceiverSafety | emergency_crash_study.py dispatches the accepted operation twice and checks the other intent separately | The final record shows a single receipt. The fixture checks exact envelope and projected values |

The tables record a correspondence between selected abstract transitions and observations made by executable fixtures.


## Emergency permit outcomes

| Scenario | Cases | Consumed | Audit rows | Outbox rows | Receipts |
|---|---:|---:|---:|---:|---:|
| same intent retry | 32 | 32 | 32 | 32 | 32 |
| distinct intents | 32 | 32 | 32 | 32 | 32 |
| concurrent intents | 32 | 32 | 32 | 32 | 32 |
| expires before commit | 32 | 0 | 0 | 0 | 0 |
| revoked before commit | 32 | 0 | 0 | 0 | 0 |
| write failure rolls back | 32 | 32 | 32 | 32 | 32 |

## Concurrent latency and throughput

Values show the median and first and third quartiles. Throughput is summarized over three batches per setting.

| Setting | Latency median [Q1, Q3], ms | Throughput median [Q1, Q3], accepts/s |
|---|---:|---:|
| 1 workers fixed expected decision | 6.20 [5.31, 7.53] | 144.10 [131.73, 150.72] |
| 1 workers resident opa | 19.20 [7.03, 30.65] | 48.63 [44.26, 67.15] |
| 4 workers fixed expected decision | 8.16 [5.87, 52.69] | 121.30 [109.24, 122.43] |
| 4 workers resident opa | 37.54 [8.57, 53.67] | 85.14 [79.50, 93.44] |
| 8 workers fixed expected decision | 8.22 [5.99, 109.15] | 94.05 [92.83, 97.47] |
| 8 workers resident opa | 69.75 [48.00, 119.60] | 60.47 [56.80, 60.83] |

## Figure S1. Payload scaling and durable write cost

[Vector figure](figures/figure_S1.pdf). Panel A shows median and P95 for the resident-OPA acceptance workload at each size and worker count. Panel B shows median latency for the isolated SQLite write comparison. Table S7 and Table S8 provide throughput and the full summary distributions. The reproducible artwork script was prepared with assistance from OpenAI Codex.

## Table S7. Message size and concurrent acceptance

| Payload (KiB) | Workers | Calls | Median [Q1, Q3] (ms) | P95 (ms) | Median [Q1, Q3] (operations/s) |
|---:|---|---:|---:|---:|---:|
| 1 | 1 | 96 | 22.57 [6.88, 32.09] | 47.19 | 44.5 [42.4, 48.3] |
| 1 | 4 | 96 | 32.39 [9.14, 46.30] | 101.34 | 98.8 [95.7, 108.6] |
| 1 | 8 | 96 | 41.39 [18.30, 89.77] | 289.22 | 81.9 [70.5, 93.0] |
| 16 | 1 | 96 | 15.11 [6.38, 30.56] | 40.91 | 56.0 [52.3, 59.4] |
| 16 | 4 | 96 | 31.89 [9.47, 46.88] | 92.92 | 93.4 [90.4, 101.2] |
| 16 | 8 | 96 | 43.54 [17.11, 101.57] | 284.88 | 77.7 [72.1, 85.7] |
| 128 | 1 | 96 | 30.88 [18.87, 37.84] | 50.91 | 34.1 [33.2, 34.9] |
| 128 | 4 | 96 | 28.13 [14.22, 43.49] | 70.10 | 111.6 [100.2, 124.7] |
| 128 | 8 | 96 | 49.88 [29.74, 82.08] | 332.65 | 68.3 [59.7, 73.4] |

## Table S8. Single-commit and split-write timing

| Payload (KiB) | Write mode | Calls | Median [Q1, Q3] (ms) | P95 (ms) | Median [Q1, Q3] (operations/s) |
|---:|---|---:|---:|---:|---:|
| 1 | atomic | 192 | 1.29 [1.23, 1.37] | 1.54 | 734.5 [716.8, 745.0] |
| 1 | split | 192 | 3.37 [3.24, 3.52] | 4.14 | 281.0 [272.0, 290.4] |
| 16 | atomic | 192 | 1.41 [1.30, 2.22] | 3.04 | 534.8 [526.8, 576.4] |
| 16 | split | 192 | 3.49 [3.35, 3.81] | 8.08 | 257.0 [227.1, 276.2] |
| 128 | atomic | 192 | 1.85 [1.64, 2.67] | 3.18 | 431.9 [417.6, 468.8] |
| 128 | split | 192 | 4.09 [3.80, 5.95] | 8.35 | 211.3 [179.0, 227.2] |

Payload size denotes canonical message JSON. The serialized outbox row also contains metadata. The throughput distributions are calculated from four batch wall times per setting. Raw timings, configuration and platform metadata are available in payload_size_results.json and commit_cost_results.json.

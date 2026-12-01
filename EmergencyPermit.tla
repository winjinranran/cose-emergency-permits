---- MODULE EmergencyPermit ----
EXTENDS FiniteSets, Naturals

\* SplitWrite is a falsification control. With SplitWrite = FALSE, Decide
\* records status, consumption, audit and outbox in one step, which is the
\* acceptance transaction the implementation runs. With SplitWrite = TRUE the
\* same acceptance is issued as three separate writes (status and consumption
\* first, then the audit row, then the outbox row) and a crash may interrupt
\* the sequence. The split run is not a proposed design; it exists to show
\* that the checked invariants can fail.
CONSTANTS Intents, Permits, NoPermit, SplitWrite
VARIABLES status, pending, running, consumed, audit, outbox, received, retries
vars == <<status, pending, running, consumed, audit, outbox, received, retries>>
EmptyPending == [i \in Intents |-> NoPermit]

Init ==
    /\ status = [p \in Permits |-> "fresh"]
    /\ pending = EmptyPending
    /\ running = TRUE
    /\ consumed = {}
    /\ audit = {}
    /\ outbox = {}
    /\ received = {}
    /\ retries = {}

Stage(p, i) ==
    /\ running
    /\ status[p] = "fresh"
    /\ pending[i] = NoPermit
    /\ <<p, i>> \notin consumed
    /\ pending' = [pending EXCEPT ![i] = p]
    /\ UNCHANGED <<status, running, consumed, audit, outbox, received, retries>>

CanConsume(p) == status[p] = "fresh"
SkipConsumptionCheck(p) == p \in Permits
HasOutbox(op) == op \in outbox
SkipOutboxCheck(op) == op \in Permits \X Intents

Decide(p, i, succeeds) ==
    /\ running
    /\ CanConsume(p)
    /\ pending[i] = p
    /\ pending' = [pending EXCEPT ![i] = NoPermit]
    /\ IF ~succeeds
       THEN UNCHANGED <<status, consumed, audit, outbox>>
       ELSE IF SplitWrite
            THEN /\ status' = [status EXCEPT ![p] = "consumed"]
                 /\ consumed' = consumed \cup {<<p, i>>}
                 /\ UNCHANGED <<audit, outbox>>
            ELSE /\ status' = [status EXCEPT ![p] = "consumed"]
                 /\ consumed' = consumed \cup {<<p, i>>}
                 /\ audit' = audit \cup {<<p, i>>}
                 /\ outbox' = outbox \cup {<<p, i>>}
    /\ UNCHANGED <<running, received, retries>>

WriteAudit(p, i) ==
    /\ running
    /\ SplitWrite
    /\ <<p, i>> \in consumed
    /\ <<p, i>> \notin audit
    /\ audit' = audit \cup {<<p, i>>}
    /\ UNCHANGED <<status, pending, running, consumed, outbox, received, retries>>

WriteOutbox(p, i) ==
    /\ running
    /\ SplitWrite
    /\ <<p, i>> \in audit
    /\ <<p, i>> \notin outbox
    /\ outbox' = outbox \cup {<<p, i>>}
    /\ UNCHANGED <<status, pending, running, consumed, audit, received, retries>>

\* True once a new operation has been consumed without both of its records.
SplitWindow ==
    \E p \in Permits : \E i \in Intents :
        /\ <<p, i>> \in consumed
        /\ (<<p, i>> \notin audit \/ <<p, i>> \notin outbox)

Invalidate(p, reason) ==
    /\ status[p] = "fresh"
    /\ status' = [status EXCEPT ![p] = reason]
    /\ UNCHANGED <<pending, running, consumed, audit, outbox, received, retries>>

ClearRejected(i) ==
    /\ running
    /\ pending[i] \in Permits
    /\ status[pending[i]] # "fresh"
    /\ pending' = [pending EXCEPT ![i] = NoPermit]
    /\ UNCHANGED <<status, running, consumed, audit, outbox, received, retries>>

Crash ==
    /\ running
    /\ (pending # EmptyPending \/ SplitWindow)
    /\ running' = FALSE
    /\ pending' = EmptyPending
    /\ UNCHANGED <<status, consumed, audit, outbox, received, retries>>

Restart ==
    /\ ~running
    /\ running' = TRUE
    /\ UNCHANGED <<status, pending, consumed, audit, outbox, received, retries>>

Retry(op) ==
    /\ running
    /\ op \in consumed \ retries
    /\ retries' = retries \cup {op}
    /\ UNCHANGED <<status, pending, running, consumed, audit, outbox, received>>

Deliver(op) ==
    /\ running
    /\ HasOutbox(op)
    /\ op \notin received
    /\ received' = received \cup {op}
    /\ UNCHANGED <<status, pending, running, consumed, audit, outbox, retries>>

PermitStep(p) ==
    \/ \E i \in Intents : Stage(p, i) \/ Decide(p, i, TRUE) \/ Decide(p, i, FALSE)
                        \/ Retry(<<p, i>>) \/ Deliver(<<p, i>>)
                        \/ WriteAudit(p, i) \/ WriteOutbox(p, i)
    \/ \E reason \in {"expired", "revoked"} : Invalidate(p, reason)

Next ==
    \/ \E p \in Permits : PermitStep(p)
    \/ \E i \in Intents : ClearRejected(i)
    \/ Crash \/ Restart

Spec == Init /\ [][Next]_vars

ForPermit(rows, p) == {op \in rows : op[1] = p}
OneSpend == \A p \in Permits : Cardinality(ForPermit(consumed, p)) <= 1
AtomicAcceptance ==
    /\ consumed = audit
    /\ consumed = outbox
    /\ \A p \in Permits : ((status[p] = "consumed") <=> (ForPermit(consumed, p) # {}))
ReceiverSafety == received \subseteq outbox /\ retries \subseteq consumed
OfflineHasNoPending == (~running) => pending = EmptyPending

DurableView(p) ==
    <<status[p], ForPermit(consumed, p), ForPermit(audit, p), ForPermit(outbox, p),
      ForPermit(received, p), ForPermit(retries, p)>>
PermitIsolation ==
    [] [\A p \in Permits :
           PermitStep(p) => (\A q \in Permits \ {p} : UNCHANGED DurableView(q))]_vars
RecoveryKeepsDurable ==
    [] [(running' # running) =>
         UNCHANGED <<status, consumed, audit, outbox, received, retries>>]_vars
====

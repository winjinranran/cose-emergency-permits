---- MODULE Release ----
EXTENDS Naturals
Groups == {"A", "B"}
VARIABLES revision, confirmation, active, accepted, delivered
vars == <<revision, confirmation, active, accepted, delivered>>

Init ==
    /\ revision = [g \in Groups |-> 0]
    /\ confirmation = [g \in Groups |-> 0]
    /\ active = [g \in Groups |-> TRUE]
    /\ accepted = [g \in Groups |-> 3]
    /\ delivered = [g \in Groups |-> 3]

Update(g) ==
    /\ revision[g] < 2
    /\ revision' = [revision EXCEPT ![g] = @ + 1]
    /\ active' \in {[active EXCEPT ![g] = TRUE], [active EXCEPT ![g] = FALSE]}
    /\ UNCHANGED <<confirmation, accepted, delivered>>

Refresh(g) ==
    /\ accepted[g] = 3
    /\ active[g]
    /\ confirmation' = [confirmation EXCEPT ![g] = revision[g]]
    /\ UNCHANGED <<revision, active, accepted, delivered>>

ConfirmationCurrent(g) == confirmation[g] = revision[g]
SkipConfirmationCheck(g) == g \in Groups

Accept(g) ==
    /\ accepted[g] = 3
    /\ active[g]
    /\ ConfirmationCurrent(g)
    /\ accepted' = [accepted EXCEPT ![g] = revision[g]]
    /\ UNCHANGED <<revision, confirmation, active, delivered>>

Deliver(g) ==
    /\ accepted[g] # 3
    /\ delivered' = [delivered EXCEPT ![g] = accepted[g]]
    /\ UNCHANGED <<revision, confirmation, active, accepted>>

Next == \E g \in Groups : Update(g) \/ Refresh(g) \/ Accept(g) \/ Deliver(g)
Spec == Init /\ [][Next]_vars
ReceiptSafety ==
    \A g \in Groups :
      /\ (accepted[g] # 3 => accepted[g] = confirmation[g] /\ accepted[g] <= revision[g])
      /\ (delivered[g] # 3 => delivered[g] = accepted[g])
====



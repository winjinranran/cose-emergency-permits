package forwarding

import rego.v1

ordinary(r) := {f | some f in r.request; r.state == "valid"; r.recipient_match; r.purpose_match; f in r.scope}
restricted(r) := {f | some f in r.request; r.permit == "valid"; f in {"name", "role"}}

decision(r) := {"action": "ALLOW", "fields": sort(ordinary(r)), "audit": false} if {
    count(ordinary(r)) == count(r.request)
} else := {"action": "TRANSFORM", "fields": sort(ordinary(r)), "audit": false} if {
    count(ordinary(r)) > 0
} else := {"action": "EMERGENCY_RESTRICTED", "fields": sort(restricted(r)), "audit": true} if {
    count(restricted(r)) > 0
} else := {"action": "DENY", "fields": [], "audit": false} if {
    r.state == "denied"
} else := {"action": "ASK", "fields": [], "audit": false}

decisions := [decision(r) | some r in input]

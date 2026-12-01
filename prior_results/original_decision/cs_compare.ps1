param([Parameter(Mandatory)][string]$Matrix)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'policy_engine.ps1')
$now = [DateTimeOffset]::Parse('2026-01-01T00:00:00Z')
$policy = @{ AllowRedaction = $true; EmergencyFields = @('name', 'role') }
foreach ($line in [IO.File]::ReadLines($Matrix)) {
    $row = ConvertFrom-Json -InputObject $line -AsHashtable
    $consent = $null
    if ($row.state -ne 'none') {
        $status = switch ($row.state) {
            'denied' { 'denied' }
            'unknown' { 'unknown' }
            default { 'granted' }
        }
        $consent = @{
            SubjectId = 'person-1'
            Recipient = $(if ($row.recipient_match) { 'group-A' } else { 'group-B' })
            Purpose = $(if ($row.purpose_match) { 'coordination' } else { 'publicity' })
            Status = $status
            Verified = $row.state -ne 'unverified'
            Fields = $row.scope
            IssuedAt = $now.AddDays(-1)
            ExpiresAt = $(if ($row.state -eq 'expired') { $now.AddSeconds(-1) } else { $now.AddDays(1) })
        }
    }
    $permit = $null
    if ($row.permit -ne 'none') {
        $permit = @{
            SubjectId = 'person-1'; ActorId = 'sender-1'; Recipient = 'group-A'
            Purpose = 'coordination'; Verified = $row.permit -eq 'valid'
            IssuedAt = $now.AddHours(-1); ExpiresAt = $now.AddHours(1)
            PermitId = 'permit-1'; EmergencyId = 'event-1'
        }
    }
    $request = @{
        RequestId = 'request-1'; SubjectId = 'person-1'; ActorId = 'sender-1'
        Recipient = 'group-A'; Purpose = 'coordination'; Fields = $row.request
        RecommendationSource = $row.cue; Consent = $consent; EmergencyPermit = $permit
    }
    $decision = Evaluate-ForwardRequest $request $policy $now
    @{ id = $row.id; action = $decision.Action; fields = $decision.AllowedFields
       audit = $decision.AuditRequired } | ConvertTo-Json -Compress
}

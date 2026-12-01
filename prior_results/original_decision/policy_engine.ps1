# Consent-scoped forwarding reference monitor
# Tested with PowerShell 7.6.9; standard library only.

function New-Decision {
    param([string]$Action, [string[]]$AllowedFields = @(), [string]$Reason,
          [string[]]$Missing = @(), [bool]$AuditRequired = $false, $AuditEvent = $null)
    [pscustomobject]@{
        Action = $Action
        AllowedFields = @($AllowedFields | Sort-Object -Unique)
        Reason = $Reason
        Missing = @($Missing | Sort-Object -Unique)
        AuditRequired = $AuditRequired
        AuditEvent = $AuditEvent
    }
}

function Test-ExactText {
    param([string]$A, [string]$B)
    return (-not [string]::IsNullOrWhiteSpace($A) -and -not [string]::IsNullOrWhiteSpace($B) -and $A -ceq $B)
}

function Get-FieldIntersection {
    param([string[]]$Left, [string[]]$Right)
    $r = @{}
    foreach ($f in @($Right)) { if (-not [string]::IsNullOrWhiteSpace([string]$f)) { $r[[string]$f] = $true } }
    return @(@($Left) | Where-Object { -not [string]::IsNullOrWhiteSpace([string]$_) -and $r.ContainsKey([string]$_) } | Sort-Object -Unique)
}

function Test-ConsentScope {
    param($Request, $Consent, [DateTimeOffset]$Now)
    if ($null -eq $Consent) { return $false }
    if ($Consent.Verified -ne $true -or $Consent.Status -cne 'granted') { return $false }
    $consentFields = @($Consent.Fields)
    if ($consentFields.Count -eq 0 -or @($consentFields | Where-Object { [string]::IsNullOrWhiteSpace([string]$_) }).Count -gt 0) { return $false }
    if (-not (Test-ExactText $Consent.SubjectId $Request.SubjectId)) { return $false }
    if (-not (Test-ExactText $Consent.Recipient $Request.Recipient)) { return $false }
    if (-not (Test-ExactText $Consent.Purpose $Request.Purpose)) { return $false }
    try {
        $issued = [DateTimeOffset]::Parse([string]$Consent.IssuedAt)
        $expires = [DateTimeOffset]::Parse([string]$Consent.ExpiresAt)
    } catch { return $false }
    if ($Now -lt $issued -or $Now -ge $expires) { return $false }
    return $true
}

function Test-EmergencyPermit {
    param($Request, $Permit, $Policy, [DateTimeOffset]$Now)
    if ($null -eq $Permit -or $Permit.Verified -ne $true) { return $false }
    try {
        $issued = [DateTimeOffset]::Parse([string]$Permit.IssuedAt)
        $expires = [DateTimeOffset]::Parse([string]$Permit.ExpiresAt)
    } catch { return $false }
    if ($Now -lt $issued -or $Now -ge $expires) { return $false }
    foreach ($name in @('SubjectId','ActorId','Recipient','Purpose')) {
        if (-not (Test-ExactText $Permit[$name] $Request[$name])) { return $false }
    }
    return $true
}

function Evaluate-ForwardRequest {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory=$true)]$Request,
        [Parameter(Mandatory=$true)]$Policy,
        [Parameter(Mandatory=$true)][DateTimeOffset]$Now
    )

    $missing = @()
    foreach ($name in @('SubjectId','ActorId','Recipient','Purpose')) {
        if ([string]::IsNullOrWhiteSpace([string]$Request[$name])) { $missing += $name }
    }
    if (@($Request.Fields).Count -eq 0) { $missing += 'Fields' }
    if ($missing.Count -gt 0) {
        if ($missing -contains 'Fields' -and $missing.Count -eq 1) {
            return New-Decision 'DENY' @() 'empty_request' @() $false $null
        }
        return New-Decision 'ASK' @() 'required_attributes_missing' $missing $false $null
    }

    $rawFields = @($Request.Fields)
    if (@($rawFields | Where-Object { [string]::IsNullOrWhiteSpace([string]$_) }).Count -gt 0) {
        return New-Decision 'ASK' @() 'invalid_field_label' @('fields') $false $null
    }
    $requestedFields = @($rawFields | Sort-Object -Unique)
    $consent = $Request.Consent
    $consentScopeValid = Test-ConsentScope $Request $consent $Now
    if ($consentScopeValid) {
        $authorized = Get-FieldIntersection $requestedFields $consent.Fields
        if ($authorized.Count -eq $requestedFields.Count) {
            return New-Decision 'ALLOW' $authorized 'verified_scoped_consent' @() $false $null
        }
        if ($authorized.Count -gt 0 -and $Policy.AllowRedaction -eq $true) {
            return New-Decision 'TRANSFORM' $authorized 'remove_fields_outside_consent_scope' @() $false $null
        }
        if ($authorized.Count -gt 0) {
            return New-Decision 'ASK' @() 'partial_scope_requires_confirmation' @('consent_scope') $false $null
        }
    }

    $permit = $Request.EmergencyPermit
    if (Test-EmergencyPermit $Request $permit $Policy $Now) {
        $minimal = Get-FieldIntersection $requestedFields $Policy.EmergencyFields
        if ($minimal.Count -gt 0) {
            $event = [pscustomobject]@{
                Event = 'restricted_emergency_disclosure'
                RequestId = [string]$Request.RequestId
                PermitId = [string]$permit.PermitId
                EmergencyId = [string]$permit.EmergencyId
                Fields = @($minimal)
            }
            return New-Decision 'EMERGENCY_RESTRICTED' $minimal 'verified_emergency_permit_and_minimal_fields' @() $true $event
        }
    }

    if ($null -ne $consent -and $consent.Verified -eq $true -and $consent.Status -ceq 'denied') {
        return New-Decision 'DENY' @() 'verified_denial' @() $false $null
    }
    if ($null -ne $consent -and $consent.Verified -eq $true -and $consent.Status -ceq 'granted' -and $consentScopeValid -and $Policy.AllowRedaction -ne $true) {
        return New-Decision 'ASK' @() 'partial_scope_requires_confirmation' @('consent_scope') $false $null
    }
    return New-Decision 'ASK' @() 'consent_missing_invalid_expired_or_scope_mismatch' @('valid_scoped_consent') $false $null
}




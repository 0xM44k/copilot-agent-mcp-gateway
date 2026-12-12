#Requires -Modules ActiveDirectory
<#
.SYNOPSIS
    Sets up CloudConnector service groups and user assignments in Active Directory.

.DESCRIPTION
    This script:
    1. Creates three service groups: SVC_API_Users, SVC_CMD_Users, SVC_DB_Users
    2. Renames clyde.hull to clyde.hill (if the old name exists)
    3. Assigns AD users to service groups based on their role

    Run on the AD domain controller or a machine with RSAT AD tools installed.

.PARAMETER Server
    AD domain controller IP address (default: 192.168.1.25)

.PARAMETER Credential
    PSCredential for AD admin. If not provided, prompts for credentials.

.EXAMPLE
    .\Setup-AD-ServiceGroups.ps1 -Server 192.168.1.25

.EXAMPLE
    $cred = Get-Credential -UserName "Administrator@yellowhole.com"
    .\Setup-AD-ServiceGroups.ps1 -Server 10.0.0.5 -Credential $cred

.NOTES
    Author: CloudConnector PoC Dashboard
    Date:   March 26, 2026
    Domain: yellowhole.com (DC=yellowhole,DC=com)
#>

param(
    [string]$Server = "192.168.1.25",
    [PSCredential]$Credential
)

$ErrorActionPreference = "Stop"

# --- Configuration ---
$Domain       = "yellowhole.com"
$BaseDN       = "DC=yellowhole,DC=com"
$GroupsOU     = "CN=Users,$BaseDN"
$AdminUser    = "Administrator@$Domain"
$AdminPass    = "s3cure_p@ssw0rd"

# Service groups to create
$ServiceGroups = @(
    @{ Name = "SVC_API_Users";  Description = "CloudConnector REST API Service access" }
    @{ Name = "SVC_CMD_Users";  Description = "CloudConnector CmdLine Service access" }
    @{ Name = "SVC_DB_Users";   Description = "CloudConnector DB Service access" }
    @{ Name = "SVC_FILE_Users"; Description = "CloudConnector File Storage Service access" }
    @{ Name = "SVC_MSG_Users";  Description = "CloudConnector Message Queue Service access" }
    @{ Name = "SVC_AWS_Users";  Description = "CloudConnector AWS Cloud Service access" }
)

# User-to-group assignments
# Format: sAMAccountName = @("Group1", "Group2", ...)
$UserAssignments = @{
    "james.rose" = @("SVC_API_Users", "SVC_CMD_Users", "SVC_FILE_Users")
    "clyde.hill" = @("SVC_API_Users", "SVC_DB_Users", "SVC_MSG_Users")
    "hmfazil"    = @("SVC_API_Users", "SVC_CMD_Users", "SVC_DB_Users", "SVC_FILE_Users", "SVC_MSG_Users", "SVC_AWS_Users")
}

# Rename map: old sAMAccountName -> new values
$RenameUsers = @(
    @{
        OldSAM       = "clyde.hull"
        NewSAM       = "clyde.hill"
        NewUPN       = "clyde.hill@$Domain"
        NewSurname   = "hill"
        NewDisplay   = "clyde hill"
        NewCN        = "clyde hill"
    }
)

# --- Build credential if not provided ---
if (-not $Credential) {
    $SecurePass = ConvertTo-SecureString $AdminPass -AsPlainText -Force
    $Credential = New-Object System.Management.Automation.PSCredential($AdminUser, $SecurePass)
}

$ADParams = @{
    Server     = $Server
    Credential = $Credential
}

Write-Host "============================================" -ForegroundColor Cyan
Write-Host " CloudConnector AD Setup Script" -ForegroundColor Cyan
Write-Host " Server: $Server | Domain: $Domain" -ForegroundColor Cyan
Write-Host "============================================" -ForegroundColor Cyan
Write-Host ""

# --- Step 1: Test AD connection ---
Write-Host "[1/4] Testing AD connection..." -ForegroundColor Yellow
try {
    $domainInfo = Get-ADDomain @ADParams
    Write-Host "  Connected to: $($domainInfo.DNSRoot)" -ForegroundColor Green
    Write-Host "  Domain DN:    $($domainInfo.DistinguishedName)" -ForegroundColor Green
} catch {
    Write-Host "  FAILED: Cannot connect to AD at $Server" -ForegroundColor Red
    Write-Host "  Error: $_" -ForegroundColor Red
    exit 1
}

# --- Step 2: Create service groups ---
Write-Host ""
Write-Host "[2/4] Creating service groups..." -ForegroundColor Yellow

foreach ($grp in $ServiceGroups) {
    $existing = Get-ADGroup -Filter "Name -eq '$($grp.Name)'" @ADParams -ErrorAction SilentlyContinue
    if ($existing) {
        Write-Host "  $($grp.Name) — already exists" -ForegroundColor DarkGray
    } else {
        try {
            New-ADGroup -Name $grp.Name `
                        -GroupScope Global `
                        -GroupCategory Security `
                        -Path $GroupsOU `
                        -Description $grp.Description `
                        @ADParams
            Write-Host "  $($grp.Name) — CREATED" -ForegroundColor Green
        } catch {
            Write-Host "  $($grp.Name) — FAILED: $_" -ForegroundColor Red
        }
    }
}

# --- Step 3: Rename users ---
Write-Host ""
Write-Host "[3/4] Renaming users..." -ForegroundColor Yellow

foreach ($rename in $RenameUsers) {
    $oldUser = Get-ADUser -Filter "sAMAccountName -eq '$($rename.OldSAM)'" @ADParams -ErrorAction SilentlyContinue
    $newUser = Get-ADUser -Filter "sAMAccountName -eq '$($rename.NewSAM)'" @ADParams -ErrorAction SilentlyContinue

    if ($newUser) {
        Write-Host "  $($rename.NewSAM) — already exists (skip rename)" -ForegroundColor DarkGray
    } elseif ($oldUser) {
        try {
            # Update attributes
            Set-ADUser -Identity $oldUser `
                       -SamAccountName $rename.NewSAM `
                       -UserPrincipalName $rename.NewUPN `
                       -Surname $rename.NewSurname `
                       -DisplayName $rename.NewDisplay `
                       @ADParams

            # Rename the CN (distinguished name)
            Rename-ADObject -Identity $oldUser.DistinguishedName `
                            -NewName $rename.NewCN `
                            @ADParams

            Write-Host "  $($rename.OldSAM) -> $($rename.NewSAM) — RENAMED" -ForegroundColor Green
        } catch {
            Write-Host "  $($rename.OldSAM) -> $($rename.NewSAM) — FAILED: $_" -ForegroundColor Red
        }
    } else {
        Write-Host "  $($rename.OldSAM) — not found (nothing to rename)" -ForegroundColor DarkGray
    }
}

# --- Step 4: Assign users to groups ---
Write-Host ""
Write-Host "[4/4] Assigning users to service groups..." -ForegroundColor Yellow

foreach ($sam in $UserAssignments.Keys) {
    $user = Get-ADUser -Filter "sAMAccountName -eq '$sam'" @ADParams -ErrorAction SilentlyContinue
    if (-not $user) {
        Write-Host "  $sam — USER NOT FOUND (skipped)" -ForegroundColor Red
        continue
    }

    $currentGroups = (Get-ADPrincipalGroupMembership -Identity $user @ADParams).Name

    foreach ($groupName in $UserAssignments[$sam]) {
        if ($currentGroups -contains $groupName) {
            Write-Host "  $sam -> $groupName — already member" -ForegroundColor DarkGray
        } else {
            try {
                Add-ADGroupMember -Identity $groupName -Members $user @ADParams
                Write-Host "  $sam -> $groupName — ADDED" -ForegroundColor Green
            } catch {
                Write-Host "  $sam -> $groupName — FAILED: $_" -ForegroundColor Red
            }
        }
    }
}

# --- Summary ---
Write-Host ""
Write-Host "============================================" -ForegroundColor Cyan
Write-Host " Setup Complete" -ForegroundColor Cyan
Write-Host "============================================" -ForegroundColor Cyan
Write-Host ""
Write-Host "Service Groups:" -ForegroundColor White
foreach ($grp in $ServiceGroups) {
    $members = (Get-ADGroupMember -Identity $grp.Name @ADParams -ErrorAction SilentlyContinue).Name
    $memberList = if ($members) { $members -join ", " } else { "(empty)" }
    Write-Host "  $($grp.Name): $memberList"
}

Write-Host ""
Write-Host "User Assignments:" -ForegroundColor White
foreach ($sam in $UserAssignments.Keys) {
    $user = Get-ADUser -Filter "sAMAccountName -eq '$sam'" -Properties MemberOf @ADParams -ErrorAction SilentlyContinue
    if ($user) {
        $groups = ($user.MemberOf | ForEach-Object { ($_ -split ',')[0] -replace 'CN=','' }) -join ", "
        Write-Host "  $sam: $groups"
    }
}

Write-Host ""
Write-Host "Done. You can now configure the CloudConnector dashboard to point" -ForegroundColor Green
Write-Host "to this AD server and sync users via SaaSAppZ." -ForegroundColor Green

#Requires -Modules ActiveDirectory
<#
.SYNOPSIS
    Complete AD setup for CloudConnector PoC on a NEW Windows Server / Domain Controller.

.DESCRIPTION
    Run this on a fresh AD domain controller to create:
    1. Service groups: SVC_API_Users, SVC_CMD_Users, SVC_DB_Users
    2. Users: hmfazil, james.rose, clyde.hill (with all attributes)
    3. Group assignments matching the CloudConnector PoC access model
    4. Password policy: "Password never expires" + "Cannot change password"

    After running this script, configure the CloudConnector dashboard
    (.ad_config.json) to point to this AD server's IP.

.PARAMETER Server
    AD domain controller IP or hostname (default: localhost)

.PARAMETER Domain
    AD domain name (default: yellowhole.com)

.PARAMETER Password
    Common password for all created users (default: s3cure_p@ssw0rd)

.PARAMETER AdminUser
    Admin account to authenticate (default: Administrator@<Domain>)

.PARAMETER AdminPass
    Admin password (default: prompted)

.EXAMPLE
    # Run directly on the domain controller:
    .\Setup-New-AD-For-CloudConnector.ps1

.EXAMPLE
    # Run from a remote machine:
    .\Setup-New-AD-For-CloudConnector.ps1 -Server 10.0.0.50 -Domain yellowhole.com -AdminPass "MyAdminPwd!"

.NOTES
    Author:  CloudConnector PoC Dashboard
    Date:    March 26, 2026
    Tested:  Windows Server 2019/2022 with AD DS role installed
#>

param(
    [string]$Server    = "localhost",
    [string]$Domain    = "yellowhole.com",
    [string]$Password  = "s3cure_p@ssw0rd",
    [string]$AdminUser = "",
    [string]$AdminPass = ""
)

$ErrorActionPreference = "Stop"

# --- Derived values ---
$DomainParts = $Domain.Split('.')
$BaseDN      = ($DomainParts | ForEach-Object { "DC=$_" }) -join ','
$UsersOU     = "CN=Users,$BaseDN"

if (-not $AdminUser) { $AdminUser = "Administrator@$Domain" }

# --- Build credential ---
if ($AdminPass) {
    $SecurePass = ConvertTo-SecureString $AdminPass -AsPlainText -Force
    $Credential = New-Object System.Management.Automation.PSCredential($AdminUser, $SecurePass)
} else {
    $Credential = Get-Credential -UserName $AdminUser -Message "Enter AD admin password"
}

$ADParams = @{
    Server     = $Server
    Credential = $Credential
}

$SecureUserPass = ConvertTo-SecureString $Password -AsPlainText -Force

# ─────────────────────────────────────────────────────────
#  CONFIGURATION — Edit these to match your needs
# ─────────────────────────────────────────────────────────

# Service groups to create
$ServiceGroups = @(
    @{ Name = "SVC_API_Users";  Description = "CloudConnector — REST API Service access (port 8393)" }
    @{ Name = "SVC_CMD_Users";  Description = "CloudConnector — CmdLine Service access (port 8083)" }
    @{ Name = "SVC_DB_Users";   Description = "CloudConnector — DB Service / MariaDB access (port 3308)" }
    @{ Name = "SVC_FILE_Users"; Description = "CloudConnector — File Storage Service access" }
    @{ Name = "SVC_MSG_Users";  Description = "CloudConnector — Message Queue Service access" }
)

# Users to create
# Each user gets: sAMAccountName, UPN, display name, department, title, groups
$Users = @(
    @{
        SAM         = "hmfazil"
        FirstName   = "H"
        LastName    = "Fazil"
        DisplayName = "H M Fazil"
        Department  = "Engineering"
        Title       = "Lead Developer"
        Company     = "YellowHole Corp"
        Groups      = @("SVC_API_Users", "SVC_CMD_Users", "SVC_DB_Users", "SVC_FILE_Users", "SVC_MSG_Users")
    }
    @{
        SAM         = "james.rose"
        FirstName   = "James"
        LastName    = "Rose"
        DisplayName = "James Rose"
        Department  = "Engineering"
        Title       = "Developer"
        Company     = "YellowHole Corp"
        Groups      = @("SVC_API_Users", "SVC_CMD_Users", "SVC_FILE_Users")
    }
    @{
        SAM         = "clyde.hill"
        FirstName   = "Clyde"
        LastName    = "Hill"
        DisplayName = "Clyde Hill"
        Department  = "Operations"
        Title       = "DBA"
        Company     = "YellowHole Corp"
        Groups      = @("SVC_API_Users", "SVC_DB_Users", "SVC_MSG_Users")
    }
)

# ─────────────────────────────────────────────────────────
#  EXECUTION
# ─────────────────────────────────────────────────────────

Write-Host ""
Write-Host "========================================================" -ForegroundColor Cyan
Write-Host "  CloudConnector PoC — Active Directory Setup" -ForegroundColor Cyan
Write-Host "========================================================" -ForegroundColor Cyan
Write-Host "  Server:   $Server"
Write-Host "  Domain:   $Domain"
Write-Host "  Base DN:  $BaseDN"
Write-Host "  Users OU: $UsersOU"
Write-Host "  Password: $Password (same for all users)"
Write-Host "========================================================" -ForegroundColor Cyan
Write-Host ""

# ── Step 1: Test connection ──────────────────────────────
Write-Host "[1/5] Testing AD connection..." -ForegroundColor Yellow
try {
    $domainInfo = Get-ADDomain @ADParams
    Write-Host "  Connected to: $($domainInfo.DNSRoot)" -ForegroundColor Green
    Write-Host "  Forest:       $($domainInfo.Forest)" -ForegroundColor Green
    Write-Host "  Domain DN:    $($domainInfo.DistinguishedName)" -ForegroundColor Green
} catch {
    Write-Host "  FAILED: Cannot connect to AD at $Server" -ForegroundColor Red
    Write-Host "  Error: $_" -ForegroundColor Red
    Write-Host ""
    Write-Host "  Make sure:" -ForegroundColor Yellow
    Write-Host "    - AD DS role is installed and domain is promoted" -ForegroundColor Yellow
    Write-Host "    - The server is reachable on port 389 (LDAP)" -ForegroundColor Yellow
    Write-Host "    - Administrator credentials are correct" -ForegroundColor Yellow
    exit 1
}

# ── Step 2: Create service groups ────────────────────────
Write-Host ""
Write-Host "[2/5] Creating service groups..." -ForegroundColor Yellow

foreach ($grp in $ServiceGroups) {
    $existing = Get-ADGroup -Filter "Name -eq '$($grp.Name)'" @ADParams -ErrorAction SilentlyContinue
    if ($existing) {
        Write-Host "  $($grp.Name) — already exists" -ForegroundColor DarkGray
    } else {
        try {
            New-ADGroup -Name $grp.Name `
                        -GroupScope Global `
                        -GroupCategory Security `
                        -Path $UsersOU `
                        -Description $grp.Description `
                        @ADParams
            Write-Host "  $($grp.Name) — CREATED" -ForegroundColor Green
        } catch {
            Write-Host "  $($grp.Name) — FAILED: $_" -ForegroundColor Red
        }
    }
}

# ── Step 3: Create users ─────────────────────────────────
Write-Host ""
Write-Host "[3/5] Creating users..." -ForegroundColor Yellow

foreach ($u in $Users) {
    $sam = $u.SAM
    $upn = "$sam@$Domain"

    $existing = Get-ADUser -Filter "sAMAccountName -eq '$sam'" @ADParams -ErrorAction SilentlyContinue
    if ($existing) {
        Write-Host "  $sam — already exists, updating attributes..." -ForegroundColor DarkGray
        try {
            Set-ADUser -Identity $existing `
                       -GivenName $u.FirstName `
                       -Surname $u.LastName `
                       -DisplayName $u.DisplayName `
                       -Department $u.Department `
                       -Title $u.Title `
                       -Company $u.Company `
                       -UserPrincipalName $upn `
                       -EmailAddress $upn `
                       @ADParams
            Write-Host "    Attributes updated" -ForegroundColor Green
        } catch {
            Write-Host "    Update failed: $_" -ForegroundColor Red
        }
    } else {
        try {
            New-ADUser -Name $u.DisplayName `
                       -SamAccountName $sam `
                       -UserPrincipalName $upn `
                       -GivenName $u.FirstName `
                       -Surname $u.LastName `
                       -DisplayName $u.DisplayName `
                       -Department $u.Department `
                       -Title $u.Title `
                       -Company $u.Company `
                       -EmailAddress $upn `
                       -Path $UsersOU `
                       -AccountPassword $SecureUserPass `
                       -Enabled $true `
                       -ChangePasswordAtLogon $false `
                       @ADParams
            Write-Host "  $sam — CREATED ($upn)" -ForegroundColor Green
        } catch {
            Write-Host "  $sam — FAILED: $_" -ForegroundColor Red
        }
    }
}

# ── Step 4: Set password flags ───────────────────────────
Write-Host ""
Write-Host "[4/5] Setting passwords and flags..." -ForegroundColor Yellow

foreach ($u in $Users) {
    $sam = $u.SAM
    $user = Get-ADUser -Filter "sAMAccountName -eq '$sam'" @ADParams -ErrorAction SilentlyContinue
    if (-not $user) {
        Write-Host "  $sam — not found, skipping" -ForegroundColor Red
        continue
    }

    try {
        # Reset password to the common password
        Set-ADAccountPassword -Identity $user `
                              -NewPassword $SecureUserPass `
                              -Reset `
                              @ADParams

        # Password never expires + Cannot change password
        Set-ADUser -Identity $user `
                   -PasswordNeverExpires $true `
                   -CannotChangePassword $true `
                   -Enabled $true `
                   @ADParams

        Write-Host "  $sam — password set, never expires, cannot change" -ForegroundColor Green
    } catch {
        Write-Host "  $sam — FAILED: $_" -ForegroundColor Red
    }
}

# Also set Administrator password flags
try {
    $admin = Get-ADUser -Filter "sAMAccountName -eq 'Administrator'" @ADParams
    Set-ADAccountPassword -Identity $admin -NewPassword $SecureUserPass -Reset @ADParams
    Set-ADUser -Identity $admin -PasswordNeverExpires $true @ADParams
    Write-Host "  Administrator — password set to $Password" -ForegroundColor Green
} catch {
    Write-Host "  Administrator — password update skipped: $_" -ForegroundColor DarkGray
}

# ── Step 5: Assign users to groups ───────────────────────
Write-Host ""
Write-Host "[5/5] Assigning users to service groups..." -ForegroundColor Yellow

foreach ($u in $Users) {
    $sam = $u.SAM
    $user = Get-ADUser -Filter "sAMAccountName -eq '$sam'" @ADParams -ErrorAction SilentlyContinue
    if (-not $user) {
        Write-Host "  $sam — not found, skipping" -ForegroundColor Red
        continue
    }

    $currentGroups = (Get-ADPrincipalGroupMembership -Identity $user @ADParams).Name

    foreach ($groupName in $u.Groups) {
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

# ─────────────────────────────────────────────────────────
#  SUMMARY
# ─────────────────────────────────────────────────────────
Write-Host ""
Write-Host "========================================================" -ForegroundColor Cyan
Write-Host "  SETUP COMPLETE" -ForegroundColor Cyan
Write-Host "========================================================" -ForegroundColor Cyan

Write-Host ""
Write-Host "Service Groups:" -ForegroundColor White
foreach ($grp in $ServiceGroups) {
    $members = (Get-ADGroupMember -Identity $grp.Name @ADParams -ErrorAction SilentlyContinue).Name
    $memberList = if ($members) { $members -join ", " } else { "(empty)" }
    Write-Host "  $($grp.Name): $memberList"
}

Write-Host ""
Write-Host "Users Created:" -ForegroundColor White
foreach ($u in $Users) {
    $sam = $u.SAM
    $user = Get-ADUser -Filter "sAMAccountName -eq '$sam'" -Properties MemberOf, Department, Title @ADParams -ErrorAction SilentlyContinue
    if ($user) {
        $groups = ($user.MemberOf | ForEach-Object { ($_ -split ',')[0] -replace 'CN=','' }) -join ", "
        Write-Host "  $sam ($($u.DisplayName))"
        Write-Host "    Email:      $sam@$Domain"
        Write-Host "    Password:   $Password"
        Write-Host "    Department: $($u.Department) | Title: $($u.Title)"
        Write-Host "    Groups:     $groups"
    }
}

Write-Host ""
Write-Host "Access Matrix:" -ForegroundColor White
Write-Host "  User          | API | CMD | DB  |" -ForegroundColor White
Write-Host "  --------------|-----|-----|-----|" -ForegroundColor White
foreach ($u in $Users) {
    $hasAPI = if ($u.Groups -contains "SVC_API_Users") { " Y " } else { " - " }
    $hasCMD = if ($u.Groups -contains "SVC_CMD_Users") { " Y " } else { " - " }
    $hasDB  = if ($u.Groups -contains "SVC_DB_Users")  { " Y " } else { " - " }
    $pad = $u.SAM.PadRight(14)
    Write-Host "  $pad|$hasAPI|$hasCMD|$hasDB|"
}

Write-Host ""
Write-Host "Next Steps:" -ForegroundColor Yellow
Write-Host "  1. Note this server's IP address" -ForegroundColor White
Write-Host "  2. On the CloudConnector dashboard, go to SaaSAppZ > AD Server Settings" -ForegroundColor White
Write-Host "  3. Set Server IP to this machine's IP" -ForegroundColor White
Write-Host "  4. Set Domain to: $Domain" -ForegroundColor White
Write-Host "  5. Set Base DN to: $BaseDN" -ForegroundColor White
Write-Host "  6. Set Bind User to: Administrator" -ForegroundColor White
Write-Host "  7. Set Password to: $Password" -ForegroundColor White
Write-Host "  8. Click Save & Test Connection" -ForegroundColor White
Write-Host "  9. Click Sync Now to pull users" -ForegroundColor White
Write-Host ""
Write-Host "  Or update .ad_config.json directly:" -ForegroundColor White
Write-Host "  {" -ForegroundColor DarkGray
Write-Host "    ""server"": ""<THIS_SERVER_IP>""," -ForegroundColor DarkGray
Write-Host "    ""port"": 389," -ForegroundColor DarkGray
Write-Host "    ""domain"": ""$Domain""," -ForegroundColor DarkGray
Write-Host "    ""username"": ""Administrator""," -ForegroundColor DarkGray
Write-Host "    ""password"": ""$Password""," -ForegroundColor DarkGray
Write-Host "    ""base_dn"": ""$BaseDN""," -ForegroundColor DarkGray
Write-Host "    ""enabled"": true" -ForegroundColor DarkGray
Write-Host "  }" -ForegroundColor DarkGray
Write-Host ""

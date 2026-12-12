#Requires -Modules ActiveDirectory
<#
.SYNOPSIS
    Reset all AD user passwords to a common test password and set "password never expires".

.DESCRIPTION
    Run this ON the AD domain controller (192.168.1.25).
    Sets all non-system users to password: s3cure_p@ssw0rd
    Sets flags: Password Never Expires, User Cannot Change Password

.EXAMPLE
    .\Reset-AD-Passwords.ps1
#>

$NewPassword = ConvertTo-SecureString "s3cure_p@ssw0rd" -AsPlainText -Force
$SkipUsers   = @("Guest", "krbtgt", "DefaultAccount")

Write-Host "=== AD Password Reset ===" -ForegroundColor Cyan
Write-Host "New password for all users: s3cure_p@ssw0rd" -ForegroundColor Yellow
Write-Host ""

$users = Get-ADUser -Filter * -Properties sAMAccountName, userAccountControl

foreach ($user in $users) {
    $sam = $user.sAMAccountName
    if ($SkipUsers -contains $sam) {
        Write-Host "  SKIP $sam (system account)" -ForegroundColor DarkGray
        continue
    }

    # Reset password
    try {
        Set-ADAccountPassword -Identity $user -NewPassword $NewPassword -Reset
        Write-Host "  $sam : password reset OK" -ForegroundColor Green
    } catch {
        Write-Host "  $sam : password reset FAILED — $_" -ForegroundColor Red
    }

    # Set Password Never Expires + Cannot Change Password
    try {
        Set-ADUser -Identity $user -PasswordNeverExpires $true -CannotChangePassword $true
        Write-Host "  $sam : flags set (never expires, cannot change)" -ForegroundColor Green
    } catch {
        Write-Host "  $sam : flags FAILED — $_" -ForegroundColor Red
    }
}

Write-Host ""
Write-Host "=== Done ===" -ForegroundColor Cyan
Write-Host "All users now have password: s3cure_p@ssw0rd" -ForegroundColor Yellow

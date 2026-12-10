param(
    [string]$Sandbox = 'E:\Vritan-Manual-Test-20261126-214845',
    [string]$SmtpHost = 'smtp.gmail.com',
    [ValidateSet(465,587)][int]$SmtpPort = 587,
    [string]$SmtpUsername,
    [string]$FromEmail,
    [string]$AdminEmail,
    [string[]]$AllowedRecipients = @()
)

$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath $Sandbox).Path
if ((Split-Path $root -Leaf) -notlike 'Vritan-Manual-Test-*' -or
    -not (Test-Path -LiteralPath (Join-Path $root 'test_vritan.db') -PathType Leaf) -or
    ((Get-Item -LiteralPath $root -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
    throw 'Select an existing isolated stage sandbox.'
}
$private = Join-Path $root '.patient-test-private'
if (-not (Test-Path -LiteralPath $private)) {
    New-Item -ItemType Directory -Path $private | Out-Null
    $sid = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    & icacls.exe $private /inheritance:r /grant:r "*$($sid):(OI)(CI)F" | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Could not restrict the private staging configuration directory.' }
}

if (-not $SmtpUsername) {
    $SmtpUsername = (Read-Host 'Enter fresh staging SMTP username / Gmail address').Trim()
}
if (-not $SmtpUsername) { throw 'SMTP username is required.' }
if (-not $FromEmail) { $FromEmail = $SmtpUsername }
if (-not $AdminEmail) { $AdminEmail = $FromEmail }
if (-not $AllowedRecipients.Count) {
    $recipientInput = Read-Host 'Enter owner-authorized test recipient addresses, separated by commas'
    $AllowedRecipients = @($recipientInput.Split(',') | ForEach-Object { $_.Trim() } | Where-Object { $_ })
}
if (-not $AllowedRecipients.Count) { throw 'At least one owner-authorized recipient is required.' }

$securePw = Read-Host 'Enter fresh rotated SMTP App Password (hidden)' -AsSecureString
$bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($securePw)
try {
    $plainPw = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr)
} finally {
    if ($bstr -ne [IntPtr]::Zero) { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr) }
}
if ($SmtpHost -eq 'smtp.gmail.com') { $plainPw = $plainPw -replace '\s', '' }
if (-not $plainPw) { throw 'SMTP password cannot be empty.' }

$sha256 = [Security.Cryptography.SHA256]::Create()
try {
    $digestBytes = $sha256.ComputeHash([Text.Encoding]::UTF8.GetBytes($plainPw))
    $digestHex = ([BitConverter]::ToString($digestBytes)).Replace('-', '').ToLowerInvariant()
} finally {
    $sha256.Dispose()
}

if ($digestHex -eq 'a1d301b7e62d791f5dec2c4708f8966f68d21ff4dac8d47b15daa394d23d42f3') {
    throw 'Refused: This is the historically exposed SMTP credential from repository history. Generate a fresh credential and try again.'
}

$smtpFile = Join-Path $private 'smtp-test.json'
$privatePassword = ConvertTo-SecureString $plainPw -AsPlainText -Force
$encryptedPassword = ConvertFrom-SecureString $privatePassword
$plainPw = $null
$payload = [ordered]@{
    smtpHost = $SmtpHost
    smtpPort = $SmtpPort
    smtpUsername = $SmtpUsername
    smtpPasswordProtected = $encryptedPassword
    fromEmail = $FromEmail
    adminEmail = $AdminEmail
    allowedRecipients = @($AllowedRecipients | Where-Object { $_ -and $_.Trim() })
    updatedAtUtc = [DateTime]::UtcNow.ToString('o')
}
$sid = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$temporary = Join-Path $private ('smtp-' + [Guid]::NewGuid().ToString('n') + '.tmp')
try {
    [IO.File]::WriteAllText($temporary, (ConvertTo-Json -InputObject $payload -Depth 4))
    & icacls.exe $temporary /inheritance:r /grant:r "*$($sid):F" | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Could not restrict the staging SMTP configuration.' }
    if (Test-Path -LiteralPath $smtpFile) {
        if ((Get-Item -LiteralPath $smtpFile -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
            throw 'The existing SMTP configuration path is unsafe.'
        }
        [IO.File]::Replace($temporary, $smtpFile, $null)
    } else { [IO.File]::Move($temporary, $smtpFile) }
} finally {
    if (Test-Path -LiteralPath $temporary) { Remove-Item -LiteralPath $temporary }
}

Write-Output "Saved rotated SMTP staging configuration to protected file: $smtpFile"
Write-Output 'Restart Vritan staging for the updated SMTP configuration to take effect.'

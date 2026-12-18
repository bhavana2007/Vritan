[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidatePattern('^[^\s@]+@[^\s@]+$')][string]$AdminEmail,
    [string]$Sandbox = 'E:\Vritan-Manual-Test-20261126-214845',
    [ValidateRange(1024,65535)][int]$BackendPort = 8000,
    [switch]$UseDialog
)

$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).ProviderPath
$root = (Resolve-Path -LiteralPath $Sandbox).ProviderPath
$private = Join-Path $root '.patient-test-private'
$database = Join-Path $root 'test_vritan.db'
$stateFile = Join-Path $private 'processes.json'
$lockFile = Join-Path $private 'launcher.lock'
$venvPython = Join-Path $repo 'backend\venv\Scripts\python.exe'
$resetHelper = Join-Path $PSScriptRoot 'reset-staging-admin-password.py'
$apiHelper = Join-Path $PSScriptRoot 'patient-test-api.py'

if ((Split-Path $root -Leaf) -notlike 'Vritan-Manual-Test-*' -or
    $root.StartsWith($repo + '\', [StringComparison]::OrdinalIgnoreCase) -or
    (Test-Path -LiteralPath (Join-Path $root '.env'))) {
    throw 'Select the existing isolated staging sandbox.'
}
foreach ($path in @($root, $private, $database, $stateFile, $lockFile)) {
    if ((Get-Item -LiteralPath $path -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw 'The staging sandbox contains a linked path. Recovery stopped.'
    }
}
if (-not (Test-Path -LiteralPath $database -PathType Leaf) -or
    -not (Test-Path -LiteralPath $venvPython -PathType Leaf) -or
    -not (Test-Path -LiteralPath $resetHelper -PathType Leaf)) {
    throw 'The staging database or recovery dependencies are missing.'
}

function Assert-StagingListener {
    $state = Get-Content -LiteralPath $stateFile -Raw | ConvertFrom-Json
    $records = @($state.processes | Where-Object { $_.role -eq 'Backend' -and $_.port -eq $BackendPort })
    if ($state.version -ne 2 -or $state.mode -ne 'Staging' -or $records.Count -ne 1) {
        throw 'The selected sandbox does not have a managed staging backend on that port.'
    }
    $record = $records[0]
    $listenerPattern = '^\s*TCP\s+127\.0\.0\.1:' + $BackendPort + '\s+\S+\s+LISTENING\s+(\d+)\s*$'
    $listenerIds = @(& netstat.exe -ano -p tcp | ForEach-Object {
        if ($_ -match $listenerPattern) { [int]$Matches[1] }
    } | Sort-Object -Unique)
    if ($LASTEXITCODE -ne 0 -or $listenerIds.Count -ne 1 -or $listenerIds[0] -ne [int]$record.id) {
        throw 'The local staging listener could not be verified.'
    }
    $backend = Get-Process -Id ([int]$record.id)
    $native = Get-CimInstance Win32_Process -Filter "ProcessId=$([int]$record.id)"
    $marker = [regex]::Escape($private) + '\\stop-[a-f0-9]{32}\.flag'
    $signature = '\s+"' + [regex]::Escape($apiHelper) + '"\s+"' + $marker + '"\s+' + $BackendPort + '\s*$'
    if ($backend.StartTime.ToFileTimeUtc() -ne [long]$record.start -or
        $native.Name -ne 'python.exe' -or $native.CommandLine -notmatch $signature) {
        throw 'The local backend does not match the selected staging sandbox.'
    }
}

Assert-StagingListener
if ($UseDialog) {
    Add-Type -AssemblyName PresentationFramework
    $window = [Windows.Markup.XamlReader]::Parse(@'
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        Title="VRITAN - Reset staging admin password" SizeToContent="Height" Width="490"
        WindowStartupLocation="CenterScreen" ResizeMode="NoResize" Topmost="True" FontSize="15">
    <StackPanel Margin="26">
        <TextBlock FontSize="21" FontWeight="SemiBold" Text="Reset staging admin password"/>
        <TextBlock Name="Account" Margin="0,6,0,18" TextWrapping="Wrap"/>
        <TextBlock Text="New password (8 to 128 characters)"/>
        <PasswordBox Name="First" Padding="6" Margin="0,5,0,14"/>
        <TextBlock Text="Confirm new password"/>
        <PasswordBox Name="Second" Padding="6" Margin="0,5,0,14"/>
        <TextBlock TextWrapping="Wrap" Text="This signs out previous sessions for this staging account. Wait for the login check before signing in."/>
        <TextBlock Name="Warning" TextWrapping="Wrap" Foreground="Firebrick" Margin="0,8,0,8"/>
        <StackPanel Orientation="Horizontal" HorizontalAlignment="Right">
            <Button IsCancel="True" Padding="14,7" Margin="0,0,10,0">Cancel</Button>
            <Button Name="Submit" IsDefault="True" Padding="14,7" Background="#096647" Foreground="White">Reset password</Button>
        </StackPanel>
    </StackPanel>
</Window>
'@)
    $window.FindName('Account').Text = $AdminEmail
    $first = $window.FindName('First')
    $second = $window.FindName('Second')
    $window.FindName('Submit').Add_Click({
        if ($first.SecurePassword.Length -lt 8 -or $first.SecurePassword.Length -gt 128) {
            $window.FindName('Warning').Text = 'Use 8 to 128 characters.'
        } elseif ($first.SecurePassword.Length -ne $second.SecurePassword.Length) {
            $window.FindName('Warning').Text = 'Enter the same password in both fields.'
        } else {
            $window.DialogResult = $true
        }
    })
    $window.Add_ContentRendered({ $null = $first.Focus() })
    try {
        if ($window.ShowDialog() -ne $true) { throw 'Recovery cancelled.' }
        $password = $first.SecurePassword
        $confirmation = $second.SecurePassword
    } finally {
        $first.Clear()
        $second.Clear()
    }
} else {
    Write-Host "Reset staging Super Admin password for $AdminEmail"
    $password = Read-Host 'New password' -AsSecureString
    $confirmation = Read-Host 'Confirm new password' -AsSecureString
}
$passwordPtr = [IntPtr]::Zero
$confirmationPtr = [IntPtr]::Zero
$payloadBytes = $null
$child = $null
$lease = $null
try {
    try {
        $lease = [IO.File]::Open($lockFile, [IO.FileMode]::Open, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
    } catch [IO.IOException] {
        throw 'The staging launcher is busy. Retry after it finishes.'
    }
    Assert-StagingListener

    $passwordPtr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($password)
    $confirmationPtr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($confirmation)
    $payloadBytes = [Text.Encoding]::UTF8.GetBytes((@{
        database = $database
        port = $BackendPort
        email = $AdminEmail
        password = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($passwordPtr)
        confirmation = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($confirmationPtr)
    } | ConvertTo-Json -Compress))

    $options = New-Object Diagnostics.ProcessStartInfo
    $options.FileName = $venvPython
    $options.Arguments = '-I "' + $resetHelper + '"'
    $options.WorkingDirectory = $repo
    $options.UseShellExecute = $false
    $options.CreateNoWindow = $true
    $options.RedirectStandardInput = $true
    $options.RedirectStandardOutput = $true
    $options.RedirectStandardError = $true
    $child = [Diagnostics.Process]::Start($options)
    $output = $child.StandardOutput.ReadToEndAsync()
    $errors = $child.StandardError.ReadToEndAsync()
    $pipe = $child.StandardInput.BaseStream
    $pipe.Write($payloadBytes, 0, $payloadBytes.Length)
    $pipe.Dispose()
    [Array]::Clear($payloadBytes, 0, $payloadBytes.Length)

    $child.WaitForExit()
    $null = $errors.GetAwaiter().GetResult()
    $result = $output.GetAwaiter().GetResult().Trim()
    if ($child.ExitCode -eq 0 -and $result -eq 'verified') {
        Write-Host 'Password reset. Existing sessions were invalidated. Super Admin login and Email Delivery Policy access passed.'
        return
    }
    switch ($result) {
        'mismatch' { throw 'The passwords did not match. No changes were made.' }
        'length' { throw 'Use a password between 8 and 128 characters. No changes were made.' }
        'default_password' { throw 'Choose a password other than the built-in development password.' }
        'unchanged' { throw 'Choose a password different from the current password.' }
        'unknown_admin' { throw 'No active Super Admin matches that login in this staging database.' }
        'not_ready' { throw 'The running staging API did not pass preflight. No changes were made.' }
        'login_unverified' { throw 'The password was updated, but the Super Admin login check failed.' }
        'policy_unverified' { throw 'Super Admin login passed after the reset, but the Email Delivery Policy check failed.' }
        'verification_unavailable' { throw 'The password was updated, but the staging API could not complete verification.' }
        default { throw 'Staging password recovery failed. Check that the target and dependencies are available.' }
    }
} finally {
    if ($passwordPtr -ne [IntPtr]::Zero) { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($passwordPtr) }
    if ($confirmationPtr -ne [IntPtr]::Zero) { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($confirmationPtr) }
    if ($null -ne $payloadBytes) { [Array]::Clear($payloadBytes, 0, $payloadBytes.Length) }
    if ($password) { $password.Dispose() }
    if ($confirmation) { $confirmation.Dispose() }
    if ($child) { $child.Dispose() }
    if ($lease) { $lease.Dispose() }
}

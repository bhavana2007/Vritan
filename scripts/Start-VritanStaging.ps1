param(
    [ValidateSet('Start','Stop','Restart','Status')][string]$Action = 'Start',
    [ValidateSet('Staging','Offline')][string]$Mode = 'Staging',
    [string]$Sandbox = 'E:\Vritan-Manual-Test-20261126-214845',
    [ValidateRange(1024,65535)][int]$BackendPort = 8000,
    [ValidateRange(1024,65535)][int]$FrontendPort = 5173,
    [switch]$Restart
)

$ErrorActionPreference = 'Stop'
if ($Restart) { $Action = 'Restart' }
if ($BackendPort -eq $FrontendPort) { throw 'The frontend and backend ports must differ.' }

$repo = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$root = (Resolve-Path -LiteralPath $Sandbox).Path
$db = Join-Path $root 'test_vritan.db'
$uploadsDir = Join-Path $root 'uploads'

if ((Split-Path $root -Leaf) -notlike 'Vritan-Manual-Test-*' -or
    $root.StartsWith($repo, [StringComparison]::OrdinalIgnoreCase) -or
    ((Get-Item -LiteralPath $root -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) -or
    (Test-Path -LiteralPath (Join-Path $root '.env'))) {
    throw 'Select the isolated manual-test sandbox with no inherited .env.'
}

# Verify permanent VritanMariaDB remains stopped (strict database isolation safeguard)
$mariaSvc = Get-Service -Name 'VritanMariaDB' -ErrorAction SilentlyContinue
if ($mariaSvc -and $mariaSvc.Status -eq 'Running') {
    throw 'Permanent VritanMariaDB service is running. Keep it stopped before starting isolated staging.'
}

if (-not (Test-Path -LiteralPath $db -PathType Leaf)) {
    throw "Isolated staging SQLite database not found at $db. Refusing to create an empty database automatically."
}
$stream = [IO.File]::Open($db, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::ReadWrite)
try {
    $header = New-Object byte[] 16
    if ($stream.Read($header, 0, 16) -ne 16 -or [Text.Encoding]::ASCII.GetString($header) -ne "SQLite format 3$([char]0)") {
        throw 'The selected database is not a valid SQLite database.'
    }
} finally { $stream.Dispose() }

if (-not (Test-Path -LiteralPath $uploadsDir)) {
    New-Item -ItemType Directory -Path $uploadsDir -Force | Out-Null
}

$private = Join-Path $root '.patient-test-private'
if (-not (Test-Path -LiteralPath $private)) {
    New-Item -ItemType Directory -Path $private | Out-Null
    $sid = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    & icacls.exe $private /inheritance:r /grant:r "*$($sid):(OI)(CI)F" | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Could not restrict the private configuration directory.' }
}
if ((Get-Item -LiteralPath $private -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
    throw 'The private test directory must be a normal directory.'
}

$pidFile = Join-Path $private 'processes.json'
$apiScript = Join-Path $PSScriptRoot 'patient-test-api.py'
$webScript = Join-Path $PSScriptRoot 'patient-test-web.mjs'
$python = Join-Path $repo 'backend\venv\Scripts\python.exe'
$compromisedSmtpSha256 = 'a1d301b7e62d791f5dec2c4708f8966f68d21ff4dac8d47b15daa394d23d42f3'

function Assert-PrivateFileAcl([string]$FilePath) {
    if (-not (Test-Path -LiteralPath $FilePath -PathType Leaf) -or
        ((Get-Item -LiteralPath $FilePath -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw "Protected configuration file missing or invalid: $FilePath"
    }
    $credentialReaders = @([Security.Principal.WindowsIdentity]::GetCurrent().User.Value, 'S-1-5-18', 'S-1-5-32-544')
    $unexpectedReaders = @((Get-Acl -LiteralPath $FilePath).Access | Where-Object {
        $_.AccessControlType -eq 'Allow' -and
            $_.IdentityReference.Translate([Security.Principal.SecurityIdentifier]).Value -notin $credentialReaders
    })
    if ($unexpectedReaders.Count) {
        throw "Restrict ACL permissions on $FilePath before using it."
    }
}

function Read-RunMetadata {
    if (-not (Test-Path -LiteralPath $pidFile -PathType Leaf)) { return }
    try { $document = ConvertFrom-Json -InputObject ([IO.File]::ReadAllText($pidFile)) }
    catch { return }
    if ($document -is [PSCustomObject] -and $document.version -eq 2) { $entries = $document.processes }
    else { $entries = $document }
    foreach ($entry in $entries) {
        if ($entry -isnot [PSCustomObject] -or $entry.id -is [array] -or $entry.start -is [array] -or
            $entry.id -is [PSCustomObject] -or $entry.start -is [PSCustomObject]) { continue }
        $processId = 0
        $startTicks = 0L
        if ([int]::TryParse([string]$entry.id, [ref]$processId) -and $processId -gt 0 -and
            [long]::TryParse([string]$entry.start, [ref]$startTicks) -and $startTicks -gt 0) {
            [pscustomobject]@{ id=$processId; start=$startTicks }
        }
    }
}

function Get-ListenerIds([int]$Port) {
    $lines = & netstat.exe -ano -p tcp
    if ($LASTEXITCODE -ne 0) { throw 'Could not inspect TCP listeners.' }
    foreach ($line in $lines) {
        if ($line -match ('^\s*TCP\s+\S+:' + $Port + '\s+\S+\s+LISTENING\s+(\d+)\s*$')) { [int]$Matches[1] }
    }
}

function Get-PortState([int]$Port, [string]$Role, $Records) {
    $ids = @(Get-ListenerIds $Port | Sort-Object -Unique)
    if ($ids.Count -eq 0) { return [pscustomobject]@{ Role=$Role; Port=$Port; Kind='Free' } }
    $foreign = [pscustomobject]@{ Role=$Role; Port=$Port; Kind='Foreign' }
    if ($ids.Count -ne 1) { return $foreign }
    $listenerId = $ids[0]
    $process = Get-Process -Id $listenerId -ErrorAction SilentlyContinue
    $native = Get-CimInstance Win32_Process -Filter "ProcessId=$listenerId" -ErrorAction SilentlyContinue
    if (-not $process -or -not $native) { return $foreign }
    try { $started = $process.StartTime.ToFileTimeUtc() }
    catch { return $foreign }

    $helper = if ($Role -eq 'Backend') { $apiScript } else { $webScript }
    $exe = if ($Role -eq 'Backend') { 'python.exe' } else { 'node.exe' }
    $markerPattern = [regex]::Escape($private) + '\\stop-[a-f0-9]{32}\.flag'
    $commandPattern = '\s+"' + [regex]::Escape($helper) + '"\s+"(' + $markerPattern + ')"\s+' + $Port + '\s*$'
    if ($native.Name -eq $exe -and $native.CommandLine -match $commandPattern) {
        return [pscustomobject]@{ Role=$Role; Port=$Port; Kind='Owned'; Process=$process; Start=$started; Marker=$Matches[1] }
    }

    $matching = @($Records | Where-Object { $_.id -eq $listenerId -and $_.start -eq $started })
    $conflicting = @($Records | Where-Object { $_.id -eq $listenerId -and $_.start -ne $started })
    if ($matching.Count -eq 0 -or $conflicting.Count -gt 0 -or $native.Name -ne $exe) { return $foreign }
    if ($Role -eq 'Backend') {
        $parent = Get-CimInstance Win32_Process -Filter "ProcessId=$($native.ParentProcessId)" -ErrorAction SilentlyContinue
        $legacy = ($parent.ExecutablePath -eq $python -or $native.ExecutablePath -eq $python) -and
            $native.CommandLine -match ('\s-m uvicorn main:app --host 127\.0\.0\.1 --port ' + $Port + ' --no-proxy-headers --no-access-log\s*$')
    } else {
        $legacy = $native.CommandLine -match ('\s"?node_modules[\\/]vite[\\/]bin[\\/]vite\.js"? --host 127\.0\.0\.1 --port ' +
            $Port + ' --strictPort(?: --mode patient-test)?\s*$')
    }
    if ($legacy) { return [pscustomobject]@{ Role=$Role; Port=$Port; Kind='Legacy'; Process=$process; Start=$started } }
    return $foreign
}

function Get-Ports($Records) {
    Get-PortState $BackendPort 'Backend' $Records
    Get-PortState $FrontendPort 'Frontend' $Records
}

function Test-Endpoint([string]$Uri) {
    try { (Invoke-WebRequest -Uri $Uri -UseBasicParsing -TimeoutSec 3).StatusCode -eq 200 }
    catch { $false }
}

function Test-Ready {
    (Test-Endpoint "http://127.0.0.1:$BackendPort/health") -and
        (Test-Endpoint "http://127.0.0.1:$BackendPort/ready") -and
        (Test-Endpoint "http://127.0.0.1:$FrontendPort/login/patient")
}

function Show-CapabilitiesBanner {
    try {
        $capJson = Invoke-RestMethod -Uri "http://127.0.0.1:$BackendPort/public/staging-capabilities" -TimeoutSec 3
        Write-Output '--- Staging Service Availability (No Secrets Exposed) ---'
        Write-Output ("  Database Isolation : SQLite ({0}) | VritanMariaDB Stopped: {1}" -f (Split-Path $db -Leaf), ($(if (-not $mariaSvc -or $mariaSvc.Status -ne 'Running') { 'Yes' } else { 'NO' })))
        Write-Output ("  Firebase Auth      : {0} (project: {1})" -f $capJson.firebase_mode, $(if ($capJson.firebase_project_id) { $capJson.firebase_project_id } else { 'offline' }))
        Write-Output ("  OCR.Space Live     : {0}" -f $(if ($capJson.ocr_configured) { 'Enabled' } else { 'Unavailable' }))
        Write-Output ("  Gemini AI Live     : {0}" -f $(if ($capJson.ai_configured) { 'Enabled' } else { 'Unavailable' }))
        Write-Output ("  Voice Assistant    : {0}" -f $(if ($capJson.voice_configured) { 'Enabled' } else { 'Unavailable' }))
        $emailDesc = if ($capJson.email_configured) { "Enabled ($($capJson.email_transport))" } elseif ($capJson.email_compromised_blocked) { 'Blocked (rotate exposed SMTP password via Set-VritanStagingSmtp.ps1)' } else { 'Not configured (run Set-VritanStagingSmtp.ps1 to enable live SMTP)' }
        Write-Output ("  SMTP Email         : {0}" -f $emailDesc)
        Write-Output ("  Document Policy    : allow_attested_uploads={0}" -f $capJson.document_policy.allow_attested_uploads)
    } catch {
        Write-Output 'Staging capability endpoint unreachable or running in offline mode.'
    }
}

function Stop-OwnedPorts($States) {
    foreach ($state in $States | Where-Object { $_.Kind -eq 'Owned' }) {
        [IO.File]::WriteAllText($state.Marker, '')
    }
    foreach ($state in $States | Where-Object { $_.Kind -eq 'Legacy' }) {
        $record = [pscustomobject]@{id=$state.Process.Id; start=$state.Start}
        $confirmed = Get-PortState $state.Port $state.Role @($record)
        if ($confirmed.Kind -ne 'Legacy') { throw "Port $($state.Port) changed ownership. No termination was attempted." }
        Stop-Process -InputObject $confirmed.Process
    }
    foreach ($state in $States | Where-Object { $_.Kind -in 'Owned','Legacy' }) {
        if (-not $state.Process.WaitForExit(15000)) { throw "The isolated $($state.Role) did not exit within 15 seconds." }
    }
}

function New-LocalConfiguration {
    $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
    try {
        $bytes = New-Object byte[] 48
        $rng.GetBytes($bytes)
        $sessionKey = [Convert]::ToBase64String($bytes)
        $rng.GetBytes($bytes)
        $offlineKey = [Convert]::ToBase64String($bytes)
        $digits = New-Object byte[] 4
        do {
            $rng.GetBytes($digits)
            $number = [BitConverter]::ToUInt32($digits, 0)
        } while ($number -ge 4294800000)
        @{ sessionKey=$sessionKey; offlineKey=$offlineKey; offlineCode=(100000 + ($number % 900000)).ToString() }
    } finally { $rng.Dispose() }
}

function Start-TestWorker($Executable, $Helper, $WorkingDirectory, $Port, $LogPrefix, $Marker) {
    $options = @{
        FilePath=$Executable; ArgumentList=('"{0}" "{1}" {2}' -f $Helper, $Marker, $Port)
        WorkingDirectory=$WorkingDirectory; WindowStyle='Hidden'
        RedirectStandardError=(Join-Path $private "$LogPrefix.err.log")
        RedirectStandardOutput=(Join-Path $private "$LogPrefix.out.log")
    }
    Start-Process @options
}

try {
    $lock = [IO.File]::Open((Join-Path $private 'launcher.lock'), [IO.FileMode]::OpenOrCreate,
        [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
} catch [IO.IOException] { throw 'Another isolated launcher action is in progress.' }

try {
    $records = @(Read-RunMetadata)
    $states = @(Get-Ports $records)
    if ($Action -eq 'Status') {
        $states | Select-Object Role,Port,Kind | Format-Table -AutoSize
        if (@($states | Where-Object { $_.Kind -in 'Owned','Legacy' }).Count -eq 2) {
            Write-Output "Frontend and backend health checks passed: $(Test-Ready)"
            Show-CapabilitiesBanner
        }
        return
    }
    $foreign = @($states | Where-Object { $_.Kind -eq 'Foreign' })
    if ($foreign.Count -gt 0 -and $Action -ne 'Stop') {
        throw "Unverified listeners on ports $($foreign.Port -join ', '). They were left running."
    }
    if ($Action -eq 'Stop') {
        Stop-OwnedPorts $states
        foreach ($state in $foreign) { Write-Warning "Unverified listener on port $($state.Port) was left running." }
        Write-Output 'VRITAN staging services stopped.'
        return
    }
    if ($Action -eq 'Start' -and @($states | Where-Object { $_.Kind -in 'Owned','Legacy' }).Count -eq 2) {
        if (-not (Test-Ready)) { throw 'The staging app owns both ports but failed health checks. Use -Action Restart to reload it.' }
        Write-Output "VRITAN Staging is already running at http://127.0.0.1:$FrontendPort (API http://127.0.0.1:$BackendPort)."
        Show-CapabilitiesBanner
        return
    }

    $secretFile = Join-Path $private 'local.json'
    if (-not (Test-Path -LiteralPath $secretFile)) {
        New-LocalConfiguration | ConvertTo-Json | Set-Content -LiteralPath $secretFile -Encoding UTF8
    }
    $local = ConvertFrom-Json -InputObject ([IO.File]::ReadAllText($secretFile))
    if ($local.sessionKey -isnot [string] -or $local.sessionKey.Length -lt 32) {
        throw 'The existing private local configuration is invalid.'
    }

    # Clear inherited ambient variables before setting explicit staging environment
    Get-ChildItem Env: | Where-Object { $_.Name -match '^(?:DB_|DATABASE_URL$|FIREBASE_|GOOGLE_|VITE_|SMTP_|MAILTRAP_|FROM_EMAIL$|GEMINI_|OCR_|RAILWAY_|S3_|VRITAN_|DEV_MODE$|ENABLE_|STAGING_)' } |
        ForEach-Object { Remove-Item -LiteralPath "Env:$($_.Name)" }

    $env:APP_ENV = 'test'
    $env:VRITAN_MANUAL_SQLITE = $db
    $env:VRITAN_PRESERVE_MANUAL_SQLITE = '1'
    $env:VRITAN_UPLOAD_ROOT = $uploadsDir
    $env:MEDILOCKER_JWT_SECRET = $local.sessionKey
    $env:FRONTEND_URL = "http://127.0.0.1:$FrontendPort"
    $env:VITE_API_URL = "http://127.0.0.1:$BackendPort"

    if ($Mode -eq 'Offline') {
        $env:VRITAN_PATIENT_AUTH_MODE = 'offline'
        $env:VRITAN_OFFLINE_PATIENT_KEY = $local.offlineKey
        $env:VRITAN_OFFLINE_PATIENT_CODE = $local.offlineCode
        $env:VITE_FIREBASE_PROJECT_ID = 'offline'
        $env:VRITAN_FULL_STAGING = '0'
    } else {
        $env:VRITAN_FULL_STAGING = '1'
        $env:VRITAN_PATIENT_AUTH_MODE = 'firebase'

        # 1. Firebase vritan-staging
        $webConfig = Join-Path $private 'firebase-test.json'
        $credential = Join-Path $private 'firebase-admin-test.json'
        if (-not (Test-Path -LiteralPath $webConfig) -or -not (Test-Path -LiteralPath $credential)) {
            throw 'Add firebase-test.json and firebase-admin-test.json for vritan-staging to the private test directory.'
        }
        $online = Get-Content -LiteralPath $webConfig -Raw | ConvertFrom-Json
        $account = Get-Content -LiteralPath $credential -Raw | ConvertFrom-Json
        if (-not $online.projectId -or -not $online.authDomain -or -not $online.apiKey -or -not $online.appId -or
            $online.projectId -ne $account.project_id -or $account.type -ne 'service_account' -or -not $account.private_key) {
            throw 'Invalid Firebase staging Admin or Web configuration.'
        }
        $env:FIREBASE_SERVICE_ACCOUNT_PATH = $credential
        $env:FIREBASE_PROJECT_ID = $online.projectId
        $env:VRITAN_FIREBASE_TEST_ONLY = '1'
        if ($online.testPhones) { $env:FIREBASE_TEST_PHONE_NUMBERS = ($online.testPhones -join ',') }
        $env:VITE_FIREBASE_API_KEY = $online.apiKey
        $env:VITE_FIREBASE_AUTH_DOMAIN = $online.authDomain
        $env:VITE_FIREBASE_PROJECT_ID = $online.projectId
        $env:VITE_FIREBASE_APP_ID = $online.appId

        # 2. OCR.Space & Gemini Live Providers
        $providerFile = Join-Path $private 'providers-test.json'
        Assert-PrivateFileAcl $providerFile
        $providers = ConvertFrom-Json -InputObject ([IO.File]::ReadAllText($providerFile))
        $env:VRITAN_SYNTHETIC_PROVIDERS = '1'
        $env:STAGING_ENABLE_AI_OCR = '1'
        if ($providers.documentSha256) {
            $env:VRITAN_SYNTHETIC_DOCUMENT_SHA256 = ($providers.documentSha256 -join ',')
        }
        if ($providers.geminiApiKey) { $env:GEMINI_API_KEY = $providers.geminiApiKey }
        if ($providers.geminiModel) { $env:GEMINI_MODEL = $providers.geminiModel }
        if ($providers.ocrSpaceApiKey) { $env:OCR_SPACE_API_KEY = $providers.ocrSpaceApiKey }

        # 3. Protected Rotated SMTP Credentials (never reuse historically exposed credentials)
        $smtpFile = Join-Path $private 'smtp-test.json'
        if (Test-Path -LiteralPath $smtpFile -PathType Leaf) {
            Assert-PrivateFileAcl $smtpFile
            $smtpCfg = ConvertFrom-Json -InputObject ([IO.File]::ReadAllText($smtpFile))
            $smtpPassword = $smtpCfg.smtpPassword
            if ($smtpCfg.smtpPasswordProtected) {
                $smtpSecure = ConvertTo-SecureString -String $smtpCfg.smtpPasswordProtected
                $smtpPassword = [Net.NetworkCredential]::new('', $smtpSecure).Password
            }
            if ($smtpCfg.smtpHost -eq 'smtp.gmail.com') { $smtpPassword = $smtpPassword -replace '\s', '' }
            if ($smtpPassword) {
                $sha256 = [Security.Cryptography.SHA256]::Create()
                try {
                    $digestBytes = $sha256.ComputeHash([Text.Encoding]::UTF8.GetBytes([string]$smtpPassword))
                    $digestHex = ([BitConverter]::ToString($digestBytes)).Replace('-', '').ToLowerInvariant()
                } finally { $sha256.Dispose() }
                if ($digestHex -eq $compromisedSmtpSha256) {
                    throw 'Refused to load historically exposed SMTP password from smtp-test.json. Run Set-VritanStagingSmtp.ps1 with a new credential.'
                }
            }
            if ($smtpCfg.smtpHost) { $env:SMTP_HOST = $smtpCfg.smtpHost }
            if ($smtpCfg.smtpPort) { $env:SMTP_PORT = [string]$smtpCfg.smtpPort }
            if ($smtpCfg.smtpUsername) {
                $env:SMTP_USERNAME = $smtpCfg.smtpUsername
                $env:SMTP_EMAIL = $smtpCfg.smtpUsername
            }
            if ($smtpPassword) { $env:SMTP_PASSWORD = $smtpPassword }
            $smtpPassword = $null
            if ($smtpCfg.fromEmail) { $env:FROM_EMAIL = $smtpCfg.fromEmail }
            if ($smtpCfg.adminEmail) { $env:ADMIN_EMAIL = $smtpCfg.adminEmail }
            if ($smtpCfg.allowedRecipients) {
                $env:STAGING_ALLOWED_EMAIL_RECIPIENTS = ($smtpCfg.allowedRecipients -join ',')
            }
        }
    }

    if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw 'Backend Python virtual environment is unavailable.' }
    & $python (Join-Path $repo 'backend\migrate_manual_identity.py') --sqlite $db --require-complete | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Complete the approved SQLite account-identity migration before starting staging.' }
    $node = (Get-Command node.exe -ErrorAction Stop).Source
    if (-not (Test-Path -LiteralPath (Join-Path $repo 'frontend\node_modules\vite\dist\node\index.js'))) {
        throw 'Frontend Vite dependencies are unavailable.'
    }

    Stop-OwnedPorts $states
    if (@(Get-Ports @() | Where-Object { $_.Kind -ne 'Free' }).Count -gt 0) {
        throw 'A requested port remains occupied. No unrelated process was stopped.'
    }

    # Copy application code into isolated sandbox while preserving test_vritan.db, uploads, and .patient-test-private
    $backend = Join-Path $repo 'backend'
    Get-ChildItem -LiteralPath $backend -Filter '*.py' -File | Where-Object { $_.Name -notlike 'test_*' } | Copy-Item -Destination $root -Force
    foreach ($directory in @('dependencies','repositories','routers','schemas','services','utils')) {
        Get-ChildItem -LiteralPath (Join-Path $backend $directory) -Filter '*.py' -File -Recurse | ForEach-Object {
            $relative = $_.FullName.Substring($backend.Length + 1)
            if ($relative -notmatch '(?:^|\\)(?:tests|__pycache__)(?:\\|$)') {
                $destination = Join-Path $root $relative
                New-Item -ItemType Directory -Path (Split-Path $destination -Parent) -Force | Out-Null
                Copy-Item -LiteralPath $_.FullName -Destination $destination -Force
            }
        }
    }

    $run = [Guid]::NewGuid().ToString('n')
    $marker = Join-Path $private "stop-$run.flag"
    try {
        Start-TestWorker $python $apiScript $root $BackendPort "$run-api" $marker
        Start-TestWorker $node $webScript (Join-Path $repo 'frontend') $FrontendPort "$run-web" $marker
        $deadline = [DateTime]::UtcNow.AddSeconds(55)
        $ready = $false
        do {
            $launched = @(Get-Ports @())
            if (@($launched | Where-Object { $_.Kind -ne 'Free' -and ($_.Kind -ne 'Owned' -or $_.Marker -ne $marker) }).Count -gt 0) {
                throw 'A requested port was claimed by an unverified process.'
            }
            if (@($launched | Where-Object { $_.Kind -eq 'Owned' }).Count -eq 2) { $ready = Test-Ready }
            if (-not $ready) { Start-Sleep -Milliseconds 250 }
        } while (-not $ready -and [DateTime]::UtcNow -lt $deadline)
        if (-not $ready) { throw 'The isolated staging app did not become ready. Check private startup logs.' }

        $newMetadata = @{
            version=2; mode=$Mode; processes=@($launched | ForEach-Object {
                @{ id=$_.Process.Id; start=$_.Start.ToString([Globalization.CultureInfo]::InvariantCulture); port=$_.Port; role=$_.Role }
            })
        }
        $temporary = Join-Path $private "$run-processes.tmp"
        ConvertTo-Json -InputObject $newMetadata -Depth 4 | Set-Content -LiteralPath $temporary -Encoding UTF8
        Move-Item -LiteralPath $temporary -Destination $pidFile -Force

        Write-Output "VRITAN Full-Featured Staging ($Mode mode) started cleanly!"
        Write-Output "  Frontend : http://127.0.0.1:$FrontendPort"
        Write-Output "  Backend  : http://127.0.0.1:$BackendPort"
        Show-CapabilitiesBanner
    } catch {
        [IO.File]::WriteAllText($marker, '')
        throw
    }
} finally { $lock.Dispose() }

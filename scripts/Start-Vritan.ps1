[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$repo = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$backend = Join-Path $repo 'backend'
$frontend = Join-Path $repo 'frontend'
$python = Join-Path $backend 'venv\Scripts\python.exe'
$vite = Join-Path $frontend 'node_modules\vite\bin\vite.js'
$node = (Get-Command node.exe -ErrorAction Stop).Source
$private = Join-Path $repo '.codex-runtime\vritan-local-db'
$winps = Join-Path $env:WINDIR 'System32\WindowsPowerShell\v1.0\powershell.exe'

if (!(Test-Path -LiteralPath $python -PathType Leaf)) { throw 'Backend virtual environment is missing.' }
if (!(Test-Path -LiteralPath $vite -PathType Leaf)) { throw 'Frontend dependencies are missing.' }
if (!(Test-Path -LiteralPath $private -PathType Container)) { throw 'The private local database directory is missing.' }

function Assert-PortAvailable([int]$Port) {
    $listener = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback, $Port)
    try { $listener.Start() } catch { throw "Local port $Port is already in use." } finally { $listener.Stop() }
}

function Wait-ForHttp([string]$Url, [Diagnostics.Process]$Process, [string]$Label) {
    Add-Type -AssemblyName System.Net.Http
    $handler = [Net.Http.HttpClientHandler]::new()
    $handler.UseProxy = $false
    $client = [Net.Http.HttpClient]::new($handler)
    $client.Timeout = [TimeSpan]::FromSeconds(3)
    $deadline = [DateTime]::UtcNow.AddSeconds(75)
    try {
        do {
            if ($Process.HasExited) { throw "$Label exited during startup." }
            try {
                $result = $client.GetAsync($Url).GetAwaiter().GetResult()
                try {
                    if ([int]$result.StatusCode -eq 200) { return }
                } finally { $result.Dispose() }
            } catch {
                Write-Verbose "$Label has not answered the loopback readiness probe yet."
            }
            Start-Sleep -Milliseconds 400
        } while ([DateTime]::UtcNow -lt $deadline)
        throw "$Label did not become ready at $Url."
    } finally { $client.Dispose() }
}

Assert-PortAvailable 8000
Assert-PortAvailable 5173
$service = Get-Service -Name VritanMariaDB
if ($service.Status -eq 'Stopped') {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $operator = [Security.Principal.WindowsPrincipal]::new($identity)
    if ($operator.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        Start-Service -Name VritanMariaDB
    } else {
        $activation = Start-Process -FilePath $winps -Verb RunAs -WindowStyle Hidden -Wait -PassThru `
            -ArgumentList @('-NoProfile', '-NonInteractive', '-Command', 'Start-Service -Name VritanMariaDB -ErrorAction Stop')
        if ($activation.ExitCode) { throw 'Windows could not start VritanMariaDB.' }
    }
}
$service.WaitForStatus('Running', [TimeSpan]::FromSeconds(25))

$environment = @{ APP_ENV = 'local'; FRONTEND_URL = 'http://127.0.0.1:5173'; VITE_API_URL = 'http://127.0.0.1:8000' }
$previous = @{}
foreach ($key in $environment.Keys) {
    $previous[$key] = [Environment]::GetEnvironmentVariable($key, 'Process')
    [Environment]::SetEnvironmentVariable($key, $environment[$key], 'Process')
}

$stamp = [DateTime]::UtcNow.ToString('yyyyMMddTHHmmssZ')
$logs = Join-Path $private ('launch-' + $stamp + '-' + [Guid]::NewGuid().ToString('N').Substring(0, 8))
$null = New-Item -ItemType Directory -Path $logs
$api = $null
$web = $null
try {
    Push-Location -LiteralPath $backend
    try {
        @'
import os
from pathlib import Path

from dotenv import dotenv_values
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

try:
    config = dotenv_values(Path('.env'))
    keys = ('DB_HOST', 'DB_PORT', 'DB_USER', 'DB_PASSWORD', 'DB_NAME')
    if config.get('DATABASE_URL') or os.environ.get('DATABASE_URL') or any(os.environ.get(k) for k in keys):
        raise RuntimeError('A database environment override is set')
    if (config['DB_HOST'], config['DB_PORT'], config['DB_USER'], config['DB_NAME']) != ('127.0.0.1', '3316', 'vritan_app', 'medilocker'):
        raise RuntimeError('The backend environment does not point at the dedicated database')
    url = URL.create('mysql+pymysql', username='vritan_app', password=config['DB_PASSWORD'], host='127.0.0.1', port=3316, database='medilocker')
    engine = create_engine(url, connect_args={'connect_timeout': 5})
    with engine.connect() as db:
        identity = db.execute(text('SELECT DATABASE(), CURRENT_USER(), @@port, @@datadir, @@bind_address')).one()
        name, account, port, data, bind = identity
        if (name, account, port, bind) != ('medilocker', 'vritan_app@127.0.0.1', 3316, '127.0.0.1') or Path(data).resolve() != Path(r'D:\VritanMariaDB\data'):
            raise RuntimeError('The connected database identity does not match the local service')
except Exception as error:
    print('Dedicated database readiness failed (' + type(error).__name__ + ').')
    raise SystemExit(1)
print('Dedicated database SQLAlchemy readiness passed.')
'@ | & $python -
        if ($LASTEXITCODE) { throw 'The dedicated database did not pass SQLAlchemy readiness.' }
    } finally { Pop-Location }

    $api = Start-Process -FilePath $python -WorkingDirectory $backend -WindowStyle Hidden -PassThru `
        -ArgumentList @('-u', '-m', 'uvicorn', 'main:app', '--host', '127.0.0.1', '--port', '8000', '--no-access-log') `
        -RedirectStandardOutput (Join-Path $logs 'backend.out.log') -RedirectStandardError (Join-Path $logs 'backend.err.log')
    Wait-ForHttp 'http://127.0.0.1:8000/ready' $api 'FastAPI'
    $web = Start-Process -FilePath $node -WorkingDirectory $frontend -WindowStyle Hidden -PassThru `
        -ArgumentList @('node_modules/vite/bin/vite.js', '--host', '127.0.0.1', '--port', '5173', '--strictPort') `
        -RedirectStandardOutput (Join-Path $logs 'frontend.out.log') -RedirectStandardError (Join-Path $logs 'frontend.err.log')
    Wait-ForHttp 'http://127.0.0.1:5173/' $web 'React frontend'
    Write-Output ([pscustomobject]@{ BackendProcess = $api.Id; FrontendProcess = $web.Id; Web = 'http://127.0.0.1:5173'; Logs = $logs })
} catch {
    foreach ($child in @($web, $api)) {
        if ($null -ne $child -and !$child.HasExited) { $child.Kill() }
    }
    throw "$($_.Exception.Message) Startup evidence is in $logs."
} finally {
    foreach ($key in $previous.Keys) { [Environment]::SetEnvironmentVariable($key, $previous[$key], 'Process') }
}

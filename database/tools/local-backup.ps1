[CmdletBinding()]
param(
    [string]$InstanceRoot = 'D:\VritanMariaDB',
    [string]$BinaryDirectory = 'D:\VritanMariaDB\mariadb-11.4.14-winx64\bin',
    [int]$Port = 3316
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
Add-Type -AssemblyName System.Security

$control = Join-Path $InstanceRoot 'backup-control'
$destination = Join-Path $InstanceRoot 'backups'
$eventLog = Join-Path $destination 'backup-events.log'
$stamp = [DateTime]::UtcNow.ToString('yyyyMMddTHHmmssZ')
$id = "medilocker-$stamp-$([Guid]::NewGuid().ToString('N').Substring(0,12))"
$work = Join-Path $destination ("pending-$id")
$credentialFile = Join-Path $work 'client.ini'
$encryptedFile = Join-Path $work "$id.sql.gz.cms"
$manifestFile = Join-Path $work "$id.sha256"
$gzipFile = Join-Path $work 'dump.sql.gz'
$phase = 'initialization'

try {
    $null = New-Item -ItemType Directory -Path $work
    $protected = [IO.File]::ReadAllBytes((Join-Path $control 'backup-password.dpapi'))
    $key = [Security.Cryptography.ProtectedData]::Unprotect($protected, $null, 'LocalMachine')
    $password = [Text.Encoding]::UTF8.GetString($key)
    [Array]::Clear($key, 0, $key.Length)
    [IO.File]::WriteAllLines($credentialFile, @('[client]', 'protocol=tcp', 'host=127.0.0.1',
        "port=$Port", 'user=vritan_backup', "password=$password"), [Text.Encoding]::ASCII)
    $password = $null

    $phase = 'logical export'
    $info = [Diagnostics.ProcessStartInfo]::new()
    $info.FileName = Join-Path $BinaryDirectory 'mariadb-dump.exe'
    $info.Arguments = '--defaults-file="' + $credentialFile + '" --single-transaction --quick --hex-blob ' +
        '--order-by-primary --no-tablespaces --skip-lock-tables --skip-triggers --skip-comments medilocker'
    $info.UseShellExecute = $false
    $info.CreateNoWindow = $true
    $info.RedirectStandardOutput = $true
    $info.RedirectStandardError = $true
    $process = [Diagnostics.Process]::Start($info)
    $stderr = $process.StandardError.ReadToEndAsync()
    $output = [IO.File]::Open($gzipFile, [IO.FileMode]::CreateNew)
    $gzip = [IO.Compression.GZipStream]::new($output, [IO.Compression.CompressionLevel]::Optimal)
    try {
        $process.StandardOutput.BaseStream.CopyTo($gzip)
        $process.WaitForExit()
        $null = $stderr.Result
        if ($process.ExitCode -ne 0) { throw 'MariaDB export failed' }
    } finally {
        $gzip.Dispose()
        $output.Dispose()
        if (!$process.HasExited) { $process.Kill() }
        $process.Dispose()
    }
    [IO.File]::Delete($credentialFile)

    $phase = 'encryption and checksum'
    $certificate = [Security.Cryptography.X509Certificates.X509Certificate2]::new((Join-Path $control 'backup-recipient.cer'))
    $content = [Security.Cryptography.Pkcs.ContentInfo]::new([IO.File]::ReadAllBytes($gzipFile))
    $algorithm = [Security.Cryptography.Pkcs.AlgorithmIdentifier]::new([Security.Cryptography.Oid]::new('2.16.840.1.101.3.4.1.42'))
    $envelope = [Security.Cryptography.Pkcs.EnvelopedCms]::new($content, $algorithm)
    $envelope.Encrypt([Security.Cryptography.Pkcs.CmsRecipient]::new($certificate))
    [IO.File]::WriteAllBytes($encryptedFile, $envelope.Encode())
    $hash = (Get-FileHash -LiteralPath $encryptedFile -Algorithm SHA256).Hash.ToLowerInvariant()
    [IO.File]::WriteAllText($manifestFile, "$hash  $id.sql.gz.cms" + [Environment]::NewLine, [Text.Encoding]::ASCII)
    [IO.File]::Move($encryptedFile, (Join-Path $destination "$id.sql.gz.cms"))
    [IO.File]::Move($manifestFile, (Join-Path $destination "$id.sha256"))
    Add-Content -LiteralPath $eventLog -Value "$stamp OK $id"
} catch {
    Add-Content -LiteralPath $eventLog -Value "$stamp FAILED $id during $phase ($($_.Exception.GetType().Name))"
    throw "VRITAN backup failed during $phase. See the backup status log."
} finally {
    foreach ($file in @($credentialFile, $gzipFile, $encryptedFile, $manifestFile)) {
        if ([IO.File]::Exists($file)) { [IO.File]::Delete($file) }
    }
    if ([IO.Directory]::Exists($work)) { [IO.Directory]::Delete($work) }
}

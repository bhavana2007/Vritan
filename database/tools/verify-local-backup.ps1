$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
Add-Type -AssemblyName System.Security

$private = 'D:\Vritan\.codex-runtime\vritan-local-db'
$backups = 'D:\VritanMariaDB\backups'
$binaries = 'D:\VritanMariaDB\mariadb-11.4.14-winx64\bin'
$python = 'D:\Vritan\.codex-runtime\backend-py312\Scripts\python.exe'
$stamp = [DateTime]::UtcNow.ToString('o')
$log = Join-Path $private 'periodic-restore.log'
$dump = Join-Path $private ("decrypted-restore-$([Guid]::NewGuid().ToString('N')).sql")

try {
    $backup = Get-ChildItem -LiteralPath $backups -Filter '*.sql.gz.cms' -File |
        Sort-Object Name -Descending | Select-Object -First 1
    if (!$backup) { throw 'No local backup exists' }
    $manifest = $backup.FullName.Replace('.sql.gz.cms', '.sha256')
    $expected = (Get-Content -LiteralPath $manifest -Raw).Trim().Split(' ', [StringSplitOptions]::RemoveEmptyEntries)
    if ($expected.Count -ne 2 -or $expected[1] -ne $backup.Name -or
        (Get-FileHash -LiteralPath $backup.FullName -Algorithm SHA256).Hash -ne $expected[0]) {
        throw 'Encrypted backup checksum validation failed'
    }
    $thumbprint = (Get-Content -LiteralPath (Join-Path $private 'backup-certificate-thumbprint.txt') -Raw).Trim()
    $certificate = Get-Item -LiteralPath "Cert:\CurrentUser\My\$thumbprint"
    $envelope = [Security.Cryptography.Pkcs.EnvelopedCms]::new()
    $envelope.Decode([IO.File]::ReadAllBytes($backup.FullName))
    if ($envelope.ContentEncryptionAlgorithm.Oid.Value -ne '2.16.840.1.101.3.4.1.42') { throw 'Unexpected backup cipher' }
    $envelope.Decrypt([Security.Cryptography.X509Certificates.X509Certificate2Collection]::new($certificate))
    $stream = [IO.MemoryStream]::new($envelope.ContentInfo.Content)
    $gzip = [IO.Compression.GZipStream]::new($stream, [IO.Compression.CompressionMode]::Decompress)
    $output = [IO.File]::Open($dump, [IO.FileMode]::CreateNew)
    try { $gzip.CopyTo($output) } finally { $output.Dispose(); $gzip.Dispose(); $stream.Dispose() }

    $verifier = Join-Path $PSScriptRoot 'verify-local-backup.py'
    $result = & $python $verifier $dump --private $private --bin $binaries
    if ($LASTEXITCODE) { throw 'Isolated MariaDB restore failed' }
    Add-Content -LiteralPath $log -Value "$stamp OK $($backup.Name) $result"
    Write-Output $result
} catch {
    Add-Content -LiteralPath $log -Value "$stamp FAILED ($($_.Exception.GetType().Name))"
    throw 'VRITAN restore verification failed. See the private verification log.'
} finally {
    if ([IO.File]::Exists($dump)) { [IO.File]::Delete($dump) }
}

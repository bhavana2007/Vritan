param(
    [string]$Sandbox = 'E:\Vritan-Manual-Test-20261126-214845',
    [ValidatePattern('^[a-z0-9][a-z0-9-]{1,27}$')][string]$Dataset = 'india-demo'
)

$ErrorActionPreference = 'Stop'
$manifest = Join-Path $Sandbox ".patient-test-private\synthetic-$Dataset.dpapi"
if (-not (Test-Path -LiteralPath $manifest -PathType Leaf)) {
    throw 'The credential manifest for the selected dataset was not found.'
}

Add-Type -AssemblyName System.Security
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

$bytes = [Convert]::FromBase64String([IO.File]::ReadAllText($manifest))
$clear = [Security.Cryptography.ProtectedData]::Unprotect($bytes, $null, [Security.Cryptography.DataProtectionScope]::CurrentUser)
try {
    $accounts = [Text.Encoding]::UTF8.GetString($clear) | ConvertFrom-Json
    $form = New-Object Windows.Forms.Form
    $form.Text = 'VRITAN synthetic demonstration credentials'
    $form.ClientSize = New-Object Drawing.Size(780, 340)
    $form.StartPosition = 'CenterScreen'
    $table = New-Object Windows.Forms.DataGridView
    $table.Dock = 'Fill'
    $table.ReadOnly = $true
    $table.AllowUserToAddRows = $false
    $table.RowHeadersVisible = $false
    $table.ClipboardCopyMode = 'EnableWithoutHeaderText'
    $table.AutoSizeColumnsMode = 'Fill'
    [void]$table.Columns.Add('role', 'Role')
    [void]$table.Columns.Add('email', 'Synthetic email')
    [void]$table.Columns.Add('password', 'Password')
    foreach ($entry in $accounts.PSObject.Properties) {
        [void]$table.Rows.Add([object[]]@($entry.Name, $entry.Value.email, $entry.Value.password))
    }
    $form.Controls.Add($table)
    try { [void]$form.ShowDialog() } finally { $form.Dispose() }
} finally {
    [Array]::Clear($clear, 0, $clear.Length)
}

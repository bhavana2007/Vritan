[CmdletBinding()]
param([switch]$ValidateVault)

$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Security

$repo = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$vault = Join-Path $repo '.codex-runtime\vritan-local-db\phase73\admin-login.dpapi'
$clear = [Security.Cryptography.ProtectedData]::Unprotect([IO.File]::ReadAllBytes($vault), $null, 'CurrentUser')
try { $accounts = ConvertFrom-Json -InputObject ([Text.Encoding]::UTF8.GetString($clear)) }
finally { [Array]::Clear($clear, 0, $clear.Length) }

if ($accounts.Count -ne 2 -or @($accounts | Where-Object { !$_.email -or !$_.password }).Count) {
    throw 'The local administrator vault does not contain both expected credentials.'
}
if ($ValidateVault) {
    Write-Output 'Both local credentials are accessible to this Windows user.'
    return
}

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

$form = [Windows.Forms.Form]::new()
$form.Text = 'VRITAN local administrator credentials'
$form.StartPosition = 'CenterScreen'
$form.ClientSize = [Drawing.Size]::new(485, 150)
$form.FormBorderStyle = 'FixedDialog'
$form.MaximizeBox = $false
$selector = [Windows.Forms.ComboBox]::new()
$selector.DropDownStyle = 'DropDownList'
$selector.Location = [Drawing.Point]::new(16, 16)
$selector.Width = 452
foreach ($account in $accounts) { $null = $selector.Items.Add($account.email) }
$password = [Windows.Forms.TextBox]::new()
$password.Location = [Drawing.Point]::new(16, 52)
$password.Width = 452
$password.UseSystemPasswordChar = $true
$password.ReadOnly = $true
$reveal = [Windows.Forms.CheckBox]::new()
$reveal.Location = [Drawing.Point]::new(16, 84)
$reveal.Width = 200
$reveal.Text = 'Show password'
$close = [Windows.Forms.Button]::new()
$close.Location = [Drawing.Point]::new(392, 108)
$close.Text = 'Close'
$close.DialogResult = 'OK'
$selector.add_SelectedIndexChanged({
    $reveal.Checked = $false
    $password.Text = $accounts[$selector.SelectedIndex].password
})
$reveal.add_CheckedChanged({ $password.UseSystemPasswordChar = !$reveal.Checked })
$selector.SelectedIndex = 0
$form.Controls.AddRange(@($selector, $password, $reveal, $close))
$form.CancelButton = $close
try { $null = $form.ShowDialog() } finally { $password.Clear(); $form.Dispose() }

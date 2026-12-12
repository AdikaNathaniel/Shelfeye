# Run from an administrator Windows PowerShell prompt.
[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$service = 'ShelfEyeFirewall'
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = [Security.Principal.WindowsPrincipal]::new($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Open Windows PowerShell as administrator before uninstalling the ShelfEye firewall service.'
}

$installed = Get-Service -Name $service -ErrorAction SilentlyContinue
if ($installed) {
    Stop-Service -Name $service
    $installed.WaitForStatus('Stopped', [TimeSpan]::FromSeconds(15))
    & "$env:SystemRoot\System32\sc.exe" delete $service
    if ($LASTEXITCODE -ne 0) { throw 'Windows did not unregister the service.' }
    $installed.Dispose()
}

$root = Join-Path ([Environment]::GetFolderPath('ProgramFiles')) 'ShelfEyeFirewall'
if (Test-Path -LiteralPath $root -PathType Container) {
    if ((Get-Item -LiteralPath $root -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw 'The installation directory is a reparse point. Review it before removing any files.'
    }
    foreach ($name in @('config.json', 'ShelfEyeFirewallAgent.exe')) {
        $path = Join-Path $root $name
        if (Test-Path -LiteralPath $path -PathType Leaf) { Remove-Item -LiteralPath $path -Force }
    }
    if (-not (Get-ChildItem -LiteralPath $root -Force)) { Remove-Item -LiteralPath $root }
}
Write-Host 'ShelfEye firewall service removed. Windows released its dynamic firewall rule when it stopped.'

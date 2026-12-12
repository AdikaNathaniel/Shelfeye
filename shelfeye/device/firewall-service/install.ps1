# Run from the extracted package with Windows PowerShell 5.1.
[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$service = 'ShelfEyeFirewall'
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = [Security.Principal.WindowsPrincipal]::new($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Host 'Windows will ask for administrator approval to install the ShelfEye firewall service.'
    $argsForAdmin = '-NoProfile -File "{0}"' -f $PSCommandPath
    $process = Start-Process -FilePath (Join-Path $PSHOME 'powershell.exe') `
        -Verb RunAs -ArgumentList $argsForAdmin -PassThru -Wait
    exit $process.ExitCode
}

if (Get-Service -Name $service -ErrorAction SilentlyContinue) {
    throw 'ShelfEyeFirewall is already installed. Uninstall it before replacing its key or configuration.'
}

$source = Join-Path $PSScriptRoot 'ShelfEyeFirewallAgent.exe'
if (-not (Test-Path -LiteralPath $source -PathType Leaf)) {
    throw 'Extract the full ShelfEye firewall package before running this installer.'
}

function Read-Setting($Prompt, $Default) {
    $value = (Read-Host "$Prompt [$Default]").Trim()
    if ($value) { return $value }
    return $Default
}

Write-Host 'This service applies a scoped rule only for the approved camera on this PC hotspot.'
$serverUrl = Read-Setting 'ShelfEye HTTPS backend URL' 'https://shelfeye-server.onrender.com'
$nodeId = Read-Setting 'ShelfEye camera ID' 'shelf-13'
$gatewayIP = Read-Setting 'Windows hotspot gateway IPv4 address' '192.168.137.1'
$cameraIP = (Read-Host 'Camera IPv4 address on the Windows hotspot').Trim()
$cameraMAC = (Read-Host 'Approved camera MAC address').Trim().Replace('-', ':').ToUpperInvariant()
if ($cameraMAC -notmatch '^[0-9A-F]{2}(:[0-9A-F]{2}){5}$') { throw 'Enter a six-byte camera MAC address.' }
if ($cameraIP -notmatch '^\d{1,3}(\.\d{1,3}){3}$' -or $gatewayIP -notmatch '^\d{1,3}(\.\d{1,3}){3}$') {
    throw 'Enter numeric IPv4 addresses for the camera and hotspot.'
}

$interfaces = @(Get-NetIPAddress -AddressFamily IPv4 -IPAddress $gatewayIP)
if ($interfaces.Count -ne 1) { throw 'The hotspot gateway address must belong to exactly one Windows interface.' }
$adapter = Get-NetAdapter -IncludeHidden -InterfaceIndex $interfaces[0].InterfaceIndex
if ($adapter.InterfaceDescription -notlike '*Wi-Fi Direct*' -or $adapter.Status -ne 'Up') {
    throw 'Turn on Windows Mobile Hotspot and enter the active Wi-Fi Direct adapter address.'
}
$neighbor = Get-NetNeighbor -AddressFamily IPv4 -InterfaceIndex $adapter.ifIndex -IPAddress $cameraIP
if (($neighbor.LinkLayerAddress -replace '-', ':') -ne $cameraMAC) {
    throw 'The camera IPv4 and MAC addresses do not match on this hotspot.'
}

$keyInput = Read-Host 'Dedicated ShelfEye firewall agent key (sef_...)' -AsSecureString
$keyPointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($keyInput)
try { $key = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($keyPointer) }
finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($keyPointer); $keyInput.Dispose() }

$root = Join-Path ([Environment]::GetFolderPath('ProgramFiles')) 'ShelfEyeFirewall'
if (Test-Path -LiteralPath $root) {
    throw "An existing installation directory was found at $root. Review it before reinstalling."
}
$null = New-Item -ItemType Directory -Path $root
$binary = Join-Path $root 'ShelfEyeFirewallAgent.exe'
$configuration = Join-Path $root 'config.json'
$registered = $false
$eventSourceCreated = $false
try {
    $system = [Security.Principal.SecurityIdentifier]::new('S-1-5-18')
    $admins = [Security.Principal.SecurityIdentifier]::new('S-1-5-32-544')
    $acl = [Security.AccessControl.DirectorySecurity]::new()
    $acl.SetOwner($admins)
    $acl.SetAccessRuleProtection($true, $false)
    foreach ($account in @($system, $admins)) {
        $entry = [Security.AccessControl.FileSystemAccessRule]::new($account, 'FullControl', `
            'ContainerInherit, ObjectInherit', 'None', 'Allow')
        $acl.AddAccessRule($entry)
    }
    Set-Acl -LiteralPath $root -AclObject $acl

    Copy-Item -LiteralPath $source -Destination $binary
    $settings = @{
        server_url = $serverUrl; node_id = $nodeId; agent_key = $key
        camera_mac = $cameraMAC; camera_ip = $cameraIP
        gateway_mac = $adapter.MacAddress.Replace('-', ':'); gateway_ip = $gatewayIP
    }
    [IO.File]::WriteAllText($configuration, ($settings | ConvertTo-Json), [Text.UTF8Encoding]::new($false))
    $settings.Remove('agent_key')
    $key = $null
    & $binary check -config $configuration
    if ($LASTEXITCODE -ne 0) { throw 'Service configuration or hotspot verification failed.' }

    if (-not [Diagnostics.EventLog]::SourceExists($service)) {
        New-EventLog -LogName Application -Source $service -MessageResourceFile "$env:SystemRoot\System32\EventCreate.exe"
        $eventSourceCreated = $true
    }
    $binaryPath = '"{0}" service -config "{1}"' -f $binary, $configuration
    $null = New-Service -Name $service -DisplayName 'ShelfEye Camera Firewall' -BinaryPathName $binaryPath `
        -StartupType Automatic -DependsOn BFE `
        -Description 'Enforces the approved ShelfEye camera-to-hotspot gateway block.'
    $registered = $true
    Start-Service -Name $service
    Write-Host 'ShelfEye firewall service installed. The rule follows the approved backend policy.'
} catch {
    if ($registered) {
        Stop-Service -Name $service -ErrorAction SilentlyContinue
        & "$env:SystemRoot\System32\sc.exe" delete $service | Out-Null
    }
    if ($eventSourceCreated) { Remove-EventLog -Source $service -ErrorAction SilentlyContinue }
    foreach ($file in @($configuration, $binary)) {
        if (Test-Path -LiteralPath $file -PathType Leaf) { Remove-Item -LiteralPath $file -Force }
    }
    if (-not (Get-ChildItem -LiteralPath $root -Force)) { Remove-Item -LiteralPath $root }
    throw
} finally {
    $key = $null
    $settings = $null
}

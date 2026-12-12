# ShelfEye Windows firewall service

The service runs on the Windows PC hosting Mobile Hotspot. It polls ShelfEye for the selected camera's approved policy, validates the camera and hotspot against its local setup, and applies the camera-to-gateway Windows Filtering Platform rule. The Raspberry Pi continues to receive the camera's JPEGs locally and upload them to ShelfEye.

For a first installation, use the [step-by-step startup guide](../../documentation/ShelfEye_Windows_Firewall_Startup_Guide.md).

## Before installing

- Use a Windows 10 or 11 x64 hotspot PC with the camera and Pi connected. The same hotspot should provide the Pi with internet access.
- Deploy the [ShelfEye firewall API](../../documentation/API.md#18-windows-hotspot-firewall) and set `SHELFEYE_FIREWALL_ADMIN_IDS` on the backend to the authorized ShelfEye account ID from `GET /api/auth/me`. A Windows administrator approves the service installation on the PC separately.
- Confirm the existing relay displays moving Node-13 video in ShelfEye. Record the camera IP and MAC and the Windows hotspot's IPv4 address from its connected-device list. The camera and Pi need their addresses on the Windows hotspot, which can differ from their addresses on a previous network.

## Pair the Windows service

From a regular Windows PowerShell prompt, sign in to the backend using a firewall administrator's ShelfEye account and issue a dedicated agent key. Replace the backend URL or node ID if your deployment differs.

```powershell
$backend = 'https://shelfeye-server.onrender.com'
$node = 'shelf-13'
$login = Get-Credential -Message 'Sign in with your ShelfEye email and password'
try {
    $body = @{email=$login.UserName; password=$login.GetNetworkCredential().Password} | ConvertTo-Json -Compress
    Invoke-RestMethod "$backend/api/auth/login" -Method Post -ContentType 'application/json' `
        -Body $body -SessionVariable shelfeyeSession | Out-Null
} finally {
    Remove-Variable login,body -ErrorAction SilentlyContinue
}
$pair = Invoke-RestMethod "$backend/api/nodes/$node/firewall/agent-key" -Method Post -WebSession $shelfeyeSession
```

The key is in `$pair.agent_key`. Use it only in the installer prompt. Issuing another key revokes the previous one and turns off backend approval until it is granted again.

## Install once on the hotspot PC

Extract the full Windows package. From the extracted folder, run:

```powershell
.\install.ps1
```

Windows prompts for administrator approval. In the installer, enter the backend URL, camera ID, camera IP and MAC, hotspot gateway IP, and the `sef_...` agent key. The installer verifies the Windows Wi-Fi Direct adapter and camera neighbor, protects the key file with Windows permissions for administrators and SYSTEM, and registers `ShelfEyeFirewall` to start automatically. This service configures the rule for the approved camera and hotspot. Normal background operation uses the service account and requires no further user prompts.

Back in the PowerShell session used to pair the service, approve the policy and check status:

```powershell
$policy = "$backend/api/nodes/$node/firewall"
Invoke-RestMethod $policy -Method Put -ContentType 'application/json' `
    -Body '{"enabled":true}' -WebSession $shelfeyeSession
Invoke-RestMethod $policy -WebSession $shelfeyeSession
Remove-Variable pair -ErrorAction SilentlyContinue
```

Allow one poll interval for the service to report. `active` means Windows reports that the filter is installed. Open a fresh Node-13 live view in ShelfEye and check that iWFCam stops playing over mobile data with Wi-Fi off on the viewing phone. See the [Windows hotspot test report](../../documentation/ShelfEye_Node_13_Windows_Hotspot_Firewall_Test.md) for the recorded test and local-access limits.

## Diagnostics and removal

From an administrator PowerShell prompt:

```powershell
Get-Service ShelfEyeFirewall
Get-WinEvent -FilterHashtable @{LogName='Application'; ProviderName='ShelfEyeFirewall'} -MaxEvents 15
$agentDir = Join-Path $env:ProgramFiles 'ShelfEyeFirewall'
& (Join-Path $agentDir 'ShelfEyeFirewallAgent.exe') check -config (Join-Path $agentDir 'config.json')
```

The agent rechecks the camera and hotspot while the rule is installed. If the camera IPv4, camera MAC, or gateway MAC changes, enroll the correct Windows configuration again using verified values. If the backend is unreachable, the agent removes the rule after the last lease expires, within 120 seconds. Revocation or disablement triggers removal when the agent next reaches the backend. Stopping the service closes its dynamic firewall session immediately.

Use `PUT /api/nodes/{node_id}/firewall` with `{"enabled":false}` to withdraw approval. To uninstall, run `Uninstall.ps1` from administrator PowerShell, then revoke the agent key at `DELETE /api/nodes/{node_id}/firewall/agent-key` if the pairing is no longer needed. The uninstall script removes the service and its local credentials.

## Build from source

Use Go 1.24 or later. In this folder on Windows x64:

```powershell
go test ./...
go build -trimpath -o ShelfEyeFirewallAgent.exe .
```

Place the executable alongside `install.ps1` and `uninstall.ps1`. Sign the executable and installer before distributing a production release.

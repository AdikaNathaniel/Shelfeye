# ShelfEye Windows firewall startup guide

This guide sets up camera protection for **Node-13**. The **iWFCam is Node-13**. The **Raspberry Pi is Node-12** and relays the iWFCam video to ShelfEye.

| Where | What happens there |
| --- | --- |
| Render | Deploy the ShelfEye backend and authorize your ShelfEye account to manage firewall policy. |
| Windows hotspot PC | Run `install.ps1` once in **Windows PowerShell**. Windows asks for administrator approval. The installed service then starts automatically at boot. |
| Raspberry Pi | Keep the existing Node-13 relay running. |

## 1. Deploy the backend and get your account ID

Deploy the backend changes that include the [Windows hotspot firewall API](API.md#18-windows-hotspot-firewall). If Render is configured to auto-deploy, pushing the backend changes to its connected branch starts the deploy. Wait until the service is live.

Open **Windows PowerShell on the hotspot PC**. The prompt starts with `PS`. Keep this window open through the install so it retains your ShelfEye session. Run the following and sign in with your **ShelfEye email and password** when prompted.

```powershell
$backend = 'https://shelfeye-server.onrender.com'
$node = 'shelf-13'
$login = Get-Credential -Message 'Enter your ShelfEye email and password'
try {
    $body = @{
        email = $login.UserName
        password = $login.GetNetworkCredential().Password
    } | ConvertTo-Json -Compress
    Invoke-RestMethod "$backend/api/auth/login" -Method Post `
        -ContentType 'application/json' -Body $body `
        -SessionVariable shelfeyeSession -ErrorAction Stop | Out-Null
} finally {
    Remove-Variable login,body -ErrorAction SilentlyContinue
}
(Invoke-RestMethod "$backend/api/auth/me" -WebSession $shelfeyeSession).id
```

Copy the ID printed on the last line. In **Render → shelfeye-server → Environment**, set `SHELFEYE_FIREWALL_ADMIN_IDS` to that ID and save the change. Wait until the backend is live with the updated setting. This is the account ID from ShelfEye. Windows checks its own administrator permissions at installation.

## 2. Confirm the hotspot and get the Node-13 agent key

On the Windows PC, open **Settings → Network & internet → Mobile hotspot**. Turn on the hotspot and confirm the Pi and iWFCam are connected. Open **ShelfEye → Nodes → Node-13 → Open live** and verify moving video before enabling protection.

In the same PowerShell window, find the camera by its MAC address. Use your camera's MAC if it differs from the one below.

```powershell
Get-NetNeighbor -AddressFamily IPv4 |
    Where-Object LinkLayerAddress -eq '02-12-34-EF-E6-6E' |
    Format-Table InterfaceAlias,InterfaceIndex,IPAddress,State -AutoSize
```

Use the camera `IPAddress` on the **Windows hotspot interface**. If the camera has moved networks, its address can change. If the Pi relay still points to the old address, update `IWFCAM_IP` on the Pi and restart the relay using the [Pi relay guide](../device/iwfcam-rtsp-main/pi-zero-w-relay/README.md).

If you already have the current Node-13 `sef_...` key, use it for installation. For a new pairing, run these commands in the same PowerShell window. This issues a new key and disables any existing approval for the old key.

```powershell
$policy = "$backend/api/nodes/$node/firewall"
$pair = Invoke-RestMethod "$policy/agent-key" -Method Post `
    -WebSession $shelfeyeSession -ErrorAction Stop
Set-Clipboard -Value $pair.agent_key
```

The clipboard now contains the dedicated firewall key. Paste it only into the installer. Keep it out of messages and source files. Node-13's `sek_...` camera key is used by the Pi relay and serves a different purpose.

## 3. Extract and run the Windows installer

Use the [Windows x64 package](../output/windows/ShelfEyeFirewall-Windows-x64.zip). The commands below use its path in this workspace and extract it to a new folder in Downloads. If you saved the ZIP elsewhere, replace the `$zip` path.

```powershell
$zip = 'C:\Users\12345\Desktop\Projects\Gogo_Plus\shelfeye\output\windows\ShelfEyeFirewall-Windows-x64.zip'
$destination = Join-Path $env:USERPROFILE ('Downloads\ShelfEyeFirewall-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
Expand-Archive -LiteralPath $zip -DestinationPath $destination -ErrorAction Stop
Set-Location (Join-Path $destination 'firewall-service')
.\install.ps1
```

Approve the **Windows administrator prompt**. In the installer window, answer each prompt as follows.

| Installer prompt | What to enter |
| --- | --- |
| ShelfEye HTTPS backend URL | Press **Enter** for `https://shelfeye-server.onrender.com`, or enter the backend origin you deployed. |
| ShelfEye camera ID | Press **Enter** for `shelf-13`. |
| Windows hotspot gateway IPv4 address | Press **Enter** if the hotspot uses `192.168.137.1`. Use the PC's address on the hotspot interface if it differs. |
| Camera IPv4 address on the Windows hotspot | Enter the address you confirmed in step 2. The iWFCam used `192.168.137.238` in the test. |
| Approved camera MAC address | For the tested iWFCam, enter `02:12:34:EF:E6:6E`. |
| Dedicated ShelfEye firewall agent key | Paste the `sef_...` key and press **Enter**. The input is hidden. |

When installation finishes, go back to the original PowerShell window. Clear the clipboard and the in-memory copy of the issued key.

```powershell
Set-Clipboard -Value ' '
Remove-Variable pair -ErrorAction SilentlyContinue
Get-Service ShelfEyeFirewall
```

`Running` means Windows started the service. The next step tells the service to apply the rule.

## 4. Enable the rule and verify both video paths

In the original PowerShell window, run:

```powershell
$policy = "$backend/api/nodes/$node/firewall"
Invoke-RestMethod $policy -Method Put -ContentType 'application/json' `
    -Body '{"enabled":true}' -WebSession $shelfeyeSession -ErrorAction Stop
```

Wait for the service's next poll, normally within 30 seconds. Then check:

```powershell
Invoke-RestMethod $policy -WebSession $shelfeyeSession |
    Select-Object status,agent_paired,last_report
```

When `status` is `active`, do both checks during the same window:

1. Close and reopen **ShelfEye → Nodes → Node-13 → Open live**. Confirm the picture is moving. An `Online` badge alone only confirms the node checked in.
2. On the phone used to view iWFCam, turn off **Wi-Fi**, leave **mobile data** on, and reopen iWFCam. Confirm moving video is unavailable. Keep the Windows hotspot and its internet source running throughout the test.

The camera's own Wi-Fi hotspot and direct access from devices on the same local network are separate paths. The Windows rule controls traffic from the camera to the Windows hotspot gateway. See the [firewall test report](ShelfEye_Node_13_Windows_Hotspot_Firewall_Test.pdf).

## Daily startup and troubleshooting

- **Daily use.** Turn on the PC and its Windows hotspot. The installed firewall service starts automatically. The rule needs the camera, the hotspot, and a reachable ShelfEye backend. The Pi handles video upload as before.
- **`403` from a firewall admin command.** Check that `SHELFEYE_FIREWALL_ADMIN_IDS` contains the ID of the signed-in ShelfEye account and that Render has applied the setting.
- **`404` on the firewall path.** Check that the latest backend deploy includes the new routes and that the registered camera ID is `shelf-13` for this setup.
- **`pending`, `stale` or `error`.** Check the Windows service and its latest log. Confirm both devices are still on the Windows hotspot and that the camera and gateway addresses match the values used at installation.

  ```powershell
  Get-Service ShelfEyeFirewall
  Get-WinEvent -FilterHashtable @{LogName='Application'; ProviderName='ShelfEyeFirewall'} -MaxEvents 10
  ```

- **To stop applying the rule.** Withdraw approval in the same PowerShell session. When the service next reaches the backend, it removes the rule.

  ```powershell
  Invoke-RestMethod $policy -Method Put -ContentType 'application/json' `
      -Body '{"enabled":false}' -WebSession $shelfeyeSession
  ```

For uninstall instructions and service details, see the [Windows firewall service README](../device/firewall-service/README.md).

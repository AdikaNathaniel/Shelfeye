# Node-13 Windows hotspot firewall test

**Test date** 11 December 2026, Accra (UTC). This report records temporary Windows firewall tests for the iWFCam and verifies ShelfEye playback separately from the relay's online status.

## Network tested

| Device | Address during the test | Role |
| --- | --- | --- |
| Windows PC | `192.168.137.1`, hotspot interface index `6`, MAC `F6:B3:01:8C:A4:B0` | Hosts `gogoplus` and provides internet access to the Pi. |
| Raspberry Pi Zero W, Node-12 | `192.168.137.62`, MAC `B8:27:EB:7D:81:E7` | Receives camera JPEGs locally and uploads them to ShelfEye as Node-13. |
| iWFCam, Node-13 | `192.168.137.238`, MAC `02:12:34:EF:E6:6E` | Sends video to the Pi over the hotspot network. |

The Pi's `IWFCAM_IP` was updated to `192.168.137.238` when both devices moved onto the Windows hotspot. Confirm the hotspot interface, gateway MAC and client identities again if the network is recreated or an address changes.

## Rules and results

| Test | Windows Filtering Platform rule | iWFCam on mobile data | ShelfEye |
| --- | --- | --- | --- |
| 1. Block the camera's forwarded IPv4 traffic | `FWPM_LAYER_IPFORWARD_V4`. Block when source IPv4 equals `192.168.137.238` and source interface index equals `6`. | Moving video still played during the repeat test with the phone's Wi-Fi off. This rule failed the remote-viewing test. | The Pi continued uploading video, with samples of 4.8 to 6.0 frames per second. |
| 2. Block the camera's Ethernet frames addressed to the gateway | `FWPM_LAYER_INBOUND_MAC_FRAME_ETHERNET`. Block when the remote/source MAC is `02:12:34:EF:E6:6E`, the local/destination MAC is `F6:B3:01:8C:A4:B0`, and the interface index is `6`. The Pi has a different destination MAC for local camera traffic. | The app went from connecting to device offline with the phone's Wi-Fi off. Mobile playback was reported again after the five-minute trial expired. In the repeat trial, the user again confirmed offline or no moving video while ShelfEye live view was open. | The Pi reached the camera in 2 of 2 pings during the first run. During the repeat of this rule by itself, a freshly opened Node-13 live view displayed a camera picture and the `LIVE` badge. |

Windows accepted both rules. The mobile playback result is the functional check for remote access. [Microsoft WFP filtering layers and conditions](https://learn.microsoft.com/en-us/windows/win32/fwp/filtering-conditions-available-at-each-filtering-layer)

## Dashboard verification

1. **Rule off.** After the earlier trial expired, ShelfEye displayed a camera picture. The Pi logged uploads between 4.9 and 5.9 frames per second from 22:31 to 22:32, with a connection retry immediately before the new viewing session. The relay also logged intermittent gaps in complete camera frames before the gateway rule was applied.
2. **Gateway rule on.** The gateway rule was reapplied at approximately 22:33:44, with the IPv4 forwarding rule removed. The existing dashboard view was closed and reopened. The fresh live view displayed the current camera picture and a `LIVE` badge. The Pi logged a new viewer at 22:34:19 and then six upload-rate samples between 4.7 and 6.0 frames per second. During the same rule window, the user confirmed iWFCam was offline or delivered no moving video over mobile data.
3. **Interpretation.** The gateway rule met both checks during the repeat trial. The relay can experience intermittent frame gaps. An `Online` node or a running service alone is insufficient evidence of playback.

## Repeat the test

1. Verify both devices are on the Windows hotspot and confirm the Pi's configured camera address. For diagnostics, run the following from the Pi.

   ```bash
   ip neigh show dev wlan0
   systemctl is-active shelfeye-node13-relay.service
   sudo journalctl -u shelfeye-node13-relay.service --since '2 minutes ago' --no-pager
   ```

2. Open **ShelfEye → Nodes → Node-13 → Open live** before applying the rule. Confirm the browser displays a fresh picture.
3. Apply the gateway rule for a limited test. Keep the Windows hotspot and its internet uplink on. On a separate viewing phone, turn off Wi-Fi, leave mobile data on, and reopen iWFCam. Check whether moving video appears.
4. Close and reopen ShelfEye's live view during the same window. Verify the picture appears in the browser and the relay logs a new viewer and sustained frame uploads.
5. Check rule removal at the end of the test. Both trials used dynamic WFP sessions that remove their rules when the helper exits, with a five-minute limit. Windows administrator rights were required to apply them. [Microsoft WFP dynamic session behavior](https://learn.microsoft.com/en-us/windows/win32/api/fwpmu/nf-fwpmu-fwpmengineopen0)

## Remaining scope

The tested gateway rule controls camera traffic addressed to this Windows hotspot gateway. A device on the same hotspot can still have local access, and a phone can bypass the Windows gateway if the camera exposes a joinable hotspot of its own. These paths require separate verification and isolation for a ShelfEye-only deployment. No permanent rule was installed. [iWFCam connection modes](https://iwfcam.net/app-support/)

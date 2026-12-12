# Node-13 relay on a Raspberry Pi Zero W

The Pi receives the iWFCam JPEG stream over local UDP and uploads frames over an outbound secure WebSocket when someone opens Node-13 in ShelfEye. It uses the existing `shelf-13` device ID and the camera's board identity. The relay keeps the latest frame in memory and exposes no RTSP, HTTP, or local preview server.

When you press **Count now** on Node‑13 or send a pick event, the relay waits three seconds and takes the next fresh frame. ShelfEye analyzes that JPEG with its server-side OpenAI key and stores the photo and count under Node‑13. This also works while live view is closed. Deploy the corresponding backend and dashboard to enable counting. The relay enables its count worker when the backend acknowledges the capability in a heartbeat.

## Connect the Pi and camera

- Use Raspberry Pi OS Lite (32-bit) with SSH and Python 3.11 or newer. The Pi needs a route to the camera plus DNS and HTTPS/WSS access to the ShelfEye backend.
- For a private camera network, configure the router to allow the Pi to reach the camera and block camera internet access and access from other clients. Disable any joinable camera hotspot if the hardware permits it. If the Pi joins the camera's hotspot, give the Pi a separate internet uplink, such as USB Ethernet.
- Identify the camera by MAC `02:12:34:EF:E6:6E` in the router and use its current IPv4 address. The older address `192.168.43.117` has also been used by a Pi in this setup, so verify which device has that address before using it. Connect your PC to a network that can SSH to the Pi.

## Copy and install

From Windows PowerShell, set the SSH target to the Pi's username and hostname or IP. If you are reusing the Pi previously named `node-12`, you can use that hostname while the camera still appears as Node-13 in ShelfEye.

```powershell
cd "C:\Users\12345\Desktop\Projects\Gogo_Plus\shelfeye\device\iwfcam-rtsp-main"
$PiTarget = 'pi@node-12.local'
scp -r .\pi-zero-w-relay "${PiTarget}:~/"
ssh $PiTarget
```

Run these commands at the Pi's Linux prompt. Keep the old relay running while copying and installing. Stop any Windows or DFRobot relay that is publishing Node-13 before starting the Pi service.

```bash
cd ~/pi-zero-w-relay
sudo bash ./install.sh
sudoedit /etc/shelfeye-node13-relay/relay.env
```

Set `IWFCAM_IP` to the camera's address. Keep the default backend URL for the hosted ShelfEye instance. Keep the camera MAC shown above for the existing Node-13. To confirm the route from the Pi, run `ip route get CAMERA_IP` with the camera IP substituted.

If the configured address stops responding, the relay sends a local discovery broadcast and follows the reply that matches `IWFCAM_BOARD_ID`. This requires the camera and Pi to share a local network that allows peer traffic and broadcast discovery. If the network blocks broadcasts or routes the camera through another subnet, update `IWFCAM_IP` when it changes or reserve an address for the camera in DHCP.

## Add the two credentials

```bash
sudoedit /etc/shelfeye-node13-relay/shelfeye-key
sudoedit /etc/shelfeye-node13-relay/camera-session
```

- **`shelfeye-key`** contains only the existing `sek_...` key for `shelf-13` on a single line. If it is unavailable, stop the old relay and use **Nodes → Node-13 → New key** in ShelfEye. Issuing a new key invalidates the old one. If Node-13 has no entry yet, add it by hand with device ID `shelf-13` and use the displayed key.
- **`camera-session`** contains only the authorized 12-character session credential for the iWFCam hardware on a single line. Reuse the camera credential from your working relay. For an unchanged factory setup, the bundled bridge's `setUDPInfo[33:45]` field in [main.go](../bridge/main.go) documents the value used by that reference client. The ShelfEye key and camera credential serve different connections.

The installer creates root-only files and systemd passes their contents to the dedicated service as credentials. Keep both values off the command line and out of Git.

## Start and verify

```bash
sudo systemctl enable --now shelfeye-node13-relay.service
sudo journalctl -u shelfeye-node13-relay -f
```

Look for `Node-13 checked in to ShelfEye` to confirm an accepted check-in. This can happen as soon as the Pi receives the camera's UDP discovery response. `Receiving complete JPEG frames` confirms that video is available separately. Open **Nodes → Node-13 → Open live** and check for moving video. After about 15 seconds of viewing, the journal reports the upload rate. Start at six frames per second and adjust `SHELFEYE_MAX_FPS` only after checking playback and CPU usage. A service restart loads updated settings or keys.

```bash
sudo systemctl restart shelfeye-node13-relay.service
sudo journalctl -u shelfeye-node13-relay -n 50 --no-pager
```

- **No UDP session response** means the Pi cannot complete camera discovery. Verify the IP and camera network, the route, and whether another relay still has the camera open.
- **No complete JPEG frames** means discovery succeeded. Verify the camera session credential and check whether the camera is delivering video on that network.
- **ShelfEye rejected the Node-13 key** means the service needs the current key for `shelf-13`. Replace the file and restart the service.

The relay controls where the Pi sends video. For ShelfEye-only viewing, also verify that the iWFCam app cannot reach the camera through the private network, through the internet, or through the camera's own Wi-Fi hotspot. Dashboard viewer authorization is enforced by the ShelfEye backend. See the [relay design](../../../documentation/ShelfEye_iWFCam_Node_13_Relay.md) and [security research](../../../documentation/ShelfEye_Node_13_Secure_Video_Research.pdf).

Camera protocol reference credited to [Bedz01/iwfcam-rtsp](https://github.com/Bedz01/iwfcam-rtsp) and [fersatgit/IWFCam](https://github.com/fersatgit/IWFCam). The bundled upstream [license](../bridge/LICENSE) accompanies the reference source.

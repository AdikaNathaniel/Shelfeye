# ShelfEye iWFCam relay for Node-13

## Why ShelfEye needs a relay

The iWFCam camera joins the local Wi-Fi and sends video using an iWFCam-specific UDP protocol. We verified that the camera responds to that protocol and delivers video on the same network. The phone app understands this feed. ShelfEye expects a device to connect to its hosted backend over HTTPS and send JPEG frames over an authenticated WebSocket. A relay connects those two interfaces.

The hosted ShelfEye backend also needs a network path to the camera. The camera's private address is reachable from its local network. The relay sits on that network and opens an outbound connection to ShelfEye. The iWFCam mobile app supports remote viewing through its own service. We have yet to verify a documented vendor video API that ShelfEye can use. [iWFCam support](https://iwfcam.net/app-support/)

## How the video reaches the dashboard

```mermaid
flowchart LR
    camera["iWFCam camera"] -->|"UDP video over the local network"| bridge["iWFCam bridge"]
    bridge -->|"RTSP on the relay computer"| relay["ShelfEye relay"]
    relay -->|"JPEG frames over secure WebSocket"| backend["Hosted ShelfEye backend"]
    backend -->|"MJPEG video"| viewer["Dashboard Open live view"]
```

1. **The bridge receives the camera feed.** The iWFCam bridge assembles the incoming packets into JPEG frames and makes them available through an RTSP stream on the same computer. The Python RTSP relay uses `127.0.0.1:18554`, so the RTSP listener stays on the relay computer. The Pi Zero W relay reads the camera's JPEG frames directly. [Local iWFCam source and setup](../device/iwfcam-rtsp-main/README.md)
2. **The relay checks in as Node-13.** ShelfEye stores the camera under the device ID `shelf-13`. The relay uses that camera's own key and sends a check-in after verifying that it can read fresh frames. [Relay code](../device/shelfeye_device/iwfcam_relay.py)
3. **Opening live view starts the upload.** The dashboard opens the node's stream and the server notifies the waiting relay. The relay sends fresh JPEG frames over one secure WebSocket while someone is watching. It keeps the newest camera frame so a slow upload does not build up a backlog.
4. **The dashboard displays the stream.** The backend delivers the JPEGs as MJPEG, a sequence of images the browser displays as video. When the last viewer leaves, the relay stops sending frames to the backend and waits for the next viewer. [ShelfEye live-view API](API.md#11-live-view)

The current relay uses a preview width of up to 400 pixels to keep the feed responsive. In one hosted test it delivered around 9 frames per second at 400 × 300. The actual rate depends on the local Wi-Fi and internet upload speed. Node-13 integration currently covers live video.

## Where the relay can run

| Relay host | What it means for ShelfEye |
|---|---|
| **Current Windows PC** | Verified setup. The PC must stay awake, on the camera's local network, and running the bridge and relay for Node-13 to stream. |
| **Intel GBox mini PC** | Can take over the same relay on 64-bit Windows. It needs power, internet, and access to the camera on the local network. The main PC can be off. A wired connection from the GBox to the same router also works if the router allows traffic between wired and Wi-Fi devices. |
| **Raspberry Pi** | Could run a Linux build of the bridge and relay. Using Node-12's Pi would require checking that its own camera and counts still perform well alongside the relay. |
| **DFRobot Node-1** | Would need firmware that receives the iWFCam feed and forwards it under Node-13's identity. Smooth video while Node-1 runs its own camera and counts still needs a hardware test. |

Powering the iWFCam alone can keep it available in its phone app. For ShelfEye, the selected relay host also needs to be running. Moving the relay to a GBox can keep the existing Node-13 registration and use the same ShelfEye API.

## iWFCam bridge GitHub repository

[https://github.com/Bedz01/iwfcam-rtsp](https://github.com/Bedz01/iwfcam-rtsp)

This is the upstream bridge that reads the camera's UDP feed and exposes it as RTSP. The ShelfEye relay runs alongside it and sends the resulting video to the dashboard.

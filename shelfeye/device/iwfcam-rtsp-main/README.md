# iWFCam integration for Node-13

The iWFCam uses a local UDP video protocol. The relay runs on the same network as the camera and connects outward to the ShelfEye backend. The dashboard displays the feed as **Node-13**, using device ID `shelf-13`.

| Folder | Purpose |
| --- | --- |
| [`pi-zero-w-relay/`](pi-zero-w-relay/README.md) | Raspberry Pi relay that forwards JPEGs directly to ShelfEye. Use this for the current Node-13 Pi setup. |
| [`bridge/`](bridge/README.md) | Optional Go RTSP bridge for a local viewer or the [Python RTSP relay](../shelfeye_device/iwfcam_relay.py). The RTSP listener uses loopback and TCP. |
| [`reference/`](reference/) | Original Delphi source archive, upstream Python prototype, and upstream Go API probe. |

Render hosts the [FastAPI backend](../../server/README.md), which receives the relay's frames. The camera adapter and RTSP bridge run on local hardware. The [Windows firewall service](../firewall-service/README.md) is a separate component for deployments that use a Windows hotspot.

See the [relay overview](../../documentation/ShelfEye_iWFCam_Node_13_Relay.md) for the video paths and the [API reference](../../documentation/API.md#11-live-view) for the live endpoints.

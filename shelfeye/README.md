# ShelfEye

**Camera-based stock checks for pharmacy shelves.** ShelfEye counts visible products, records stock changes, and shows staff which shelves need attention.

<img src="shelfeye/Shelfeye.jpg" alt="Pharmacy aisle with stocked shelves on both sides" width="760">

## The problem

A shelf can run out of a product between manual stock checks. Staff may only notice when a customer asks for it. Walking the aisles takes time, and a count written down earlier can quickly go stale.

ShelfEye gives staff a shared view of what's visible on each shelf, when it was last counted, and what needs restocking. If a count drops from **6 boxes to 2**, the dashboard shows the new count, flags low stock, and records the change in **Activity**. A staff member can see which shelf needs attention before doing another round of manual checks.

## What staff can do

| Dashboard area | What it shows |
|---|---|
| **Inventory** | Product counts by shelf or node, restocking status, and the time of the last reading |
| **Activity** | Stock increases and decreases over time |
| **Shelf view** | Uploaded shelf photos, with markers for possible removals and a way to mark them as seen |
| **Nodes** | Camera check-in status and live views for connected nodes |
| **Chat** | Answers to questions about stock, recent activity, and node status |

## ShelfEye in practice

<table>
  <tr>
    <td width="33%"><img src="Images/ESP32_2MP-Cam.png" alt="ShelfEye live view showing medicine boxes on a shelf" width="235"></td>
    <td width="33%"><img src="Images/Setup_Image_1.jpg" alt="ShelfEye prototype setup with camera boards and a Raspberry Pi" width="235"></td>
    <td width="33%"><img src="Images/casing.png" alt="Render of the ShelfEye camera enclosure" width="235"></td>
  </tr>
  <tr>
    <td><strong>Live shelf view</strong></td>
    <td><strong>Prototype hardware</strong></td>
    <td><strong>Camera enclosure</strong></td>
  </tr>
</table>

[Browse all project photos, camera comparisons, and diagrams](Images/).

## How it works

```mermaid
flowchart LR
    A["ESP32-S3 or Raspberry Pi"] -->|Shelf photo| B["OpenAI vision"]
    B -->|Product names and counts| A
    A -->|Readings and check-ins| C["FastAPI backend"]
    C -->|Inventory and activity| D["MongoDB"]
    C -->|Stock data and live video| E["Next.js dashboard"]
    F["iWFCam camera"] -->|Local video| G["Relay"]
    G -->|Live frames| C
```

1. A counting node captures a shelf image on its configured schedule or when a supported pick event requests a count.
2. The device checks for movement before submitting an image for analysis. OpenAI returns product names and counts from what's visible.
3. The device compares the result with the previous count and sends a reading to ShelfEye. If the network is down, it queues the reading for retry.
4. The backend updates the inventory and stock history. The dashboard also shows the last check-in, so staff can distinguish a recent reading from an offline node.

A camera can only count products it can see. ShelfEye works best with steady mounting, even lighting, and labels facing the camera.

## Hardware and software

- **ESP32-S3** firmware supports the DFRobot and generic camera-board profiles. It handles shelf counting and live view, with pick-triggered counts on supported configurations.
- **Raspberry Pi** runs a Python camera client with automatic counts and live view.
- **iWFCam** uses a separate relay on the same local network. The relay forwards live video to ShelfEye.
- **FastAPI and MongoDB** handle the API, camera enrollment, accounts, inventory, and activity. **Next.js** serves the dashboard.

## Run it locally

Start MongoDB and the FastAPI backend, start the Next.js dashboard, then test with one shelf photo before setting up hardware. The setup guide includes the commands, configuration keys, and device checks for each step.

**[Start with the local setup guide →](shelfeye/README.md#run-shelfeye-locally)**

Keep deployments private until you restrict registration and device-management permissions. Use environment files or your hosting platform's secret settings for credentials.

## Project files

| Path | What lives there |
|---|---|
| [`shelfeye/dashboard/`](shelfeye/dashboard/) | Next.js dashboard |
| [`shelfeye/server/`](shelfeye/server/) | FastAPI backend and MongoDB integration |
| [`shelfeye/device/`](shelfeye/device/) | Raspberry Pi client, ESP32-S3 firmware, and iWFCam relay |
| [`shelfeye/documentation/`](shelfeye/documentation/) | API reference and hardware setup guides |
| [`Casing/`](Casing/) | Camera enclosure designs |

## Documentation

- [API reference](shelfeye/documentation/API.md) and [PDF edition](shelfeye/documentation/ShelfEye_Documentation.pdf)
- [ESP32-S3 firmware and flashing](shelfeye/device/esp32s3/README.md)
- [Raspberry Pi setup](shelfeye/documentation/ShelfEye_Raspberry_Pi_Node_12_Setup.pdf)
- [Why the iWFCam needs a relay](shelfeye/documentation/ShelfEye_iWFCam_Node_13_Relay.md)

# IWFCam RTSP Bridge

A lightweight, headless RTSP server written in Go that abstracts the custom UDP
stream from IWFCam-compatible cameras into a standard RTSP video feed.

This bundled build provides a loopback RTSP stream for the ShelfEye relay and
local video software such as VLC or `mpv`. The
[Pi Zero W relay](../pi-zero-w-relay/README.md) forwards JPEGs directly and runs independently of this bridge.

## Acknowledgements

**MASSIVE CREDIT** goes to
[fersatgit/IWFCam](https://github.com/fersatgit/IWFCam) for the original
reverse-engineering of the camera's custom `TEG` UDP protocol. This project was
originally written as a Delphi 7 GUI application, and this Go port simply stands
on the shoulders of that incredible reverse-engineering work to provide a
highly-performant headless RTSP abstraction.

_This Go port was collaboratively written by the repository owner and
Antigravity (Google Gemini 3.1 Pro)._

## Features

- Connects directly to the camera over UDP (`192.168.10.1:10104`).
- Handles dropped packets, out-of-order MJPEG frames, and custom padding
  silently.
- Transcodes raw, non-standard (Type 0 / 4:2:2) camera MJPEG streams into
  standard-compliant Type 1 (4:2:0) JPEG frames in memory.
- Hosts an embedded RTSP server on `127.0.0.1` over TCP.

## Usage

Run the executable and it will instantly connect to the default camera IP
(`192.168.10.1`) and start the RTSP server.

You can override the camera's IP address and the local RTSP port using the
`--ip` and `--rtsp-port` flags:

```bash
./iwfcam --ip 192.168.0.50 --rtsp-port 8554
```

Connect to the feed using any standard media player (like VLC or `mpv`):

```bash
rtsp://127.0.0.1:8554/cam
```

Local processes can read the stream. Keep the RTSP endpoint on loopback.

## Tested Hardware

This software has been successfully tested on a generic mini camera from AliExpress (pictured below).

![Tested Camera](tested_cam.avif)

When setting up these generic cameras, they usually broadcast an initial setup Wi-Fi network. For this specific tested model, the SSID takes the form of `BK***` (e.g., `BK10F...`).

## Python Prototype

A [Python prototype](../reference/python_prototype/) is preserved with the
reference material. It requires `opencv-python` and `numpy`. The original
Go API probe is also in the reference folder.

## Build Instructions

You will need the [Go Compiler](https://golang.org/dl/) installed on your
machine.

### Windows

Run these commands in the `bridge` folder. In Windows PowerShell:

```powershell
go build -o iwfcam.exe .
```

### Linux

To compile the executable natively on Linux:

```bash
go build -o iwfcam .
```

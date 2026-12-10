"""Relay an iWFCam camera from a local RTSP bridge to ShelfEye live view."""

import argparse
import json
import logging
import os
import re
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import cv2
import requests
from websockets.exceptions import ConnectionClosedOK, WebSocketException
from websockets.sync.client import connect

from .config import _read_env_file
from .uploader import enroll, load_camera, send_heartbeat

log = logging.getLogger("shelfeye.iwfcam")
RTSP_PORT = 18554
RTSP_URL = f"rtsp://127.0.0.1:{RTSP_PORT}/cam"
FRAME_INTERVAL = 0.1
MAX_LIVE_WIDTH = 400
JPEG_QUALITY = 55
CHECK_INTERVAL = 45
RETRY_SECONDS = 5


def open_video():
    capture = cv2.VideoCapture(
        RTSP_URL,
        cv2.CAP_FFMPEG,
        [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 10000, cv2.CAP_PROP_READ_TIMEOUT_MSEC, 8000],
    )
    if not capture.isOpened():
        capture.release()
        raise OSError("The iWFCam bridge did not open a video stream")
    return capture


class VideoSource:
    """Keep one connection to the bridge and retain only the newest frame."""

    def __init__(self):
        self.capture = open_video()
        self.stop = threading.Event()
        self.ready = threading.Condition()
        self.latest = None
        self.arrived_at = 0.0
        self.reader = threading.Thread(target=self.read_frames, name="iwfcam-frames", daemon=True)
        self.reader.start()

    def read_frames(self):
        try:
            while not self.stop.is_set():
                ok, frame = self.capture.read()
                if not ok:
                    return
                with self.ready:
                    self.latest = frame
                    self.arrived_at = time.monotonic()
                    self.ready.notify()
        finally:
            self.capture.release()
            with self.ready:
                self.stop.set()
                self.ready.notify()

    def wait_for_frame(self, previous=None):
        with self.ready:
            arrived = self.ready.wait_for(lambda: self.stop.is_set() or self.latest is not previous, timeout=12)
            if not arrived or self.stop.is_set() or time.monotonic() - self.arrived_at >= 10:
                raise OSError("The iWFCam bridge stopped delivering fresh frames")
            return self.latest

    def close(self):
        self.stop.set()
        self.reader.join(timeout=9)


def publish_frames(stream_url, token, source):
    try:
        frame = None
        with connect(
            stream_url,
            additional_headers={"Authorization": f"Bearer {token}"},
            compression=None,
            close_timeout=2,
        ) as stream:
            log.info("A dashboard viewer opened live video")
            sent = 0
            interval_start = time.monotonic()
            while True:
                try:
                    if not json.loads(stream.recv(timeout=0)).get("watching"):
                        return
                except TimeoutError:
                    pass
                frame = source.wait_for_frame(frame)
                started = time.monotonic()
                height, width = frame.shape[:2]
                preview = frame
                if width > MAX_LIVE_WIDTH:
                    preview = cv2.resize(
                        frame, (MAX_LIVE_WIDTH, height * MAX_LIVE_WIDTH // width), interpolation=cv2.INTER_AREA
                    )
                ok, jpeg = cv2.imencode(".jpg", preview, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
                if not ok or jpeg.nbytes > 2 * 1024 * 1024:
                    raise OSError("Could not encode a JPEG within ShelfEye's frame limit")
                stream.send(jpeg.tobytes())
                sent += 1
                now = time.monotonic()
                if now - interval_start >= 15:
                    log.info("Sent live video at %.1f frames/s", sent / (now - interval_start))
                    sent, interval_start = 0, now
                source.stop.wait(max(0, FRAME_INTERVAL - (now - started)))
    except ConnectionClosedOK:
        return


def relay(config, board_id, source):
    frame = source.wait_for_frame()
    log.info("Camera video verified at %d x %d", frame.shape[1], frame.shape[0])
    if not (load_camera(config) or enroll(config, board_id=board_id, timeout=60)):
        raise SystemExit("ShelfEye enrollment failed. Check the shared device token and server URL.")

    log.info("Relaying video for %s", config.node_id)
    live_url = f"{config.server_url}/api/nodes/{config.node_id}/live"
    stream_url = f"wss://{live_url.removeprefix('https://')}/ws"
    with requests.Session() as session:
        session.headers["Authorization"] = f"Bearer {config.device_token}"
        last_check = -CHECK_INTERVAL
        while True:
            try:
                now = time.monotonic()
                if now - last_check >= CHECK_INTERVAL:
                    source.wait_for_frame()
                    settings = send_heartbeat(config.server_url, config.node_id, config.device_token, True, board_id)
                    if settings and settings.get("_rejected"):
                        raise SystemExit("ShelfEye rejected the saved camera key. Re-enrollment is required.")
                    last_check = now
                reply = session.get(f"{live_url}/wait", timeout=40, allow_redirects=False)
                reply.raise_for_status()
                if reply.json().get("watching"):
                    publish_frames(stream_url, config.device_token, source)
            except requests.HTTPError as exc:
                if exc.response.status_code == 401:
                    raise SystemExit("ShelfEye rejected the saved camera key. Re-enrollment is required.") from exc
                log.warning("ShelfEye request failed: %s", exc)
                time.sleep(RETRY_SECONDS)
            except (requests.RequestException, WebSocketException, ValueError) as exc:
                log.warning("Relay will retry: %s", exc)
                time.sleep(RETRY_SECONDS)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bridge", type=Path, required=True, help="Path to the loopback-only iWFCam bridge")
    parser.add_argument("--camera-ip", required=True, help="IPv4 address of the camera")
    parser.add_argument("--board-id", required=True, help="MAC address of the camera")
    parser.add_argument("--node-id", required=True, help="ShelfEye ID to request on first enrollment")
    parser.add_argument("--config", type=Path, required=True, help="Device env file with the ShelfEye URL and shared token")
    parser.add_argument("--data-dir", type=Path, default=Path("./shelfeye-data/iwfcam"), help="Where to keep the camera's enrollment key")
    args = parser.parse_args()

    board_id = args.board_id.upper()
    if not re.fullmatch(r"(?:[0-9A-F]{2}:){5}[0-9A-F]{2}", board_id):
        parser.error("--board-id must be a MAC address, such as 00:11:22:33:44:55")
    values = _read_env_file(args.config)
    server_url = values.get("SHELFEYE_SERVER_URL", "").rstrip("/")
    token = values.get("SHELFEYE_DEVICE_TOKEN", "")
    if not server_url.startswith("https://") or not token:
        parser.error("the env file needs an HTTPS SHELFEYE_SERVER_URL and SHELFEYE_DEVICE_TOKEN")

    data_dir = args.data_dir / board_id.replace(":", "").lower()
    data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    config = SimpleNamespace(server_url=server_url, shared_token=token, node_id=args.node_id, data_dir=data_dir)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = "rtsp_transport;tcp"
    command = [str(args.bridge.resolve()), "--ip", args.camera_ip, "--rtsp-port", str(RTSP_PORT)]
    if not args.bridge.is_file():
        parser.error("--bridge does not point to an executable")
    try:
        while True:
            bridge = subprocess.Popen(command)
            source = None
            try:
                time.sleep(1)
                source = VideoSource()
                relay(config, board_id, source)
            except OSError as exc:
                log.warning("Restarting the local camera bridge: %s", exc)
            finally:
                if source is not None:
                    source.close()
                if bridge.poll() is None:
                    bridge.terminate()
                    bridge.wait(timeout=5)
            time.sleep(RETRY_SECONDS)
    except KeyboardInterrupt:
        log.info("Relay stopped")


if __name__ == "__main__":
    main()

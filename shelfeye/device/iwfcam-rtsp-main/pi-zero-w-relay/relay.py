"""Publish iWFCam video to the existing ShelfEye Node-13 live API."""

import http.client
import ipaddress
import json
import logging
import os
import re
import signal
import ssl
import threading
import time
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit

from websockets.exceptions import ConnectionClosedOK, WebSocketException
from websockets.sync.client import connect

from camera import Camera, FRESH_SECONDS


NODE_PATH = "/api/nodes/shelf-13"
HEARTBEAT_SECONDS = 45
COUNT_POLL_SECONDS = 5
COUNT_SETTLE_SECONDS = 3
log = logging.getLogger(__name__)


class Relay:
    def __init__(self, server, key, board_id, fps, camera, stop):
        self.server = server
        self.key = key
        self.board_id = board_id
        self.frame_interval = 1 / fps
        self.camera = camera
        self.stop = stop
        self.tls = ssl.create_default_context()
        self.next_heartbeat = 0.0
        self.can_count = threading.Event()

    def request(self, method, path, body=None, timeout=10, content_type="application/json"):
        headers = {"Authorization": f"Bearer {self.key}", "Accept": "application/json"}
        if body is not None:
            headers.update({"Content-Type": content_type, "X-Board-Id": self.board_id})
        with closing(http.client.HTTPSConnection(self.server.hostname, self.server.port,
                                                  timeout=timeout, context=self.tls)) as connection:
            connection.request(method, NODE_PATH + path, body=body, headers=headers)
            with connection.getresponse() as response:
                if response.status in (401, 403):
                    raise PermissionError("ShelfEye rejected the Node-13 key. Verify or replace the installed key.")
                if response.status != 200:
                    raise OSError(f"ShelfEye {path} returned HTTP {response.status}")
                data = response.read(64 * 1024 + 1)
        if len(data) > 64 * 1024:
            raise ValueError("ShelfEye returned an oversized JSON response")
        reply = json.loads(data)
        if not isinstance(reply, dict):
            raise ValueError("ShelfEye did not return a JSON object")
        return reply

    def heartbeat(self):
        if time.monotonic() >= self.next_heartbeat:
            reply = self.request("POST", "/heartbeat", b'{"live_view":true,"count_from_video":true}')
            if reply.get("count_from_video") is True:
                self.can_count.set()
            else:
                self.can_count.clear()
            if self.next_heartbeat == 0:
                log.info("Node-13 checked in to ShelfEye")
            self.next_heartbeat = time.monotonic() + HEARTBEAT_SECONDS

    def count_requests(self):
        """Capture count frames without interrupting the live upload loop."""
        while not self.stop.is_set():
            if self.can_count.is_set() and self.camera.reachable():
                try:
                    pick_id = self.request("GET", "/video-count").get("pick_id")
                    if isinstance(pick_id, str) and re.fullmatch(r"[a-f0-9]{32}", pick_id):
                        self.capture_count(pick_id)
                except (OSError, http.client.HTTPException, ValueError) as error:
                    log.warning("Node-13 count request will retry (%s)", type(error).__name__)
            self.stop.wait(COUNT_POLL_SECONDS)

    def capture_count(self, pick_id):
        if self.stop.wait(COUNT_SETTLE_SECONDS):
            return
        item = self.camera.newest(timeout=FRESH_SECONDS, captured_after=time.monotonic())
        if self.stop.is_set():
            return
        path = f"/video-count/{pick_id}"
        if item is None:
            self.request("POST", f"{path}/failed")
            log.warning("Node-13 count could not capture a fresh frame")
            return
        reply = self.request("PUT", path, item[1], timeout=100, content_type="image/jpeg")
        log.info("Node-13 video count %s", reply.get("status", "submitted"))

    def publish(self):
        url = f"wss://{self.server.netloc}{NODE_PATH}/live/ws"
        try:
            with connect(url, ssl=self.tls, proxy=None, compression=None,
                         additional_headers={"Authorization": f"Bearer {self.key}"},
                         open_timeout=10, close_timeout=2, max_size=4096, max_queue=4) as ws:
                log.info("A ShelfEye viewer opened Node-13 live video")
                sequence = -1
                sent = 0
                since = time.monotonic()
                while not self.stop.is_set():
                    try:
                        status = json.loads(ws.recv(timeout=0))
                        if isinstance(status, dict) and status.get("watching") is False:
                            return
                    except TimeoutError:
                        pass
                    item = self.camera.newest(after=sequence, timeout=FRESH_SECONDS)
                    if item is None:
                        return
                    self.heartbeat()
                    # An HTTPS check-in can take time. Re-read the latest frame before sending.
                    item = self.camera.newest(after=sequence)
                    if item is None:
                        return
                    sequence, frame = item
                    started = time.monotonic()
                    ws.send(frame)
                    sent += 1
                    if started - since >= 15:
                        log.info("Node-13 upload rate %.1f frames/s", sent / (started - since))
                        sent, since = 0, started
                    self.stop.wait(max(0, self.frame_interval - (time.monotonic() - started)))
        except ConnectionClosedOK:
            pass

    def run(self):
        while not self.stop.is_set():
            if not self.camera.reachable():
                self.stop.wait(1)
                continue
            try:
                self.heartbeat()
                if self.request("GET", "/live/wait", timeout=40).get("watching") is True:
                    if self.camera.newest() is not None:
                        self.publish()
            except PermissionError as error:
                log.error("%s", error)
                return 78
            except (OSError, http.client.HTTPException, ValueError, WebSocketException) as error:
                log.warning("ShelfEye connection will retry (%s)", type(error).__name__)
                self.stop.wait(5)
        return 0


def credential(name):
    directory = os.environ.get("CREDENTIALS_DIRECTORY")
    if not directory:
        raise ValueError("Start this relay through the shelfeye-node13-relay systemd service")
    try:
        return (Path(directory) / name).read_text(encoding="ascii").strip()
    except (OSError, UnicodeError) as error:
        raise ValueError(f"Cannot read the systemd credential {name}") from error


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        server = urlsplit(os.environ.get("SHELFEYE_SERVER_URL", ""))
        if (server.scheme != "https" or not server.hostname or server.username is not None
                or server.path not in ("", "/") or server.query or server.fragment or server.port == 0):
            raise ValueError("SHELFEYE_SERVER_URL must be the HTTPS backend origin")
        ip = str(ipaddress.IPv4Address(os.environ.get("IWFCAM_IP", "")))
        board_id = os.environ.get("IWFCAM_BOARD_ID", "").upper()
        if not re.fullmatch(r"(?:[0-9A-F]{2}:){5}[0-9A-F]{2}", board_id):
            raise ValueError("IWFCAM_BOARD_ID must be the camera MAC address")
        fps = int(os.environ.get("SHELFEYE_MAX_FPS", "6"))
        if not 1 <= fps <= 15:
            raise ValueError("SHELFEYE_MAX_FPS must be between 1 and 15")
        key = credential("shelfeye-key")
        if not re.fullmatch(r"sek_[A-Za-z0-9_-]{32}", key):
            raise ValueError("Install the dedicated Node-13 camera key (sek_...)")
        session = credential("camera-session")
        if not re.fullmatch(r"[!-~]{12}", session):
            raise ValueError("Install the camera's 12-character iWFCam session credential")
    except ValueError as error:
        log.error("Configuration error: %s", error)
        return 78

    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    camera = Camera(ip, board_id, session.encode("ascii"), stop)
    relay = Relay(server, key, board_id, fps, camera, stop)
    receiver = threading.Thread(target=camera.receive, name="iwfcam-udp", daemon=True)
    counter = threading.Thread(target=relay.count_requests, name="shelf-count", daemon=True)
    receiver.start()
    counter.start()
    try:
        return relay.run()
    finally:
        stop.set()
        receiver.join(timeout=3)
        counter.join(timeout=2)


if __name__ == "__main__":
    raise SystemExit(main())

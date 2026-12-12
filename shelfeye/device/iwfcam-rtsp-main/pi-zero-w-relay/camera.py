"""Receive the local iWFCam JPEG stream without an RTSP or video decoder."""

import logging
import socket
import struct
import threading
import time

# Packet layout follows the bundled iWFCam RTSP bridge and ShelfEye ESP32 relay.
DISCOVER = b"1TEG" + struct.pack("<HHIII", 11, 12, 1, 0, 0)
PLAY = b"2TEG" + struct.pack("<HH7I", 1, 28, 1, 0, 1, 8, 0, 0, 1)
COMMAND_PORT = 10104
MAX_FRAME = 2 * 1024 * 1024
MAX_FRAGMENTS = 2048
FRESH_SECONDS = 8
log = logging.getLogger(__name__)


class Assembly:
    """Keep a bounded set of fragments for the newest frame only."""

    def __init__(self):
        self.frame_id = None
        self.parts = {}
        self.size = 0
        self.last = None
        self.finished = False

    def add(self, packet):
        if len(packet) < 24 or packet[:6] != b"2TEG\x03\x00":
            return None
        frame_id, index, size = struct.unpack_from("<HHI", packet, 16)
        if index >= MAX_FRAGMENTS or not 0 < size <= len(packet) - 24:
            return None
        end = 8 + struct.unpack_from("<H", packet, 6)[0]
        if not 24 + size <= end <= len(packet):
            end = len(packet)
        if frame_id != self.frame_id:
            if self.frame_id is not None and not 0 < (frame_id - self.frame_id) % 65536 < 32768:
                return None
            self.frame_id = frame_id
            self.parts.clear()
            self.size = 0
            self.last = None
            self.finished = False
        if self.finished or index in self.parts:
            return None
        payload = packet[end - size:end]
        self.size += size
        if self.size > MAX_FRAME:
            self.parts.clear()
            self.finished = True
            return None
        self.parts[index] = payload
        # The reference camera can append a short trailer after JPEG EOI.
        for tail_index in (index, index + 1):
            tail = self.parts.get(tail_index)
            if tail is None:
                continue
            previous = self.parts.get(tail_index - 1, b"")[-1:]
            window = (previous + tail) if len(tail) <= 16 else tail[-17:]
            if b"\xff\xd9" in window:
                self.last = tail_index
        if self.last is None or len(self.parts) <= self.last:
            return None
        if any(i not in self.parts for i in range(self.last + 1)):
            return None
        frame = b"".join(self.parts[i] for i in range(self.last + 1))
        self.parts.clear()
        self.finished = True
        end_marker = frame.rfind(b"\xff\xd9", max(2, len(frame) - 17))
        if frame.startswith(b"\xff\xd8") and end_marker >= 2:
            return frame[:end_marker + 2]
        return None


class Camera:
    def __init__(self, ip, credential, stop):
        self.ip = ip
        self.credential = credential
        self.stop = stop
        self.condition = threading.Condition()
        self.frame = None
        self.arrived = 0.0
        self.sequence = 0

    def newest(self, after=-1, timeout=0):
        with self.condition:
            def ready():
                return (self.frame is not None and self.sequence > after
                        and time.monotonic() - self.arrived < FRESH_SECONDS)

            self.condition.wait_for(lambda: ready() or self.stop.is_set(), timeout)
            if self.stop.is_set() or not ready():
                return None
            return self.sequence, self.frame

    def receive(self):
        while not self.stop.is_set():
            try:
                self.receive_session()
            except OSError as error:
                if not self.stop.is_set():
                    log.warning("Camera unavailable: %s", error)
            finally:
                with self.condition:
                    self.frame = None
                    self.condition.notify_all()
            self.stop.wait(3)

    def receive_session(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as route:
            route.connect((self.ip, COMMAND_PORT))
            local_ip = route.getsockname()[0]
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
            udp.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 512 * 1024)
            udp.bind((local_ip, 0))
            udp.settimeout(0.5)
            address = self.discover(udp)
            registration = bytearray(48)
            registration[:8] = b"1TEG" + struct.pack("<HH", 13, 40)
            struct.pack_into(">H", registration, 26, udp.getsockname()[1])
            registration[28:32] = socket.inet_aton(local_ip)
            registration[32] = 9
            registration[33:45] = self.credential
            udp.sendto(registration, address)
            assembly = Assembly()
            last_frame = time.monotonic()
            next_play = 0.0
            reported = False
            while not self.stop.is_set():
                now = time.monotonic()
                if now - last_frame >= FRESH_SECONDS:
                    raise OSError("No complete JPEG frames received")
                if now >= next_play:
                    udp.sendto(PLAY, address)
                    next_play = now + 5
                try:
                    packet, sender = udp.recvfrom(65535)
                except TimeoutError:
                    continue
                if sender[0] != self.ip:
                    continue
                frame = assembly.add(packet)
                if frame is None:
                    continue
                last_frame = time.monotonic()
                with self.condition:
                    self.frame = frame
                    self.arrived = last_frame
                    self.sequence += 1
                    self.condition.notify_all()
                if not reported:
                    log.info("Receiving complete JPEG frames from %s", self.ip)
                    reported = True

    def discover(self, udp):
        udp.sendto(DISCOVER, (self.ip, COMMAND_PORT))
        deadline = time.monotonic() + 2
        while not self.stop.is_set() and time.monotonic() < deadline:
            try:
                reply, sender = udp.recvfrom(4096)
            except TimeoutError:
                continue
            if sender[0] != self.ip or len(reply) < 36 or not reply.startswith(b"1TEG"):
                continue
            port = sender[1] if sender[1] != COMMAND_PORT else struct.unpack_from(">H", reply, 34)[0]
            if port:
                return self.ip, port
        raise OSError("No UDP session response from the camera")

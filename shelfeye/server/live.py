"""Live view, relayed through the server.

The camera can't be reached from the internet, so it comes to us instead:
  1. It keeps a request open to /live/wait, which answers as soon as someone
     opens the live view (or after WAIT_SECONDS, and it simply asks again).
  2. While someone is watching, it sends JPEG frames, either over one WebSocket
     (/live/ws, the ESP32: no request-and-reply round trip per frame; we send
     {"watching": false} when the last viewer leaves) or one POST per frame to
     /live/frame (the Pi; each reply says whether anyone is still watching).
  3. Viewers get those frames as an MJPEG stream from /stream.

Frames only live in this process's memory, so run the server with one worker.
"""
import asyncio

from fastapi import APIRouter, Depends, Header, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from pymongo.errors import PyMongoError

from auth import current_user
import picks
import wifi
from cameras import check_camera, note_contact
from request_limits import read_limited_body

WAIT_SECONDS = 25  # how long a camera's /live/wait request is held open
FIRST_FRAME_SECONDS = 120  # the camera may first finish a count in progress (up to ~2 minutes with OpenAI)
NEXT_FRAME_SECONDS = 15  # end a stream when the camera stops sending
MAX_FRAME_BYTES = 2 * 1024 * 1024
ACCESS_CHECK_SECONDS = 5

router = APIRouter(prefix="/api/nodes/{node_id}")


class Channel:
    """One camera's live view: its latest frame and who is watching."""

    def __init__(self):
        self.frame = None
        self.frame_number = 0
        self.new_frame = asyncio.Condition()
        self.viewers = 0
        self.watched = asyncio.Event()  # set while anyone is watching


_channels: dict[str, Channel] = {}


def _channel(node_id):
    if node_id not in _channels:
        _channels[node_id] = Channel()
    return _channels[node_id]


@router.get("/live/wait")
async def wait_for_viewer(node_id: str, authorization: str = Header("")):
    """Camera side: returns once someone wants to watch, or after WAIT_SECONDS."""
    check_camera(node_id, authorization)
    channel = _channel(node_id)
    pick = picks.take_pending(node_id)  # one sent while the camera was away
    new_wifi = wifi.take_for_board(node_id)
    if not pick and not new_wifi and not channel.viewers:
        # Wake up for whichever comes first: a viewer, or a pick event (picks.py).
        waits = [asyncio.ensure_future(channel.watched.wait()), asyncio.ensure_future(picks.signal(node_id).wait())]
        try:
            await asyncio.wait(waits, timeout=WAIT_SECONDS, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for w in waits:
                w.cancel()
        pick = picks.take_pending(node_id)
        new_wifi = wifi.take_for_board(node_id)
    reply = {"watching": channel.viewers > 0, "count": bool(pick)}
    if pick:
        reply["pick"] = {"id": pick["id"], "source": pick["source"]}
    if new_wifi:
        reply["wifi"] = new_wifi  # a new network to switch to (Settings page, wifi.py)
    return reply


@router.post("/live/frame")
async def post_frame(node_id: str, request: Request, authorization: str = Header("")):
    """Camera side: one JPEG frame. The reply says whether to keep sending."""
    check_camera(node_id, authorization)
    frame = await read_limited_body(request, MAX_FRAME_BYTES)
    if not frame.startswith(b"\xff\xd8"):
        raise HTTPException(status_code=400, detail="Send one JPEG frame")
    channel = _channel(node_id)
    await _publish(channel, frame)
    return {"watching": channel.viewers > 0}


async def _publish(channel, frame):
    if channel.viewers:
        async with channel.new_frame:
            channel.frame = frame
            channel.frame_number += 1
            channel.new_frame.notify_all()


@router.websocket("/live/ws")
async def frames_socket(websocket: WebSocket, node_id: str):
    """Camera side: JPEG frames as binary messages over one connection."""
    authorization = websocket.headers.get("authorization", "")
    try:
        await run_in_threadpool(check_camera, node_id, authorization)
    except HTTPException:
        await websocket.close(code=1008)  # policy violation: bad device token
        return
    await websocket.accept()
    channel = _channel(node_id)
    clock = asyncio.get_running_loop().time
    next_check = clock() + ACCESS_CHECK_SECONDS
    try:
        while True:
            try:
                message = await asyncio.wait_for(websocket.receive(), NEXT_FRAME_SECONDS)
            except asyncio.TimeoutError:
                break  # the camera stopped sending
            if message["type"] == "websocket.disconnect":
                return
            frame = message.get("bytes")
            if clock() >= next_check:
                try:
                    await run_in_threadpool(check_camera, node_id, authorization)
                except (HTTPException, PyMongoError):
                    await websocket.close(code=1008)
                    return
                next_check = clock() + ACCESS_CHECK_SECONDS
            if frame and len(frame) > MAX_FRAME_BYTES:
                await websocket.close(code=1009)
                return
            note_contact(node_id)  # streaming, so not polling /live/wait: still online
            if frame and frame.startswith(b"\xff\xd8"):
                await _publish(channel, frame)
            if not channel.viewers:
                await websocket.send_json({"watching": False})
                break
        await websocket.close()
    except WebSocketDisconnect:
        pass


@router.get("/stream", dependencies=[Depends(current_user)])
async def stream(node_id: str):
    """Viewer side: an MJPEG stream of the frames the camera uploads."""
    async def frames():
        channel = _channel(node_id)
        channel.viewers += 1
        channel.watched.set()
        seen = channel.frame_number  # don't show a frame left over from an earlier session
        timeout = FIRST_FRAME_SECONDS
        try:
            while True:
                async with channel.new_frame:
                    try:
                        await asyncio.wait_for(
                            channel.new_frame.wait_for(lambda: channel.frame_number != seen), timeout
                        )
                    except asyncio.TimeoutError:
                        return
                    seen, frame = channel.frame_number, channel.frame
                yield (
                    b"--FRAME\r\nContent-Type: image/jpeg\r\nContent-Length: "
                    + str(len(frame)).encode()
                    + b"\r\n\r\n"
                    + frame
                    + b"\r\n"
                )
                timeout = NEXT_FRAME_SECONDS
        finally:
            channel.viewers -= 1
            if channel.viewers == 0:
                channel.watched.clear()
                channel.frame = None

    return StreamingResponse(
        frames(),
        media_type="multipart/x-mixed-replace; boundary=FRAME",
        headers={"Cache-Control": "no-cache, no-store", "X-Accel-Buffering": "no"},
    )

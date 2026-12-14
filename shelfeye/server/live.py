"""Live view, relayed through the server.

The camera can't be reached from the internet, so it comes to us instead:
  1. It keeps a request open to /live/wait, which answers as soon as someone
     opens the live view (or after WAIT_SECONDS, and it simply asks again).
  2. While someone is watching, it sends JPEG frames, either over one WebSocket
     (/live/ws, the ESP32: no request-and-reply round trip per frame; we send
     {"watching": false} when the last viewer leaves) or one POST per frame to
     /live/frame (the Pi; each reply says whether anyone is still watching).
  3. Viewers get those frames as an event stream or MJPEG from /stream.

Frames only live in this process's memory, so run the server with one worker.
"""
import asyncio
from base64 import b64encode
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from pymongo.errors import PyMongoError

from auth import COOKIE_NAME, current_user
import picks
import wifi
from cameras import check_camera, note_contact
from db import database
from request_limits import read_limited_body
from viewing_access import node_viewer, require_view

WAIT_SECONDS = 25  # how long a camera's /live/wait request is held open
FIRST_FRAME_SECONDS = 120  # the camera may first finish a count in progress (up to ~2 minutes with OpenAI)
NEXT_FRAME_SECONDS = 15  # end a stream when the camera stops sending
MAX_FRAME_BYTES = 2 * 1024 * 1024
ACCESS_CHECK_SECONDS = 5
VIEWER_STREAM_SECONDS = 45  # renew before the hosted dashboard's proxy times out
VIEWER_KEEPALIVE_SECONDS = 5
VIEWER_RECONNECT_SECONDS = 3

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


def check_viewing_session(node_id, session):
    require_view(database(), current_user(session), node_id)


@router.get("/stream", dependencies=[Depends(node_viewer)])
async def stream(node_id: str, request: Request, format: Literal["mjpeg", "events"] = "mjpeg"):
    """Viewer side: stream the frames the camera uploads."""
    events = format == "events"
    session = request.cookies.get(COOKIE_NAME)

    async def frames():
        channel = _channel(node_id)
        loop = asyncio.get_running_loop()
        channel.viewers += 1
        channel.watched.set()
        seen = channel.frame_number  # don't show a frame left over from an earlier session
        frame_deadline = loop.time() + FIRST_FRAME_SECONDS
        end = loop.time() + VIEWER_STREAM_SECONDS if events else float("inf")
        next_access_check = loop.time() + ACCESS_CHECK_SECONDS

        def viewer_left():
            channel.viewers -= 1
            if channel.viewers == 0:
                channel.watched.clear()
                channel.frame = None

        try:
            if events:
                yield b"retry: 1000\n: connected\n\n"
            while True:
                now = loop.time()
                if now >= min(frame_deadline, end):
                    return
                remaining = max(0, min(frame_deadline, end, next_access_check) - now)
                timeout = min(remaining, VIEWER_KEEPALIVE_SECONDS) if events else remaining
                frame = None
                async with channel.new_frame:
                    try:
                        await asyncio.wait_for(
                            channel.new_frame.wait_for(lambda: channel.frame_number != seen), timeout
                        )
                    except asyncio.TimeoutError:
                        pass
                    else:
                        seen, frame = channel.frame_number, channel.frame
                if loop.time() >= next_access_check:
                    try:
                        await run_in_threadpool(check_viewing_session, node_id, session)
                    except HTTPException as error:
                        if events and error.status_code in (401, 403):
                            reason = b"signed-out" if error.status_code == 401 else b"denied"
                            yield b"event: access-ended\ndata: " + reason + b"\n\n"
                        return
                    except PyMongoError:
                        return  # do not send frames when authorization cannot be confirmed
                    next_access_check = loop.time() + ACCESS_CHECK_SECONDS
                if frame is None:
                    if events and loop.time() < min(frame_deadline, end):
                        yield b": waiting\n\n"
                    continue
                frame_deadline = loop.time() + NEXT_FRAME_SECONDS
                if events:
                    yield b"event: frame\ndata: " + b64encode(frame) + b"\n\n"
                else:
                    yield (
                        b"--FRAME\r\nContent-Type: image/jpeg\r\nContent-Length: "
                        + str(len(frame)).encode()
                        + b"\r\n\r\n"
                        + frame
                        + b"\r\n"
                    )
        finally:
            # Keep the producer running across short browser reconnects.
            if events:
                loop.call_later(VIEWER_RECONNECT_SECONDS, viewer_left)
            else:
                viewer_left()

    return StreamingResponse(
        frames(),
        media_type="text/event-stream" if events else "multipart/x-mixed-replace; boundary=FRAME",
        headers={"Cache-Control": "private, no-store, no-transform", "X-Accel-Buffering": "no"},
    )

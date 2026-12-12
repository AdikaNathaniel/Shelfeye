"""ShelfEye server: receives readings from shelf cameras and serves them to the dashboard API.

Run with:
    SHELFEYE_DEVICE_TOKEN=change-me MONGODB_URI=mongodb+srv://... uvicorn app:app --host 0.0.0.0 --port 8000
"""
import logging
from datetime import datetime, timezone

from fastapi import Depends, FastAPI, Header, Request, Response
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from pymongo import ASCENDING, DESCENDING, UpdateOne
from pymongo.errors import PyMongoError

from assistant import router as assistant_router
from auth import current_user, router as auth_router
from cameras import board_clash, camera_names, check_camera, is_online, last_contact, device_router as camera_device_router, router as cameras_router
from db import api_doc, database
from camera_numbers import CameraNumberPaths, make_sure_numbered, numbers_for
from firewall import router as firewall_router
from live import router as live_router
from picks import router as picks_router, take_pending
from wifi import device_router as wifi_device_router, router as wifi_router, take_for_board as take_wifi
from password_reset import router as password_reset_router
from settings import read_settings, router as settings_router
from shelves import router as shelves_router
from snapshots import record_reading, router as snapshots_router

log = logging.getLogger("uvicorn.error")


class Item(BaseModel):
    name: str
    count: int
    label_text: str = ""


class Change(BaseModel):
    name: str
    previous: int
    current: int
    delta: int


class Reading(BaseModel):
    reading_id: str
    captured_at: str
    image: str = ""
    items: list[Item]
    changes: list[Change] = []
    # Which parts of the picture changed since the last counted photo:
    # grid_w x grid_h cells, row by row, "1" = changed. Empty if unknown.
    changed_grid: str = ""
    grid_w: int = 0
    grid_h: int = 0


class Heartbeat(BaseModel):
    live_view: bool = False  # the camera relays its live view through this server
    # Its fast local view (same Wi-Fi only), if it has one: address on its own network and link key.
    local_ip: str = ""
    local_view_key: str = ""
    wifi_ssid: str = ""  # the Wi-Fi network it's on now


app = FastAPI(title="ShelfEye")
app.add_middleware(CameraNumberPaths)  # /api/nodes/1/... works the same as /api/nodes/<camera ID>/...
app.include_router(auth_router)
app.include_router(camera_device_router)  # before the dashboard's camera routes, so /enroll isn't taken for an ID
app.include_router(cameras_router)
app.include_router(shelves_router)
app.include_router(settings_router)
app.include_router(firewall_router)
app.include_router(live_router)
app.include_router(picks_router)
app.include_router(wifi_router)
app.include_router(wifi_device_router)
app.include_router(password_reset_router)
app.include_router(assistant_router)
app.include_router(snapshots_router)


@app.middleware("http")
async def reject_cross_site_writes(request: Request, call_next):
    if (request.url.path.startswith("/api/") and request.method in {"POST", "PUT", "PATCH", "DELETE"}
            and request.headers.get("sec-fetch-site") == "cross-site"):
        return JSONResponse(status_code=403, content={"detail": "Cross-site request denied"})
    return await call_next(request)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    if request.url.path.startswith("/api/auth/"):
        return JSONResponse(status_code=422, content={"detail": "Check the account fields and try again"})
    return await request_validation_exception_handler(request, exc)


@app.exception_handler(PyMongoError)
def database_unavailable(request: Request, exc: PyMongoError):
    log.error("MongoDB error on %s: %s", request.url.path, exc)
    # 503 tells the cameras to keep the reading and retry later.
    return JSONResponse(status_code=503, content={"detail": "Can't reach the database right now. Please try again."})


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@app.post("/api/nodes/{node_id}/heartbeat")
def post_heartbeat(node_id: str, heartbeat: Heartbeat, authorization: str = Header(""), x_board_id: str = Header("")):
    check_camera(node_id, authorization, x_board_id)
    db = database()
    try:
        make_sure_numbered(node_id, db)  # Camera 1, 2, 3, ... (camera_numbers.py)
    except Exception:  # numbering must never block a check-in
        log.exception("Couldn't number camera %s", node_id)
    db.nodes.update_one(
        {"_id": node_id},
        {"$set": {"last_seen": now_iso(), "live_view": heartbeat.live_view,
                  "local_ip": heartbeat.local_ip, "local_view_key": heartbeat.local_view_key,
                  **({"wifi_ssid": heartbeat.wifi_ssid[:32]} if heartbeat.wifi_ssid else {})}},
        upsert=True,
    )
    # The camera applies these, so dashboard changes reach it within one heartbeat.
    # A waiting pick event goes too, for cameras that don't keep /live/wait open.
    pick = take_pending(node_id)
    reply = {"status": "ok", "settings": read_settings(db), "count": bool(pick)}
    numbered = db.camera_numbers.find_one({"_id": node_id}, {"number": 1})
    if numbered:
        reply["number"] = numbered["number"]  # the board names itself "Node-<number>" on Wi-Fi
    new_wifi = take_wifi(node_id)  # for cameras that don't keep /live/wait open
    if new_wifi:
        reply["wifi"] = new_wifi
    return reply


@app.post("/api/nodes/{node_id}/readings")
def post_reading(node_id: str, reading: Reading, authorization: str = Header(""), x_board_id: str = Header("")):
    check_camera(node_id, authorization, x_board_id)
    db = database()
    if db.readings.find_one({"_id": reading.reading_id}, {"_id": 1}):
        return {"status": "duplicate"}  # device retried a reading we already have

    # Every write below can safely be repeated, so if one fails part-way the
    # device just sends the reading again and it completes.
    # Each reading is a full snapshot of the shelf, so it replaces the node's inventory.
    names = [i.name for i in reading.items]
    if reading.items:
        db.inventory.bulk_write([
            UpdateOne(
                {"node_id": node_id, "name": i.name},
                {"$set": {"count": i.count, "label_text": i.label_text, "updated_at": reading.captured_at}},
                upsert=True,
            )
            for i in reading.items
        ])
    db.inventory.delete_many({"node_id": node_id, "name": {"$nin": names}})
    if reading.changes:
        db.events.bulk_write([
            UpdateOne(
                {"_id": f"{reading.reading_id}:{c.name}"},
                {"$set": {"node_id": node_id, **c.model_dump(), "captured_at": reading.captured_at}},
                upsert=True,
            )
            for c in reading.changes
        ])
    record_reading(db, node_id, reading)  # red "taken" marks for the Shelf view page
    received_at = now_iso()
    db.nodes.update_one({"_id": node_id}, {"$set": {"last_seen": received_at}}, upsert=True)
    db.readings.update_one(
        {"_id": reading.reading_id},
        {"$set": {"node_id": node_id, "captured_at": reading.captured_at, "image": reading.image,
                  "received_at": received_at}},
        upsert=True,
    )
    return {"status": "ok"}


@app.get("/api/inventory", dependencies=[Depends(current_user)])
def get_inventory():
    rows = database().inventory.find().sort([("node_id", ASCENDING), ("name", ASCENDING)])
    return [api_doc(row) for row in rows]


@app.get("/api/events", dependencies=[Depends(current_user)])
def get_events(limit: int = 50):
    rows = database().events.find().sort([("captured_at", DESCENDING), ("_id", ASCENDING)]).limit(max(1, min(limit, 500)))
    return [api_doc(row, id_field="id") for row in rows]


@app.get("/api/nodes", dependencies=[Depends(current_user)])
def get_nodes(response: Response):
    """Every camera: the ones added on the Cameras page (even before their first
    check-in) and the ones reporting with the shared token that haven't been added."""
    db = database()
    response.headers["Cache-Control"] = "private, no-store"
    added = camera_names(db)
    rows = {row["_id"]: row for row in db.nodes.find()}
    for node_id in added:
        rows.setdefault(node_id, {"_id": node_id})
    # Oldest first, so cameras that are numbered here for the first time keep their order.
    try:
        numbers = numbers_for(rows, db, order_key=lambda n: (added.get(n, {}).get("created_at") or "~", n))
    except Exception:  # the camera list must still load without numbers
        log.exception("Couldn't number the cameras")
        numbers = {}
    return [
        {
            "node_id": node_id,
            "number": numbers.get(node_id),  # Permanent and never reused
            "node_label": f"Node-{numbers[node_id]}" if node_id in numbers else None,
            "name": added[node_id]["name"] if node_id in added else "",
            "added": node_id in added,
            "auto_added": bool(added.get(node_id, {}).get("auto")),  # added itself on its first start-up
            "added_at": added.get(node_id, {}).get("created_at", ""),
            "last_seen": row.get("last_seen") or "",
            "last_contact": last_contact(row),  # latest time it reached the server at all
            "online": is_online(row),
            "last_pick": row.get("last_pick"),  # the latest pick event sent to it, or None  # worked out here, so the browser's clock doesn't matter
            "live_view": bool(row.get("live_view")),
            "local_ip": row.get("local_ip") or "",
            "local_view_url": local_view_url(row),
            "board_id": row.get("board_id") or "",
            "board_clash": board_clash(row),
            "wifi_ssid": row.get("wifi_ssid") or "",  # the Wi-Fi network it's on
        }
        for node_id, row in sorted(rows.items(), key=lambda kv: (numbers.get(kv[0]) or 10**9, str(kv[0])))
    ]


def local_view_url(row):
    """The camera's own video page, reachable only from its Wi-Fi network."""
    ip, key = row.get("local_ip"), row.get("local_view_key")
    if not ip or not key or not all(part.isdigit() for part in ip.split(".")):
        return ""
    return f"http://{ip}/?key={key}"

"""Cameras: one board (ESP32 or Pi) per shelf, each kept apart from the others.

Boards add themselves: on its first start-up a board calls /api/cameras/enroll
with the shared device token and its hardware ID (MAC address). The server makes
a camera for that board, with its own camera ID and key, and the board keeps the
key in its own memory. If the ID it asks for is already used by another board, it
gets a different one, so two boards never mix even if they were set up with the
same settings file. The camera just appears on the dashboard's Cameras page.

A camera can also be added by hand on the Cameras page. That creates its camera ID
(what the board sends as SHELFEYE_NODE_ID) and its own secret key
(SHELFEYE_CAMERA_KEY). From then on the server only accepts data for that
camera ID with that key, so a board can never write into another camera's
counts, photos or live view, even by a typo in its ID.

Boards that haven't been added yet still work with the shared
SHELFEYE_DEVICE_TOKEN (that's how older set-ups keep running); they show on
the Cameras page as "not added yet" until someone adds them.

Each board also sends its own hardware ID (its MAC address) in an X-Board-Id
header. If two different boards report under one camera ID, the camera is
flagged so the dashboard can warn about it.

Collection `cameras`: {_id: camera ID, name, key_hash, created_at, key_created_at,
                       board_id (the board it belongs to, once known), auto (added itself)}
"""
import hashlib
import logging
import re
import secrets
import time
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel
from pymongo.errors import DuplicateKeyError

import auth
import camera_numbers
from auth import require_access_admin
from db import database

log = logging.getLogger("uvicorn.error")
router = APIRouter(prefix="/api/cameras", dependencies=[Depends(require_access_admin)])
device_router = APIRouter(prefix="/api/cameras")  # for the boards themselves

ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
BOARD_PATTERN = re.compile(r"^[0-9A-F]{2}(:[0-9A-F]{2}){5}$")  # a MAC address
KEY_PREFIX = "sek_"
CLASH_MINUTES = 15   # two boards seen under one camera ID within this long: a clash...
CLASH_SHOWN_HOURS = 2  # ...and the warning stays this long after the last time it happened


def _now():
    return datetime.now(timezone.utc)


def _hash(key):
    return hashlib.sha256(key.encode()).hexdigest()


def _new_key():
    return KEY_PREFIX + secrets.token_urlsafe(24)


# ---------- the boards' side ----------

def check_trigger(node_id, authorization):
    """For pick events sent by other devices (a sensor, a till, a script): the shared
    device token or this camera's own key. Unlike check_camera it doesn't count as
    the camera being online, since it isn't the camera calling."""
    token = authorization[7:] if authorization.startswith("Bearer ") else ""
    if not token:
        raise HTTPException(status_code=401, detail="Send the device token or the camera's key as a Bearer token")
    if auth.DEVICE_TOKEN and secrets.compare_digest(token, auth.DEVICE_TOKEN):
        return
    camera = database().cameras.find_one({"_id": node_id}, {"key_hash": 1})
    if not camera or not secrets.compare_digest(_hash(token), camera["key_hash"]):
        raise HTTPException(status_code=401, detail="Wrong token for this camera")


def check_camera(node_id, authorization, board_id=""):
    """For routes the boards call: is this request allowed to act as `node_id`?

    An added camera needs its own key; a camera that hasn't been added yet needs
    the shared device token. Records which board is using the camera ID."""
    token = authorization[7:] if authorization.startswith("Bearer ") else ""
    db = database()
    camera = db.cameras.find_one({"_id": node_id}, {"key_hash": 1})
    if camera:
        if not token or not secrets.compare_digest(_hash(token), camera["key_hash"]):
            raise HTTPException(status_code=401, detail="Wrong camera key for this camera ID")
    else:
        auth.check_device_token(authorization)
    note_contact(node_id)
    if board_id:
        board_id = board_id.strip().upper()[:40]
        _note_board(db, node_id, board_id)
        if camera:  # a camera added by hand belongs to the first board that uses its key
            db.cameras.update_one({"_id": node_id, "board_id": {"$exists": False}}, {"$set": {"board_id": board_id}})


# Online / offline. A board with live view keeps a request open to the server all
# the time (re-sent every WAIT_SECONDS in live.py), so silence for a little over a
# minute means it's off or lost its connection. Boards without it (a Pi, or live
# view turned off) only check in every 5 minutes, so they get longer.
ONLINE_SECONDS_LIVE = 90
ONLINE_SECONDS_HEARTBEAT = 7 * 60
CONTACT_WRITE_SECONDS = 15  # write last_contact at most this often per camera
_contact_written: dict[str, float] = {}


def note_contact(node_id):
    """Remembers that this camera just reached the server."""
    now = time.monotonic()
    if now - _contact_written.get(node_id, -1e9) < CONTACT_WRITE_SECONDS:
        return
    _contact_written[node_id] = now
    database().nodes.update_one({"_id": node_id}, {"$set": {"last_contact": _now().isoformat(timespec="seconds")}},
                                upsert=True)


def last_contact(node):
    """The latest time the camera reached the server, as an ISO string ("" if never)."""
    return max(node.get("last_contact") or "", node.get("last_seen") or "")


def is_online(node):
    contact = last_contact(node)
    if not contact:
        return False
    limit = ONLINE_SECONDS_LIVE if node.get("live_view") else ONLINE_SECONDS_HEARTBEAT
    seen = datetime.fromisoformat(contact)
    if seen.tzinfo is None:
        seen = seen.replace(tzinfo=timezone.utc)
    return (_now() - seen).total_seconds() <= limit


def _note_board(db, node_id, board_id):
    """Remembers the board behind a camera ID, and notices a second one."""
    node = db.nodes.find_one({"_id": node_id}, {"board_id": 1, "board_seen": 1}) or {}
    now = _now()
    update = {"board_id": board_id, "board_seen": now.isoformat(timespec="seconds")}
    previous, seen = node.get("board_id"), node.get("board_seen")
    if previous and previous != board_id and seen and now - datetime.fromisoformat(seen) < timedelta(minutes=CLASH_MINUTES):
        update["board_clash"] = {"boards": sorted([previous, board_id]), "at": update["board_seen"]}
    db.nodes.update_one({"_id": node_id}, {"$set": update}, upsert=True)


def board_clash(node):
    """The two boards using one camera ID, if that happened recently."""
    clash = node.get("board_clash")
    if clash and _now() - datetime.fromisoformat(clash["at"]) < timedelta(hours=CLASH_SHOWN_HOURS):
        return clash["boards"]
    return []


def camera_names(db):
    return {c["_id"]: c for c in db.cameras.find({}, {"key_hash": 0, "firewall": 0, "media_viewers": 0})}


class Enrolment(BaseModel):
    board_id: str          # the board's MAC address
    node_id: str = ""      # the camera ID in its settings file, if it has one


def _number_or_none(node_id, db):
    """The camera's number. A problem with numbering must never stop a camera from
    being added: it's logged, the reply has no number, and the camera is numbered
    at its next check-in (camera_numbers.make_sure_numbered)."""
    try:
        return camera_numbers.ensure_number(node_id, db)
    except Exception:
        log.exception("Couldn't give camera %s a number yet", node_id)
        return None


def _id_free(db, node_id, board_id):
    """Can this board have this camera ID? Not if another board has it, or reports under it."""
    camera = db.cameras.find_one({"_id": node_id}, {"board_id": 1, "auto": 1})
    if camera:
        # A camera added by hand that no board has used yet can be claimed by ID.
        return not camera.get("board_id") and not camera.get("auto") and not db.nodes.find_one({"_id": node_id}, {"_id": 1})
    node = db.nodes.find_one({"_id": node_id}, {"board_id": 1, "board_seen": 1}) or {}
    other = node.get("board_id")
    return not other or other == board_id


@device_router.post("/enroll")
def enroll(body: Enrolment, authorization: str = Header("")):
    """A board adds itself (or, if its key was lost or replaced, gets a new one).
    Returns its camera ID, name and key."""
    auth.check_device_token(authorization)
    board_id = body.board_id.strip().upper()
    if not BOARD_PATTERN.match(board_id):
        raise HTTPException(status_code=400, detail="board_id must be the board's MAC address")
    db = database()
    key = _new_key()
    now = _now().isoformat(timespec="seconds")

    mine = db.cameras.find_one({"board_id": board_id})
    if mine:  # this board was added before: a new key, same camera
        db.cameras.update_one({"_id": mine["_id"]}, {"$set": {"key_hash": _hash(key), "key_created_at": now}})
        return {"node_id": mine["_id"], "name": mine["name"], "key": key,
                "number": _number_or_none(mine["_id"], db)}

    tail = board_id.replace(":", "")[-4:].lower()
    wanted = body.node_id.strip().lower()
    # All-digit IDs are kept for camera numbers (/api/nodes/1/... means Camera 1).
    wanted = wanted if ID_PATTERN.match(wanted) and not wanted.isdigit() else ""
    base = wanted or f"camera-{tail}"
    candidates = [base, f"{base}-{tail}"] + [f"{base}-{tail}-{n}" for n in range(2, 50)]
    for node_id in candidates:
        if not _id_free(db, node_id, board_id):
            continue
        existing = db.cameras.find_one({"_id": node_id}, {"name": 1})
        # Named after its camera ID, so a board that got a different ID than it asked for is told apart.
        name = existing["name"] if existing else (node_id if wanted else f"Camera {tail.upper()}")
        try:
            db.cameras.update_one(
                {"_id": node_id},
                {"$set": {"key_hash": _hash(key), "key_created_at": now, "board_id": board_id},
                 "$setOnInsert": {"name": name, "created_at": now, "auto": True}},
                upsert=True,
            )
        except DuplicateKeyError:
            continue  # another board took it a moment ago
        return {"node_id": node_id, "name": name, "key": key, "number": _number_or_none(node_id, db)}
    raise HTTPException(status_code=409, detail="Couldn't find a free camera ID for this board")


# ---------- the dashboard's side ----------

class NewCamera(BaseModel):
    name: str
    node_id: str = ""  # optional: an ID the board already uses (e.g. adding a camera that's already reporting)


class CameraChanges(BaseModel):
    name: str


def _clean_name(name):
    name = name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Please give the camera a name")
    if len(name) > 60:
        raise HTTPException(status_code=400, detail="Please use a shorter name (up to 60 characters)")
    return name


def _suggest_id(db, name):
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:30] or "camera"
    if base.isdigit():  # all-digit IDs are kept for camera numbers
        base = f"camera-{base}"
    taken = set(db.cameras.distinct("_id")) | set(db.nodes.distinct("_id"))
    if base not in taken:
        return base
    n = 2
    while f"{base}-{n}" in taken:
        n += 1
    return f"{base}-{n}"


@router.post("", status_code=201)
def add_camera(body: NewCamera):
    """Adds a camera. The key is only ever shown in this reply."""
    db = database()
    name = _clean_name(body.name)
    node_id = body.node_id.strip().lower() or _suggest_id(db, name)
    if not ID_PATTERN.match(node_id) or node_id.isdigit():
        raise HTTPException(status_code=400, detail="Camera IDs use lowercase letters, numbers and dashes (up to 40), "
                                                    "and can't be only digits (those are camera numbers)")
    if db.cameras.find_one({"_id": node_id}, {"_id": 1}):
        raise HTTPException(status_code=409, detail="A camera with this ID has already been added")
    key = _new_key()
    now = _now().isoformat(timespec="seconds")
    db.cameras.insert_one({"_id": node_id, "name": name, "key_hash": _hash(key), "created_at": now, "key_created_at": now})
    return {"node_id": node_id, "name": name, "key": key, "number": _number_or_none(node_id, db)}


@router.patch("/{node_id}")
def rename_camera(node_id: str, body: CameraChanges):
    db = database()
    name = _clean_name(body.name)
    if not db.cameras.update_one({"_id": node_id}, {"$set": {"name": name}}).matched_count:
        raise HTTPException(status_code=404, detail="No such camera")
    return {"node_id": node_id, "name": name}


@router.post("/{node_id}/key")
def new_key(node_id: str):
    """A new key for the camera; the old one stops working at once."""
    db = database()
    key = _new_key()
    result = db.cameras.update_one(
        {"_id": node_id}, {"$set": {"key_hash": _hash(key), "key_created_at": _now().isoformat(timespec="seconds")}}
    )
    if not result.matched_count:
        raise HTTPException(status_code=404, detail="No such camera")
    return {"node_id": node_id, "key": key}


@router.delete("/{node_id}")
def remove_camera(node_id: str):
    """Removes the camera and what it shows now (status, counts, shelf photos and
    marks). Its past stock changes stay in Activity. Its key stops working."""
    db = database()
    removed = db.cameras.delete_one({"_id": node_id, "firewall.agent_key_hash": {"$exists": False}})
    if not removed.deleted_count and db.cameras.find_one(
            {"_id": node_id, "firewall.agent_key_hash": {"$exists": True}}, {"_id": 1}):
        raise HTTPException(status_code=409, detail="A firewall administrator must unpair the Windows service first")
    found = removed.deleted_count + db.nodes.delete_one({"_id": node_id}).deleted_count
    if not found:
        raise HTTPException(status_code=404, detail="No such camera")
    for collection in ("inventory", "photos", "marks", "removals"):
        db[collection].delete_many({"node_id": node_id})
    db.shelves.update_many({"node_id": node_id}, {"$set": {"node_id": None}})
    camera_numbers.forget(node_id, db)  # the number isn't given to another camera
    return {"status": "ok"}

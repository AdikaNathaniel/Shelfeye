"""Cameras: one board (ESP32 or Pi) per shelf, each kept apart from the others.

A camera is added on the dashboard's Cameras page. That creates its camera ID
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

Collection `cameras`: {_id: camera ID, name, key_hash, created_at, key_created_at}
"""
import hashlib
import re
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

import auth
from auth import current_user
from db import database

router = APIRouter(prefix="/api/cameras", dependencies=[Depends(current_user)])

ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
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
    if board_id:
        _note_board(db, node_id, board_id.strip()[:40])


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
    return {c["_id"]: c for c in db.cameras.find({}, {"key_hash": 0})}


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
    if not ID_PATTERN.match(node_id):
        raise HTTPException(status_code=400, detail="Camera IDs use lowercase letters, numbers and dashes (up to 40)")
    if db.cameras.find_one({"_id": node_id}, {"_id": 1}):
        raise HTTPException(status_code=409, detail="A camera with this ID has already been added")
    key = _new_key()
    now = _now().isoformat(timespec="seconds")
    db.cameras.insert_one({"_id": node_id, "name": name, "key_hash": _hash(key), "created_at": now, "key_created_at": now})
    return {"node_id": node_id, "name": name, "key": key}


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
    found = db.cameras.delete_one({"_id": node_id}).deleted_count + db.nodes.delete_one({"_id": node_id}).deleted_count
    if not found:
        raise HTTPException(status_code=404, detail="No such camera")
    for collection in ("inventory", "photos", "marks", "removals"):
        db[collection].delete_many({"node_id": node_id})
    db.shelves.update_many({"node_id": node_id}, {"$set": {"node_id": None}})
    return {"status": "ok"}

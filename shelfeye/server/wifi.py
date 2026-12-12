"""Changing the Wi-Fi network a shelf camera uses, from the dashboard's Settings page.

1. Someone enters a network name and password and picks the cameras
   (POST /api/wifi). One update is stored per camera.
2. The camera gets it within seconds, in the reply to its open /live/wait request
   (live.py), or with its next 5-minute check-in. The password is deleted from the
   database as soon as it's handed over, so it's only stored while it waits.
3. The camera tries the new network for about 30 s and checks it can reach this
   server from there. Only then does it keep it. If not (wrong password, network
   not in range, no internet), it goes back to the network it was on. Either way
   it reports the result (POST /api/nodes/{id}/wifi/result).
   The network in the board's settings file (.env) always stays as a fallback,
   so a mistake here can't leave the camera unreachable for good.

Collection `wifi_updates`: {_id: camera ID, id, ssid, password (only while pending),
                            status: pending|sent|applied|failed, error,
                            requested_at, requested_by, sent_at, finished_at}
"""
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel

import camera_numbers
import picks
from auth import current_user, require_access_admin
from cameras import camera_names, check_camera, is_online
from db import database

router = APIRouter(prefix="/api/wifi")
device_router = APIRouter(prefix="/api/nodes/{node_id}/wifi")

NO_ANSWER_MINUTES = 3  # handed over, but no result after this long: say so


def _now():
    return datetime.now(timezone.utc)


def _iso(dt):
    return dt.isoformat(timespec="seconds")


def wifi_update_status(update):
    """The status shown on the dashboard, including expired delivery attempts."""
    status = update["status"]
    if status == "sent" and update.get("sent_at") and \
            _now() - datetime.fromisoformat(update["sent_at"]) > timedelta(minutes=NO_ANSWER_MINUTES):
        return "no_answer"
    return status


def _public(update):
    """An update as the dashboard sees it: never the password."""
    if not update:
        return None
    return {
        "id": update["id"], "ssid": update["ssid"], "status": wifi_update_status(update), "error": update.get("error", ""),
        "requested_at": update.get("requested_at", ""), "requested_by": update.get("requested_by", ""),
        "finished_at": update.get("finished_at", ""),
    }


# ---------- the dashboard's side ----------

class WifiChange(BaseModel):
    ssid: str
    password: str = ""                # empty for an open network
    node_ids: list[str] = []          # camera IDs or numbers; empty = every camera


@router.get("")
def list_wifi(user=Depends(current_user)):
    """Per camera: the network it's on now, and the latest change sent to it."""
    db = database()
    names = camera_names(db)
    nodes = {n["_id"]: n for n in db.nodes.find()}
    updates = {u["_id"]: u for u in db.wifi_updates.find()}
    ids = set(nodes) | set(names)
    try:
        numbers = camera_numbers.numbers_for(ids, db, order_key=lambda n: (names.get(n, {}).get("created_at") or "~", n))
    except Exception:  # the list must still load without numbers
        numbers = {}
    rows = []
    for node_id in sorted(ids, key=lambda n: (numbers.get(n) or 10**9, str(n))):
        node = nodes.get(node_id, {"_id": node_id})
        rows.append({
            "node_id": node_id,
            "number": numbers.get(node_id),
            "name": names.get(node_id, {}).get("name", "") or node_id,
            "online": is_online(node),
            "current_ssid": node.get("wifi_ssid", ""),
            "update": _public(updates.get(node_id)),
        })
    return rows


@router.post("", status_code=202)
def change_wifi(body: WifiChange, user=Depends(require_access_admin)):
    ssid = body.ssid.strip()
    if not 1 <= len(ssid.encode()) <= 32:
        raise HTTPException(status_code=400, detail="Enter the Wi-Fi name (up to 32 characters).")
    if body.password and not 8 <= len(body.password) <= 63:
        raise HTTPException(status_code=400, detail="Wi-Fi passwords are 8 to 63 characters (leave it empty for an open network).")
    db = database()
    known = set(db.nodes.distinct("_id")) | set(camera_names(db))
    # Camera numbers ("1") work as well as camera IDs ("shelf-2").
    targets = [camera_numbers.node_id_for(n.strip(), db) or n.strip() for n in body.node_ids if n.strip()] or sorted(known)
    unknown = [n for n in targets if n not in known]
    if unknown:
        raise HTTPException(status_code=404, detail=f"No camera called {unknown[0]!r}")
    if not targets:
        raise HTTPException(status_code=400, detail="There are no cameras to send it to yet.")
    now = _iso(_now())
    for node_id in targets:
        db.wifi_updates.replace_one({"_id": node_id}, {
            "id": uuid.uuid4().hex, "ssid": ssid, "password": body.password, "status": "pending", "error": "",
            "requested_at": now, "requested_by": user.get("name", ""),
        }, upsert=True)
        picks.signal(node_id).set()  # wakes the camera's open /live/wait request (live.py)
    return {"status": "queued", "node_ids": targets}


@router.delete("/{node_id}")
def cancel_wifi(node_id: str, user=Depends(require_access_admin)):
    """Cancels a change the camera hasn't picked up yet."""
    result = database().wifi_updates.delete_one({"_id": node_id, "status": "pending"})
    if not result.deleted_count:
        raise HTTPException(status_code=409, detail="Nothing waiting to cancel: the camera may already have it.")
    return {"status": "ok"}


# ---------- the camera's side ----------

def take_for_board(node_id):
    """The waiting change for this camera, handed over once; its password is deleted from the database."""
    update = database().wifi_updates.find_one_and_update(
        {"_id": node_id, "status": "pending"},
        {"$set": {"status": "sent", "sent_at": _iso(_now())}, "$unset": {"password": ""}},
    )
    if not update:
        return None
    return {"id": update["id"], "ssid": update["ssid"], "password": update.get("password", "")}


class WifiResult(BaseModel):
    id: str
    ok: bool
    ssid: str = ""     # the network it's on now
    error: str = ""


@device_router.post("/result")
def wifi_result(node_id: str, body: WifiResult, authorization: str = Header(""), x_board_id: str = Header("")):
    check_camera(node_id, authorization, x_board_id)
    db = database()
    db.wifi_updates.update_one(
        {"_id": node_id, "id": body.id},
        {"$set": {"status": "applied" if body.ok else "failed", "error": body.error[:200],
                  "finished_at": _iso(_now())}, "$unset": {"password": ""}},
    )
    if body.ssid:
        db.nodes.update_one({"_id": node_id}, {"$set": {"wifi_ssid": body.ssid[:32]}}, upsert=True)
    return {"status": "ok"}

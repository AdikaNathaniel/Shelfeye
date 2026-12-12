"""Pick events: "someone just took something from this shelf, count it now."

Anything that knows a pick happened sends it here: a door or weight sensor, a
till, a script, or the dashboard's "Count now" button.

    POST /api/nodes/{camera ID}/pick
    Authorization: Bearer <SHELFEYE_DEVICE_TOKEN or the camera's own key>
    (or a logged-in dashboard session)
    {"source": "weight-sensor", "note": "optional, up to 200 characters"}

The camera hears about it straight away: it always has a request open to
/live/wait (live.py), and a pick event answers that request at once with
{"count": true}. The camera then takes the photo, waits a few seconds for the
hand to leave, and counts. A pick that arrives while the camera is offline waits
for it and is delivered when it reconnects (or with its next check-in).

Several picks before the camera gets to them make one count, as one photo
covers them all.

Collections: nodes.pending_pick (the one waiting to be delivered),
nodes.last_pick, and `picks` (every pick event, newest first, for the record).
"""
import asyncio
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Cookie, Header, HTTPException
from pydantic import BaseModel, Field
from pymongo import DESCENDING, ReturnDocument

from auth import current_user
from cameras import check_trigger, is_online
from db import database

router = APIRouter(prefix="/api/nodes/{node_id}")

_signals: dict[str, asyncio.Event] = {}


def signal(node_id) -> asyncio.Event:
    """Set when a pick event is waiting for this camera (live.py waits on it)."""
    if node_id not in _signals:
        _signals[node_id] = asyncio.Event()
    return _signals[node_id]


def take_pending(node_id):
    """The pick event waiting for this camera, removed so it's delivered once; else None."""
    signal(node_id).clear()
    node = database().nodes.find_one_and_update(
        {"_id": node_id, "pending_pick": {"$exists": True}},
        {"$unset": {"pending_pick": ""}},
        projection={"pending_pick": 1},
        return_document=ReturnDocument.BEFORE,
    )
    return node["pending_pick"] if node else None


class PickEvent(BaseModel):
    source: str = Field("", max_length=60)  # what sent it, e.g. "weight-sensor" or "dashboard"
    note: str = Field("", max_length=200)


@router.post("/pick", status_code=202)
async def post_pick(node_id: str, event: PickEvent | None = None, authorization: str = Header(""),
                    shelfeye_session: str | None = Cookie(None)):
    """Asks this camera to take a photo and count now."""
    event = event or PickEvent()
    if authorization:
        check_trigger(node_id, authorization)
        who = event.source.strip() or "device"
    else:
        user = current_user(shelfeye_session)  # 401 if not logged in
        who = event.source.strip() or f"dashboard ({user.get('name') or user.get('email', '')})"
    db = database()
    node = db.nodes.find_one({"_id": node_id}) or (
        {"_id": node_id} if db.cameras.find_one({"_id": node_id}, {"_id": 1}) else None)
    if node is None:
        raise HTTPException(status_code=404, detail=f"No camera called {node_id!r}")

    pick = {
        "id": uuid.uuid4().hex,
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": who,
        "note": event.note.strip(),
    }
    if node.get("count_from_video"):
        # Keep a single job per relay. Repeated clicks while it is active reuse its pick ID.
        now = datetime.now(timezone.utc)
        video_count = {"id": pick["id"], "status": "queued"}
        previous = db.nodes.find_one_and_update(
            {"_id": node_id, "count_from_video": True,
             "$nor": [{"video_count.status": "queued"},
                      {"video_count.status": "processing", "video_count.deadline": {"$gt": now}}]},
            {"$set": {"video_count": video_count, "last_pick": pick}, "$unset": {"pending_pick": ""}},
            projection={"_id": 1},
        )
        if previous:
            db.picks.insert_one({**pick, "_id": pick["id"], "node_id": node_id})
        else:
            current = db.nodes.find_one({"_id": node_id}, {"video_count": 1})
            if not current or not current.get("video_count"):
                raise HTTPException(status_code=409, detail="The relay configuration changed. Try again.")
            video_count = current["video_count"]
        return {"status": video_count["status"], "pick_id": video_count["id"], "camera_online": is_online(node),
                "message": "Count queued from the camera feed." if is_online(node) else
                           "Count queued. It will start when the camera reconnects."}
    db.nodes.update_one({"_id": node_id}, {"$set": {"pending_pick": pick, "last_pick": pick}}, upsert=True)
    db.picks.insert_one({**pick, "_id": pick["id"], "node_id": node_id})
    signal(node_id).set()  # answers the camera's open /live/wait request now
    online = is_online(node)
    return {
        "status": "queued",
        "pick_id": pick["id"],
        "camera_online": online,
        "message": "The camera will count within a few seconds; the result shows on the dashboard in about a minute."
        if online else "The camera is offline. It will count as soon as it reconnects.",
    }


@router.get("/picks")
def recent_picks(node_id: str, limit: int = 20, shelfeye_session: str | None = Cookie(None)):
    """The latest pick events for this camera (dashboard)."""
    current_user(shelfeye_session)
    rows = database().picks.find({"node_id": node_id}, {"_id": 0}).sort("at", DESCENDING).limit(max(1, min(limit, 100)))
    return list(rows)

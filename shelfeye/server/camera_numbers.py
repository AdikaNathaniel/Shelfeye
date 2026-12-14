"""Camera numbers: Camera 1, Camera 2, Camera 3, ...

Every camera keeps its camera ID (e.g. "shelf-2"): that's what its counts, photos,
history and key are filed under, and what the board itself sends. On top of that
each camera gets a permanent number, in the order cameras first appear, which is
what people see on the dashboard and can use in place of the ID in any URL:

    POST /api/nodes/1/pick   is the same as   POST /api/nodes/shelf-2/pick

Numbers are never reused: if Camera 2 is removed, the next new camera is Camera 3,
so an old number saved in a sensor or script can't end up pointing at a
different shelf.

Collections:
  camera_numbers {_id: camera ID, number, assigned_at, video_viewers}   (number is unique)
  counters       {_id: "camera_number", value}           the last number given out
"""
import logging
import re
from datetime import datetime, timezone

from pymongo import DESCENDING, ReturnDocument
from pymongo.errors import DuplicateKeyError

from db import database

log = logging.getLogger("uvicorn.error")

# URLs that carry a camera ID, so a number can stand in for it.
_PATH = re.compile(r"^(/api/(?:nodes|cameras|wifi)/)(\d{1,6})(/.*)?$")


def _db(db):
    # Not `db or database()`: a real pymongo Database refuses to be used as
    # true/false (it raises NotImplementedError), so compare with None.
    return database() if db is None else db


def _next_number(db):
    """The next unused number. The counter is first raised to the highest number
    already given out, so it can never hand out a taken one, even if it was lost
    or fell behind."""
    top = db.camera_numbers.find_one({}, {"number": 1}, sort=[("number", DESCENDING)])
    if top:
        db.counters.update_one({"_id": "camera_number"}, {"$max": {"value": int(top["number"])}}, upsert=True)
    counter = db.counters.find_one_and_update(
        {"_id": "camera_number"}, {"$inc": {"value": 1}}, upsert=True, return_document=ReturnDocument.AFTER)
    return int(counter["value"])


def ensure_number(node_id, db=None):
    """This camera's number, giving it the next one if it hasn't got one yet."""
    db = _db(db)
    for _ in range(10):
        row = db.camera_numbers.find_one({"_id": node_id})
        if row:
            return row["number"]
        number = _next_number(db)
        try:
            db.camera_numbers.insert_one(
                {"_id": node_id, "number": number, "assigned_at": datetime.now(timezone.utc).isoformat(timespec="seconds")})
            return number
        except DuplicateKeyError:
            # Either another request numbered this camera a moment ago (found on the
            # next pass), or that number was taken (the next pass takes a higher one).
            continue
    raise RuntimeError(f"Couldn't give camera {node_id!r} a number")


def numbers_for(node_ids, db=None, order_key=None):
    """{camera ID: number} for these cameras, numbering any that have none yet,
    oldest first (order_key gives each one's sort key)."""
    db = _db(db)
    node_ids = [n for n in node_ids if isinstance(n, str)]
    known = {row["_id"]: row["number"] for row in db.camera_numbers.find({"_id": {"$in": node_ids}})}
    # Sort keys as text, so an odd value in the data (a date stored as a date, say) can't break the sort.
    sort_key = (lambda n: tuple(str(part) for part in order_key(n))) if order_key else str
    for node_id in sorted((n for n in node_ids if n not in known), key=sort_key):
        try:
            known[node_id] = ensure_number(node_id, db)
        except Exception:  # leave this one unnumbered for now; the others still get theirs
            log.exception("Couldn't give camera %s a number", node_id)
    return known


def forget(node_id, db=None):
    """When a camera is removed. Its number isn't given to anyone else."""
    _db(db).camera_numbers.delete_one({"_id": node_id})


def number_everyone(db=None):
    """Numbers every camera that hasn't got one yet, oldest first. Cameras from before
    numbering existed only get theirs when something asks, so this runs whenever a
    number is looked up and not found."""
    db = _db(db)
    added = {c["_id"]: c.get("created_at") or "~" for c in db.cameras.find({}, {"created_at": 1})}
    ids = set(added) | set(db.nodes.distinct("_id"))
    numbers_for(ids, db, order_key=lambda n: (added.get(n, "~"), n))


def make_sure_numbered(node_id, db=None):
    """At a camera's check-in: numbers it (and any older camera without one) if it has no number yet."""
    db = _db(db)
    if not db.camera_numbers.find_one({"_id": node_id}, {"_id": 1}):
        number_everyone(db)


def node_id_for(value, db=None):
    """The camera ID for a camera number ("1") or an ID ("shelf-2"); None if there's no such number."""
    if not value.isdigit():
        return value
    db = _db(db)
    row = db.camera_numbers.find_one({"number": int(value)}, {"_id": 1})
    if not row:
        number_everyone(db)  # e.g. Camera 1 before anyone opened the dashboard since numbering began
        row = db.camera_numbers.find_one({"number": int(value)}, {"_id": 1})
    return row["_id"] if row else None


class CameraNumberPaths:
    """ASGI middleware: turns /api/nodes/1/... into /api/nodes/shelf-2/... (and the
    same for /api/cameras/ and /api/wifi/) before routing, so every endpoint
    accepts a camera number. A number that isn't in use is left as it is."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            match = _PATH.match(scope.get("path", ""))
            if match:
                try:
                    node_id = node_id_for(match.group(2))
                except Exception:  # let the endpoint answer (404) rather than fail here
                    log.exception("Couldn't look up camera number %s", match.group(2))
                    node_id = None
                if node_id and node_id != match.group(2):
                    path = match.group(1) + node_id + (match.group(3) or "")
                    scope = {**scope, "path": path, "raw_path": path.encode()}
        await self.app(scope, receive, send)

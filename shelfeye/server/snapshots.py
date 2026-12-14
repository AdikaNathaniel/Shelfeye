"""Shelf photos and red "taken" marks for the Shelf view page.

The camera uploads each counted photo, and with each reading sends a coarse grid
showing which parts of the picture changed since its last counted photo.

When a product's count drops, the areas of the picture that changed are where
the boxes were taken from, so they're marked in red. They're found by comparing
this photo with the previous one using OpenCV (change_detect.py), which copes with
lighting changes, shadows and a slightly moved camera; if either photo is missing,
the camera's grid is used instead. Positions never come from the AI, whose box
positions proved too imprecise. Marks stay until someone clicks "Seen".

Mark positions are [x0, y0, x1, y1], each 0-1000 across the photo's width/height.

Collections:
  readings  (extra fields) changed_grid, grid_w, grid_h
  photos    {_id: reading_id, node_id, captured_at, received_at, jpeg, size}
  removals  {_id: "<reading_id>:<name>", node_id, reading_id, name, taken, previous, current,
             captured_at, seen, seen_at, seen_by}                      what was taken, per product
  marks     {_id: "<reading_id>:m<n>", node_id, reading_id, box, label, captured_at, seen, ...}
                                                                       where, drawn on the photo
"""
from collections import defaultdict
from datetime import datetime, timezone

from bson.binary import Binary
from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pymongo import DESCENDING
from pymongo.errors import DuplicateKeyError
from starlette.concurrency import run_in_threadpool

from auth import current_user
from viewing_access import node_viewer, require_view, visible_nodes
from cameras import check_camera
from change_detect import carry_boxes, comparison_image, taken_areas
from db import database
from inventory_names import NAMED_PRODUCTS, is_unidentified
from request_limits import read_limited_body

router = APIRouter()

MAX_PHOTO_BYTES = 4 * 1024 * 1024
KEEP_PHOTOS_PER_CAMERA = 5   # plus any photo an unseen mark is drawn on
MIN_AREA_CELLS = 3           # smaller changed patches are noise (or a shadow)
MAX_CHANGED_SHARE = 0.5      # more of the picture changed than this: lighting or a bumped camera, so no marks
MAX_AREA_SHARE = 0.25        # an area bigger than a quarter of the picture isn't one taken box: no mark
REPEATED_OUTLINE_OVERLAP = 0.65  # intersection over union in the same photo's coordinates


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------- where the boxes were taken from ----------

def changed_areas(grid, grid_w, grid_h):
    """The separate changed areas of the picture, biggest first, as 0-1000 boxes.

    Cells within one cell of each other count as one area, so a box whose plain
    middle didn't register as changed still comes out as one area. Empty if
    there's no usable grid, or if so much changed that it must be lighting or a
    moved camera rather than boxes being taken."""
    if not grid or grid_w <= 0 or grid_h <= 0 or len(grid) != grid_w * grid_h:
        return []
    on = [ch == "1" for ch in grid]
    if sum(on) > MAX_CHANGED_SHARE * len(on):
        return []
    seen = [False] * len(on)
    areas = []
    for start in range(len(on)):
        if not on[start] or seen[start]:
            continue
        seen[start] = True
        stack, cells = [start], []
        while stack:
            i = stack.pop()
            cells.append(i)
            x, y = i % grid_w, i // grid_w
            for dy in (-2, -1, 0, 1, 2):  # reach over a one-cell gap
                for dx in (-2, -1, 0, 1, 2):
                    xx, yy = x + dx, y + dy
                    if 0 <= xx < grid_w and 0 <= yy < grid_h:
                        j = yy * grid_w + xx
                        if on[j] and not seen[j]:
                            seen[j] = True
                            stack.append(j)
        if len(cells) < MIN_AREA_CELLS:
            continue
        xs, ys = [i % grid_w for i in cells], [i // grid_w for i in cells]
        box = [min(xs) * 1000 // grid_w, min(ys) * 1000 // grid_h,
               (max(xs) + 1) * 1000 // grid_w, (max(ys) + 1) * 1000 // grid_h]
        if (box[2] - box[0]) * (box[3] - box[1]) > MAX_AREA_SHARE * 1000 * 1000:
            continue  # scattered noise linked up across the picture: not one taken box
        areas.append((len(cells), box))
    areas.sort(key=lambda a: -a[0])
    return [box for _, box in areas]


def record_reading(db, node_id, reading):
    """Saves the change grid and, if counts dropped, what was taken and where.

    Safe to repeat for the same reading (the camera retries)."""
    db.readings.update_one(
        {"_id": reading.reading_id},
        {"$set": {"changed_grid": reading.changed_grid, "grid_w": reading.grid_w, "grid_h": reading.grid_h}},
        upsert=True,
    )
    dropped = [c for c in reading.changes if c.delta < 0]
    if not dropped:
        return
    for c in dropped:
        db.removals.update_one(
            {"_id": f"{reading.reading_id}:{c.name}"},
            {"$setOnInsert": {"node_id": node_id, "reading_id": reading.reading_id, "name": c.name,
                              "taken": -c.delta, "previous": c.previous, "current": c.current,
                              "captured_at": reading.captured_at, "seen": False}},
            upsert=True,
        )
    names = sorted({c.name for c in dropped})
    db.readings.update_one(
        {"_id": reading.reading_id},
        {"$set": {"node_id": node_id, "captured_at": reading.captured_at,
                  "drop_taken": sum(-c.delta for c in dropped),
                  "drop_label": names[0] if len(names) == 1 else " / ".join(names)}},
    )
    place_marks(db, reading.reading_id)


def place_marks(db, reading_id):
    """Draws the red marks for a reading whose counts dropped.

    Uses OpenCV on this photo and the previous one when both are on the server,
    otherwise the camera's change grid. Runs again when the photo arrives after
    the reading, so the marks get upgraded to the OpenCV ones."""
    reading = db.readings.find_one({"_id": reading_id})
    if not reading or not reading.get("drop_taken") or reading.get("marks_method") == "opencv":
        return
    node_id, captured_at = reading["node_id"], reading["captured_at"]
    areas, method = None, "grid"
    photo = db.photos.find_one({"_id": reading_id, "node_id": node_id}, {"jpeg": 1})
    previous = db.photos.find_one({"node_id": node_id, "captured_at": {"$lt": captured_at}, "_id": {"$ne": reading_id}},
                                  {"jpeg": 1}, sort=[("captured_at", DESCENDING)])
    if photo and previous:
        areas = taken_areas(bytes(previous["jpeg"]), bytes(photo["jpeg"]), expected=reading["drop_taken"])
        if areas is not None:
            method = "opencv"
    if areas is None:
        areas = changed_areas(reading.get("changed_grid", ""), reading.get("grid_w", 0), reading.get("grid_h", 0))

    # One area per box taken at most; several boxes taken side by side come out as one area.
    already_seen = db.marks.find_one({"reading_id": reading_id, "seen": True}) is not None
    db.marks.delete_many({"reading_id": reading_id})
    for n, box in enumerate(areas[:reading["drop_taken"]]):
        db.marks.insert_one({"_id": f"{reading_id}:m{n}", "node_id": node_id, "reading_id": reading_id, "box": box,
                             "label": reading["drop_label"], "method": method, "captured_at": captured_at,
                             "seen": already_seen})
    db.readings.update_one({"_id": reading_id}, {"$set": {"marks_method": method}})


# ---------- photos ----------

@router.post("/api/nodes/{node_id}/readings/{reading_id}/photo")
async def upload_photo(node_id: str, reading_id: str, request: Request, captured_at: str = "",
                       authorization: str = Header("")):
    check_camera(node_id, authorization)
    body = await read_limited_body(request, MAX_PHOTO_BYTES)
    if not body.startswith(b"\xff\xd8"):
        raise HTTPException(status_code=400, detail="Send the photo as a JPEG")
    await run_in_threadpool(save_photo, database(), node_id, reading_id, body, captured_at or now_iso())
    return {"status": "ok"}


def save_photo(db, node_id, reading_id, body, captured_at):
    existing_reading = db.readings.find_one({"_id": reading_id}, {"node_id": 1})
    if existing_reading and existing_reading.get("node_id") not in (None, node_id):
        raise HTTPException(status_code=409, detail="Reading already belongs to another node")
    try:
        db.photos.update_one(
            {"_id": reading_id, "node_id": node_id},
            {"$set": {"captured_at": captured_at, "received_at": now_iso(),
                      "jpeg": Binary(body), "size": len(body)}},
            upsert=True,
        )
    except DuplicateKeyError:
        raise HTTPException(status_code=409, detail="Photo already belongs to another node")
    # If this count's reading arrived first, redo its marks with OpenCV now that the photo is here.
    place_marks(db, reading_id)
    _prune_photos(db, node_id)


def _prune_photos(db, node_id):
    """Keeps the newest photos of a camera, and any an unseen mark is drawn on."""
    keep = {p["_id"] for p in db.photos.find({"node_id": node_id}, {"_id": 1})
            .sort("captured_at", DESCENDING).limit(KEEP_PHOTOS_PER_CAMERA)}
    keep |= set(db.removals.distinct("reading_id", {"node_id": node_id, "seen": False}))
    db.photos.delete_many({"node_id": node_id, "_id": {"$nin": list(keep)}})


def viewable_photo(db, reading_id, user):
    photo = db.photos.find_one({"_id": reading_id}, {"node_id": 1})
    if not photo:
        raise HTTPException(status_code=404, detail="Photo not found")
    require_view(db, user, photo["node_id"])
    photo = db.photos.find_one({"_id": reading_id, "node_id": photo["node_id"]})
    if not photo:
        raise HTTPException(status_code=404, detail="Photo not found")
    return photo


@router.get("/api/photos/{reading_id}")
def get_photo(reading_id: str, user=Depends(current_user)):
    photo = viewable_photo(database(), reading_id, user)
    return Response(content=bytes(photo["jpeg"]), media_type="image/jpeg",
                    headers={"Cache-Control": "private, no-store"})


@router.get("/api/photos/{reading_id}/compare")
def get_comparison(reading_id: str, user=Depends(current_user)):
    """How this photo was compared with the previous one: for checking a red mark by eye."""
    db = database()
    photo = viewable_photo(db, reading_id, user)
    previous = db.photos.find_one(
        {"node_id": photo["node_id"], "captured_at": {"$lt": photo["captured_at"]}, "_id": {"$ne": reading_id}},
        sort=[("captured_at", DESCENDING)])
    if not previous:
        raise HTTPException(status_code=404, detail="The earlier photo isn't kept any more")
    reading = db.readings.find_one({"_id": reading_id, "node_id": photo["node_id"]}, {"drop_taken": 1}) or {}
    image = comparison_image(bytes(previous["jpeg"]), bytes(photo["jpeg"]), expected=reading.get("drop_taken"))
    if not image:
        raise HTTPException(status_code=503, detail="OpenCV isn't available on the server")
    return Response(content=image, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


# ---------- the Shelf view page ----------

def photo_details(photo):
    return {"reading_id": photo["_id"], "captured_at": photo["captured_at"],
            "url": f"/api/photos/{photo['_id']}"}


def mark_details(mark, box, carried=False):
    return {"id": mark["_id"], "box": box, "label": mark["label"], "captured_at": mark["captured_at"],
            "carried": carried}


def outline_overlap(a, b):
    width = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    height = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    intersection = width * height
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - intersection
    return intersection / union if union > 0 else 0


def merge_repeated_outlines(projected):
    """Use the newest outline for each repeated spot, without merging marks from one count."""
    groups = []
    for reading_id, current in projected:  # shown photo first, then older photos newest first
        best = None
        best_overlap = REPEATED_OUTLINE_OVERLAP
        for previous, readings in groups:
            if reading_id in readings:
                continue
            overlap = outline_overlap(current["box"], previous["box"])
            if overlap >= best_overlap:
                best = previous, readings
                best_overlap = overlap
        if best is None:
            groups.append((current, {reading_id}))
            continue
        previous, readings = best
        readings.add(reading_id)
        previous.setdefault("earlier_events", []).append({
            "label": current["label"], "captured_at": current["captured_at"],
        })
    return [mark for mark, _ in groups]


def unseen_outlines(db, node_id, shown, unseen_readings):
    """Carry old outlines onto the shown photo, keeping the originals as a fallback."""
    if shown is None or not unseen_readings:
        return [], []
    by_photo = defaultdict(list)
    criteria = {"node_id": node_id, "seen": False, "reading_id": {"$in": list(unseen_readings)}}
    for mark in db.marks.find(criteria).sort([("captured_at", DESCENDING), ("_id", 1)]):
        parts = (part.strip() for part in mark["label"].split("/"))
        label = " / ".join(part for part in parts if part and not is_unidentified(part))
        if label:
            by_photo[mark["reading_id"]].append({**mark, "label": label})
    marks = [(shown["_id"], mark_details(mark, mark["box"])) for mark in by_photo.pop(shown["_id"], [])]
    earlier = []
    if not by_photo:
        return merge_repeated_outlines(marks), earlier

    target = db.photos.find_one({"_id": shown["_id"], "node_id": node_id}, {"jpeg": 1})
    target_jpeg = bytes(target["jpeg"]) if target and target.get("jpeg") else None
    photos = db.photos.find({"_id": {"$in": list(by_photo)}, "node_id": node_id}).sort("captured_at", DESCENDING)
    for photo in photos:
        original = by_photo[photo["_id"]]
        projected = (carry_boxes(bytes(photo["jpeg"]), target_jpeg, [m["box"] for m in original])
                     if target_jpeg and photo.get("jpeg") else (None,) * len(original))
        fallback = []
        for mark, box in zip(original, projected):
            if box is None:
                fallback.append(mark_details(mark, mark["box"]))
            else:
                marks.append((photo["_id"], mark_details(mark, box, carried=True)))
        if fallback:
            earlier.append({"photo": photo_details(photo), "marks": fallback})
    return merge_repeated_outlines(marks), earlier


@router.get("/api/shelf-views")
def get_shelf_views(response: Response, user=Depends(current_user)):
    """Per camera: the photo to show, unseen red marks on it, and what was taken.

    While a camera has unseen removals, its photo stays on the one where the
    latest of them was spotted; clicking Seen moves it on to the newest photo."""
    db = database()
    response.headers["Cache-Control"] = "private, no-store"
    node_ids = set(db.nodes.distinct("_id")) | set(db.photos.distinct("node_id"))
    visible = visible_nodes(db, user)
    if visible is not None:
        node_ids &= visible
    views = []
    for node_id in sorted(node_ids):
        removals = list(db.removals.find({"node_id": node_id, "seen": False, "name": NAMED_PRODUCTS})
                        .sort("captured_at", DESCENDING))
        latest = db.photos.find_one({"node_id": node_id}, {"jpeg": 0}, sort=[("captured_at", DESCENDING)])
        shown, held = latest, False
        for removal in removals:  # newest first; fall back if its photo didn't arrive
            photo = db.photos.find_one({"_id": removal["reading_id"], "node_id": node_id}, {"jpeg": 0})
            if photo:
                shown = photo
                held = latest is not None and photo["_id"] != latest["_id"]
                break
        marks, earlier = unseen_outlines(db, node_id, shown, {r["reading_id"] for r in removals})
        views.append({
            "node_id": node_id,
            "photo": photo_details(shown) if shown else None,
            "newer_photo_waiting": held,
            "marks": marks,
            "earlier_removal_photos": earlier,
            "removals": [
                {"id": r["_id"], "name": r["name"], "taken": r["taken"], "previous": r["previous"],
                 "current": r["current"], "captured_at": r["captured_at"]}
                for r in removals
            ],
        })
    return views


@router.post("/api/nodes/{node_id}/removals/seen", dependencies=[Depends(node_viewer)])
def mark_seen(node_id: str, user=Depends(current_user)):
    db = database()
    stamp = {"$set": {"seen": True, "seen_at": now_iso(), "seen_by": user.get("name", "")}}
    result = db.removals.update_many({"node_id": node_id, "seen": False}, stamp)
    db.marks.update_many({"node_id": node_id, "seen": False}, stamp)
    _prune_photos(db, node_id)
    return {"status": "ok", "marked": result.modified_count}

"""Validate and store shelf readings from devices and server-side video counts."""
from datetime import datetime, timezone

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel
from pymongo import UpdateOne

from cameras import check_camera
from db import database
from inventory_names import ProductNames, is_unidentified
from snapshots import record_reading

router = APIRouter(prefix="/api/nodes/{node_id}")


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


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


@router.post("/readings")
def post_reading(node_id: str, reading: Reading, authorization: str = Header(""), x_board_id: str = Header("")):
    check_camera(node_id, authorization, x_board_id)
    return save_reading(database(), node_id, reading)


def normalize_items(node_id, items, names, stable_names=()):
    normalized = {}
    for item in items:
        if is_unidentified(item.name):
            continue
        source = item.name if item.name in stable_names else names.resolve(node_id, item.name, item.label_text)
        if source in normalized:
            normalized[source].count += item.count
        else:
            normalized[source] = item.model_copy(update={"name": source})
    return normalized


def save_reading(db, node_id, reading, references=None, confirmed_labels=(), stable_names=()):
    existing = db.readings.find_one({"_id": reading.reading_id}, {"node_id": 1, "received_at": 1})
    if existing and existing.get("node_id") not in (None, node_id):
        raise HTTPException(status_code=409, detail="Reading already belongs to another node")
    if existing and existing.get("received_at"):
        return {"status": "duplicate"}  # device retried a reading we already have
    corrections = ProductNames(db, node_id)
    input_items = {item.name: item for item in reading.items}
    items = normalize_items(node_id, reading.items, corrections, stable_names)
    if reading.items and not items:
        return {"status": "ok"}  # an unreadable frame is not evidence of empty stock
    by_name = {}
    for change in reading.changes:
        if is_unidentified(change.name):
            continue
        item = input_items.get(change.name)
        source = (change.name if change.name in stable_names else
                  corrections.resolve(node_id, change.name, item.label_text if item else ""))
        if source in by_name:
            aggregate = by_name[source]
            aggregate.previous += change.previous
            aggregate.current += change.current
            aggregate.delta += change.delta
        else:
            by_name[source] = change.model_copy(update={"name": source})
    reading = reading.model_copy(update={"items": list(items.values()), "changes": list(by_name.values())})
    references = references or {}

    # Every write below can safely be repeated, so if one fails part-way the
    # device just sends the reading again and it completes.
    # Each reading is a full snapshot of the shelf, so it replaces the node's inventory.
    names = [i.name for i in reading.items]
    if reading.items:
        db.inventory.bulk_write([
            UpdateOne(
                {"node_id": node_id, "name": i.name},
                {"$set": {"count": i.count, "label_text": i.label_text, "updated_at": reading.captured_at,
                          "label_confirmed": i.name in confirmed_labels,
                          **({"name_reference": references[i.name]} if i.name in references else {})}},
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

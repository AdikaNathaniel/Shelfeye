"""MongoDB storage for the ShelfEye server.

Everything lives in MongoDB, so redeploying or restarting the server loses nothing.
Set MONGODB_URI to the cluster's connection string (password filled in);
MONGODB_DB picks the database (default "shelfeye").

Collections:
  users      {_id, name, email, password_hash, created_at}       dashboard accounts
  sessions   {_id: token hash, user_id, expires_at}              logins (removed by MongoDB once expired)
  auth_attempts {_id: rate limit bucket hash, count, expires_at}
  password_resets {_id: token hash, user_id, created_at, expires_at}  forgot-password links (same)
  cameras    {_id: node_id, name, key_hash, created_at, key_created_at}
  nodes      {_id: node_id, last_seen, live_view, board_id, board_seen, board_clash}   what each camera last reported
  readings   {_id: reading_id, node_id, captured_at, image, received_at, changed_grid, grid_w, grid_h}
  photos     {_id: reading_id, node_id, captured_at, received_at, jpeg, size}   see snapshots.py
  removals   {_id, node_id, reading_id, name, taken, previous, current, captured_at, seen, ...}
  marks      {_id, node_id, reading_id, box, label, captured_at, seen, ...}     red marks on the photo
  inventory  {node_id, name, count, label_text, updated_at}      latest count per product
  product_names {node_id, source_name, name, aliases, labels}   staff-confirmed display names
  events     {_id: "<reading_id>:<name>", node_id, name, previous, current, delta, captured_at}
  shelves    {_id, name, name_key, node_id, created_at}
  settings   {_id: key, value}
  camera_numbers {_id: node_id, number, assigned_at}   Camera 1, 2, 3, ... (camera_numbers.py)
  counters   {_id: "camera_number", value}             the last camera number given out
"""
import os
import threading

from fastapi import HTTPException
from pymongo import ASCENDING, DESCENDING, MongoClient

import env  # noqa: F401  (loads server/.env before any setting is read)

MONGODB_URI = os.environ.get("MONGODB_URI", "")
MONGODB_DB = os.environ.get("MONGODB_DB", "shelfeye")

_lock = threading.Lock()
_database = None


def database():
    """The ShelfEye database, connected (and indexes created) on first use."""
    global _database
    with _lock:
        if _database is None:
            if not MONGODB_URI:
                raise HTTPException(status_code=503, detail="The server's database isn't set up (MONGODB_URI is missing).")
            client = MongoClient(MONGODB_URI, serverSelectionTimeoutMS=10_000, tz_aware=True, appname="shelfeye")
            db = client[MONGODB_DB]
            _create_indexes(db)
            _database = db
        return _database


def _create_indexes(db):
    db.users.create_index("email", unique=True)
    db.sessions.create_index("expires_at", expireAfterSeconds=0)
    db.auth_attempts.create_index("expires_at", expireAfterSeconds=0)
    db.password_resets.create_index("expires_at", expireAfterSeconds=0)
    db.password_resets.create_index("user_id")
    db.inventory.create_index([("node_id", ASCENDING), ("name", ASCENDING)], unique=True)
    db.product_names.create_index([("node_id", ASCENDING), ("source_name", ASCENDING)], unique=True)
    db.events.create_index([("captured_at", DESCENDING)])
    # Shelf view: the latest photo per camera, and unseen "taken" removals and marks.
    db.photos.create_index([("node_id", ASCENDING), ("captured_at", DESCENDING)])
    db.removals.create_index([("node_id", ASCENDING), ("seen", ASCENDING), ("captured_at", DESCENDING)])
    db.marks.create_index([("node_id", ASCENDING), ("seen", ASCENDING), ("captured_at", DESCENDING)])
    # Shelf names are unique ignoring case (name_key is the lowercased name);
    # each camera belongs to at most one shelf.
    # Each board belongs to at most one camera.
    db.cameras.create_index("board_id", unique=True, partialFilterExpression={"board_id": {"$type": "string"}})
    db.camera_numbers.create_index("number", unique=True)  # Camera 1, 2, 3, ... (camera_numbers.py)
    db.shelves.create_index("name_key", unique=True)
    db.shelves.create_index("node_id", unique=True, partialFilterExpression={"node_id": {"$type": "string"}})


def api_doc(doc, id_field=None):
    """A document as the API returns it: `_id` dropped, or returned as a string under `id_field`."""
    doc = dict(doc)
    _id = doc.pop("_id")
    if id_field:
        doc[id_field] = str(_id)
    return doc

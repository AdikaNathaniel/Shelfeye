"""Permissions to view live video and saved images for individual nodes."""

from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field

from auth import current_user, find_user_by_email, public_user, require_access_admin
from camera_numbers import make_sure_numbered
from db import database

router = APIRouter(prefix="/api/nodes/{node_id}")
PRIVATE = {"Cache-Control": "private, no-store"}


def visible_nodes(db, user):
    """None means this administrator may view every node."""
    if user["access_admin"]:
        return None
    return set(db.camera_numbers.distinct("_id", {"video_viewers": user["id"]}))


def require_view(db, user, node_id):
    if not user["access_admin"] and not db.camera_numbers.find_one(
        {"_id": node_id, "video_viewers": user["id"]}, {"_id": 1}
    ):
        raise HTTPException(status_code=403, detail="You don't have viewing access for this node", headers=PRIVATE)


def node_viewer(node_id: str, user=Depends(current_user)):
    require_view(database(), user, node_id)


@router.get("/viewing-permission", dependencies=[Depends(node_viewer)], status_code=204)
def viewing_permission():
    """Lets the dashboard distinguish lost access from a camera disconnect."""
    return Response(status_code=204, headers=PRIVATE)


def node_record(db, node_id):
    # Grants live on the permanent node identity. Removing the node removes that
    # record, so they do not carry over when a different board reuses the ID.
    if not (db.nodes.find_one({"_id": node_id}, {"_id": 1}) or
            db.cameras.find_one({"_id": node_id}, {"_id": 1})):
        raise HTTPException(status_code=404, detail="No such node")
    make_sure_numbered(node_id, db)
    row = db.camera_numbers.find_one({"_id": node_id}, {"number": 1, "video_viewers": 1})
    if not row:
        raise HTTPException(status_code=409, detail="This node has no assigned number yet")
    return row


def approved_viewer(user):
    return {"id": str(user["_id"]), "name": user["name"], "email": user["email"]}


@router.get("/viewing-access", dependencies=[Depends(require_access_admin)])
def list_viewers(node_id: str, response: Response):
    response.headers.update(PRIVATE)
    db = database()
    node = node_record(db, node_id)
    ids = [ObjectId(value) for value in node.get("video_viewers", []) if ObjectId.is_valid(value)]
    viewers = db.users.find({"_id": {"$in": ids}}, {"name": 1, "email": 1}).sort("email", 1)
    return {"viewers": [approved_viewer(user) for user in viewers]}


class ViewerGrant(BaseModel):
    email: str = Field(min_length=1, max_length=254)


@router.put("/viewing-access", dependencies=[Depends(require_access_admin)])
def grant_viewer(node_id: str, body: ViewerGrant, response: Response):
    response.headers.update(PRIVATE)
    db = database()
    node = node_record(db, node_id)
    user = find_user_by_email(body.email.strip().lower())
    if not user:
        raise HTTPException(status_code=404, detail="No ShelfEye account uses that email")
    if public_user(user)["access_admin"]:
        raise HTTPException(status_code=409, detail="This account already has administrator viewing access")
    viewer = approved_viewer(user)
    result = db.camera_numbers.update_one(
        {"_id": node_id, "number": node["number"]}, {"$addToSet": {"video_viewers": viewer["id"]}}
    )
    if not result.matched_count:
        raise HTTPException(status_code=404, detail="This node was removed")
    return viewer


@router.delete("/viewing-access/{user_id}", dependencies=[Depends(require_access_admin)], status_code=204)
def revoke_viewer(node_id: str, user_id: str):
    db = database()
    node = node_record(db, node_id)
    db.camera_numbers.update_one(
        {"_id": node_id, "number": node["number"]}, {"$pull": {"video_viewers": user_id}}
    )
    return Response(status_code=204, headers=PRIVATE)

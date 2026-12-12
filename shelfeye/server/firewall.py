"""Approved camera policy and status for the Windows hotspot service."""

import hashlib
import os
import secrets
from datetime import datetime, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from pymongo import ReturnDocument

from auth import current_user
from cameras import BOARD_PATTERN
from db import database

ADMIN_IDS = frozenset(value.strip().lower() for value in
                      os.environ.get("SHELFEYE_FIREWALL_ADMIN_IDS", "").split(",") if value.strip())
POLICY_KIND = "windows_hotspot_camera_gateway_block"
POLL_SECONDS = 30
LEASE_SECONDS = 120
PROJECTION = {"board_id": 1, "firewall": 1}


def no_store(response: Response):
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(prefix="/api/nodes/{node_id}/firewall", dependencies=[Depends(no_store)])


def firewall_admin(user: dict = Depends(current_user)):
    if user["id"] not in ADMIN_IDS:
        raise HTTPException(status_code=403, detail="Firewall administrator access is required")
    return user["id"]


class PolicyUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: StrictBool


class AgentReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    revision: Annotated[int, Field(strict=True, ge=1, le=2**63 - 1)]
    state: Literal["active", "inactive", "error"]


def now():
    return datetime.now(timezone.utc)


def key_hash(key):
    return hashlib.sha256(key.encode()).hexdigest()


def get_camera(cameras, node_id):
    camera = cameras.find_one({"_id": node_id}, PROJECTION)
    if not camera:
        raise HTTPException(status_code=404, detail="Camera is not registered")
    return camera


def paired(camera):
    firewall = camera.get("firewall", {})
    return bool(firewall.get("agent_key_hash") and firewall.get("board_id") == camera.get("board_id"))


def policy(camera):
    firewall = camera.get("firewall", {})
    return {
        "node_id": camera["_id"],
        "camera_mac": camera.get("board_id"),
        "kind": POLICY_KIND,
        "enabled": firewall.get("enabled", False) and paired(camera),
        "revision": firewall.get("revision", 0),
    }


def status(camera):
    firewall = camera.get("firewall", {})
    desired = policy(camera)
    report = firewall.get("report")
    is_paired = paired(camera)
    if not is_paired or (report and report["revision"] != desired["revision"]):
        report = None

    if not is_paired:
        state = "unpaired"
    elif not report:
        state = "pending"
    elif (now() - report["reported_at"]).total_seconds() >= LEASE_SECONDS:
        state = "stale"
    else:
        state = report["state"] if report["state"] != "inactive" or desired["enabled"] else "disabled"

    return {
        "policy": desired,
        "agent_paired": is_paired,
        "status": state,
        "last_report": report,
        "updated_at": firewall.get("updated_at"),
        "updated_by": firewall.get("updated_by"),
    }


def update_camera(cameras, match, admin_id, values, unset=()):
    """Make policy and credential changes atomic with the report invalidation."""
    cleared = {f"firewall.{name}": "" for name in (*unset, "report")}
    fields = {f"firewall.{name}": value for name, value in values.items()}
    return cameras.find_one_and_update(
        match,
        {
            "$set": {**fields, "firewall.updated_at": now(), "firewall.updated_by": admin_id},
            "$inc": {"firewall.revision": 1},
            "$unset": cleared,
        },
        projection=PROJECTION,
        return_document=ReturnDocument.AFTER,
    )


@router.get("", dependencies=[Depends(firewall_admin)])
def get_status(node_id: str):
    return status(get_camera(database().cameras, node_id))


@router.put("")
def set_policy(node_id: str, body: PolicyUpdate, admin_id: str = Depends(firewall_admin)):
    cameras = database().cameras
    camera = get_camera(cameras, node_id)
    match = {"_id": node_id, "firewall.enabled": {"$ne": body.enabled}}
    if body.enabled:
        if not paired(camera):
            raise HTTPException(status_code=409, detail="Pair the Windows service before enabling protection")
        match.update({"board_id": camera["board_id"], "firewall.agent_key_hash": camera["firewall"]["agent_key_hash"]})

    updated = update_camera(cameras, match, admin_id, {"enabled": body.enabled})
    if updated:
        return status(updated)
    current = status(get_camera(cameras, node_id))
    if current["policy"]["enabled"] != body.enabled:
        raise HTTPException(status_code=409, detail="Firewall configuration changed. Refresh and retry")
    return current


@router.post("/agent-key", status_code=201)
def issue_agent_key(node_id: str, admin_id: str = Depends(firewall_admin)):
    cameras = database().cameras
    camera = get_camera(cameras, node_id)
    mac = camera.get("board_id") or ""
    if not BOARD_PATTERN.fullmatch(mac) or mac == "00:00:00:00:00:00" or int(mac[:2], 16) & 1:
        raise HTTPException(status_code=409, detail="The camera must report a valid unicast MAC address first")

    key = "sef_" + secrets.token_urlsafe(32)
    updated = update_camera(cameras, {"_id": node_id, "board_id": mac}, admin_id,
                            {"enabled": False, "board_id": mac, "agent_key_hash": key_hash(key)})
    if not updated:
        raise HTTPException(status_code=409, detail="Camera identity changed. Refresh and retry")
    return {"agent_key": key, **status(updated)}


@router.delete("/agent-key")
def revoke_agent_key(node_id: str, admin_id: str = Depends(firewall_admin)):
    cameras = database().cameras
    updated = update_camera(cameras, {"_id": node_id, "firewall.agent_key_hash": {"$exists": True}},
                            admin_id, {"enabled": False}, ("agent_key_hash", "board_id"))
    return status(updated or get_camera(cameras, node_id))


def authenticate_agent(cameras, node_id, authorization):
    if not authorization.startswith("Bearer sef_"):
        raise HTTPException(status_code=401, detail="A firewall agent key is required")
    camera = cameras.find_one({"_id": node_id}, PROJECTION)
    if not camera or not paired(camera) or not secrets.compare_digest(
            key_hash(authorization[7:]), camera["firewall"]["agent_key_hash"]):
        raise HTTPException(status_code=401, detail="Invalid firewall agent key")
    return camera


@router.get("/agent/policy")
def agent_policy(node_id: str, authorization: str = Header("")):
    desired = policy(authenticate_agent(database().cameras, node_id, authorization))
    return {**desired, "poll_seconds": POLL_SECONDS, "lease_seconds": LEASE_SECONDS if desired["enabled"] else 0}


@router.put("/agent/report")
def report_status(node_id: str, body: AgentReport, authorization: str = Header("")):
    cameras = database().cameras
    camera = authenticate_agent(cameras, node_id, authorization)
    desired = policy(camera)
    if body.revision != desired["revision"] or (body.state == "active" and not desired["enabled"]):
        raise HTTPException(status_code=409, detail="Report does not match current firewall policy")

    updated = cameras.update_one(
        {"_id": node_id, "board_id": camera["board_id"],
         "firewall.agent_key_hash": camera["firewall"]["agent_key_hash"], "firewall.revision": body.revision},
        {"$set": {"firewall.report": {**body.model_dump(), "reported_at": now()}}},
    )
    if not updated.matched_count:
        raise HTTPException(status_code=409, detail="Firewall configuration changed. Poll for the current policy")
    return {"status": "ok"}

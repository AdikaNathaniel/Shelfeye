"""Push queued readings to the ShelfEye server. Anything unsent stays queued for next time."""
import json
import logging

import requests

log = logging.getLogger(__name__)

def _board_id():
    """This Pi's own hardware ID (MAC address), so the dashboard can tell if two
    boards were set up with the same camera ID."""
    import uuid
    mac = uuid.getnode()
    return ":".join(f"{(mac >> s) & 0xff:02X}" for s in range(40, -8, -8))


BOARD_ID = _board_id()


def enroll(cfg, board_id=BOARD_ID, timeout=15):
    """Adds this camera to the dashboard (or gets a new key, if it was added before) and
    keeps the camera ID and key in data_dir/camera.json. On success `cfg` uses them."""
    if not cfg.server_url or not cfg.shared_token:
        return False
    try:
        response = requests.post(
            f"{cfg.server_url}/api/cameras/enroll",
            json={"board_id": board_id, "node_id": cfg.node_id},
            headers={"Authorization": f"Bearer {cfg.shared_token}"},
            timeout=timeout,
        )
        response.raise_for_status()
        camera = response.json()
        cfg.node_id, cfg.device_token = camera["node_id"], camera["key"]
    except (requests.RequestException, ValueError, KeyError) as exc:
        log.warning("Couldn't add this camera to the dashboard yet, will try again: %s", exc)
        return False
    (cfg.data_dir / "camera.json").write_text(json.dumps({"node_id": cfg.node_id, "key": cfg.device_token}))
    log.info("Added to the dashboard as camera %s (%s), with its own key", cfg.node_id, camera.get("name", ""))
    return True


def load_camera(cfg):
    """Uses the camera ID and key kept from when this camera added itself. False if none."""
    try:
        camera = json.loads((cfg.data_dir / "camera.json").read_text())
        cfg.node_id, cfg.device_token = camera["node_id"], camera["key"]
        return True
    except (OSError, ValueError, KeyError):
        return False


def forget_camera(cfg):
    (cfg.data_dir / "camera.json").unlink(missing_ok=True)


def send_heartbeat(server_url, node_id, token, live_view, board_id=BOARD_ID):
    """Tell the server this camera is alive and whether it offers live view.

    Returns the settings from the dashboard, or None if the server couldn't be reached.
    """
    if not server_url:
        return None
    try:
        response = requests.post(
            f"{server_url}/api/nodes/{node_id}/heartbeat",
            json={"live_view": live_view},
            headers={"Authorization": f"Bearer {token}", "X-Board-Id": board_id},
            timeout=10,
        )
        response.raise_for_status()
        return response.json().get("settings")
    except requests.HTTPError as exc:
        log.warning("Heartbeat failed: %s", exc)
        return {"_rejected": True} if exc.response is not None and exc.response.status_code == 401 else None
    except (requests.RequestException, ValueError) as exc:
        log.warning("Heartbeat failed: %s", exc)
        return None


def flush_outbox(store, server_url, node_id, token):
    if not server_url:
        return
    url = f"{server_url}/api/nodes/{node_id}/readings"
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json", "X-Board-Id": BOARD_ID}
    for reading_id, payload in store.pending():
        try:
            response = requests.post(url, data=payload, headers=headers, timeout=15)
        except requests.RequestException as exc:
            log.warning("Server unreachable, will retry later: %s", exc)
            return
        if response.ok:
            store.remove(reading_id)
        elif response.status_code in (400, 422):
            # The server will never accept this one, so don't let it block the queue.
            log.error("Server rejected reading %s: %s", reading_id, response.text)
            store.remove(reading_id)
        else:
            log.warning("Server returned %s, will retry later", response.status_code)
            return

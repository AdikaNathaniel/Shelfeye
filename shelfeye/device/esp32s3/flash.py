"""Flash a ShelfEye board and give it its own camera ID, in one command.

    python flash.py --id shelf-3                 # finds the board's USB port by itself
    python flash.py --id shelf-3 --port COM7     # or name the port

It uploads the firmware, then the settings file (data/.env) with
SHELFEYE_NODE_ID set to the ID you give. data/.env itself is never changed:
the ID is written into a temporary copy. Then it watches the board start up and
prints the camera ID and number the dashboard gave it.

Notes
  * The ID: lowercase letters, digits and dashes, up to 40 characters, not only
    digits (digits-only are camera numbers: Camera 1, 2, 3, ...).
  * If another board already has that ID, the server gives this one a different
    ID (e.g. shelf-3-a1b2) so they never mix. The script prints what it got.
  * A board that was set up before keeps its old camera, whatever ID you pass.
    To give it a new one, remove its camera on the dashboard's Cameras page
    first; it then adds itself again under the new ID.
  * Uploading the settings resets the board's saved counts (they come back with
    its next count).

Options
  --skip-firmware   only upload the settings (e.g. to change the ID of a board
                    that already has the latest firmware)
  --env             PlatformIO environment: dfrobot (default) or esp32s3cam
  --no-watch        don't watch the start-up log
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
ESPRESSIF_USB_VID = 0x303A  # the ESP32-S3's own USB port


def fail(message):
    print(f"\nError: {message}")
    sys.exit(1)


def find_port():
    try:
        from serial.tools import list_ports
    except ImportError:
        fail("couldn't look for the board (pyserial isn't installed). Pass --port COMx.")
    boards = [p.device for p in list_ports.comports() if p.vid == ESPRESSIF_USB_VID]
    if not boards:
        fail("no ESP32-S3 board found on USB. Plug it in (data cable), or pass --port COMx.")
    if len(boards) > 1:
        fail(f"more than one board plugged in ({', '.join(boards)}). Pass --port to pick one.")
    return boards[0]


def settings_with_id(node_id):
    """A temporary copy of data/ whose .env has SHELFEYE_NODE_ID=node_id."""
    source = os.path.join(HERE, "data")
    if not os.path.isfile(os.path.join(source, ".env")):
        fail("data/.env is missing. Copy .env.example to data/.env and fill it in first.")
    folder = tempfile.mkdtemp(prefix="shelfeye-data-")
    shutil.copytree(source, folder, dirs_exist_ok=True)
    env_path = os.path.join(folder, ".env")
    with open(env_path, encoding="utf-8") as f:
        lines = f.read().splitlines()
    lines = [line for line in lines if not line.strip().startswith("SHELFEYE_NODE_ID=")]
    # A key set by hand belongs to one camera ID; this board should add itself instead.
    if any(line.strip().startswith("SHELFEYE_CAMERA_KEY=") and line.split("=", 1)[1].strip() for line in lines):
        print("Note: SHELFEYE_CAMERA_KEY is set in data/.env; leaving it out so this board gets its own key.")
        lines = [line for line in lines if not line.strip().startswith("SHELFEYE_CAMERA_KEY=")]
    lines.insert(0, f"SHELFEYE_NODE_ID={node_id}")
    with open(env_path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")
    return folder


def platformio(args, extra_env=None):
    env = {**os.environ, **(extra_env or {})}
    print(f"\n> python -m platformio {' '.join(args)}")
    result = subprocess.run([sys.executable, "-m", "platformio", *args], cwd=HERE, env=env)
    if result.returncode != 0:
        fail("the upload failed. If it couldn't connect: hold BOOT, tap RESET, release BOOT, and run this again.")


def watch(port, seconds=150):
    """Shows the start-up log until the board reports which camera it is."""
    try:
        import serial
    except ImportError:
        print("\n(pyserial isn't installed, so skipping the start-up log. Check the dashboard's Cameras page.)")
        return
    print(f"\nWatching the board start up (up to {seconds} s)...")
    deadline = time.time() + seconds
    device = None
    while time.time() < deadline and device is None:
        try:
            device = serial.Serial(port, 115200, timeout=1)
        except serial.SerialException:
            time.sleep(1)  # the board is still restarting
    if device is None:
        print("Couldn't open the port to watch. Check the dashboard's Cameras page.")
        return
    added = ready = refused = None
    with device:
        while time.time() < deadline:
            line = device.readline().decode("utf-8", "replace").rstrip()
            if not line:
                continue
            if "key=" not in line:  # don't print the local view link's key
                print("  " + line)
            m = re.search(r'Added to the dashboard as camera "([^"]+)"', line)
            if m:
                added = m.group(1)
            if "Couldn't add this board to the dashboard" in line:
                refused = line.strip()
            m = re.search(r"ShelfEye (\S+) ready", line)
            if m:
                ready = m.group(1)
                break
            if "can't start" in line:
                break
    if added:
        print(f"\nDone. This board was added to the dashboard as camera \"{added}\".")
        print("Its camera number (Camera 1, 2, ...) shows on the dashboard's Cameras page.")
    elif refused:
        print("\nFlashed, but the board could NOT add itself to the dashboard yet:")
        print("  " + refused)
        print("It keeps trying every 5 minutes. A 401 means the device token in data/.env doesn't match the server's;")
        print("a 5xx is a server problem.")
    elif ready:
        print(f"\nDone. This board runs as camera \"{ready}\" (it was added to the dashboard before).")
    else:
        print("\nDidn't see the board report its camera yet. Check the log above, or the dashboard's Cameras page.")


def main():
    parser = argparse.ArgumentParser(description="Flash a ShelfEye board with its own camera ID.")
    parser.add_argument("--id", required=True, help="camera ID for this board, e.g. shelf-3")
    parser.add_argument("--port", help="the board's USB port, e.g. COM7 (found automatically if left out)")
    parser.add_argument("--env", default="dfrobot", choices=["dfrobot", "esp32s3cam"])
    parser.add_argument("--skip-firmware", action="store_true", help="only upload the settings")
    parser.add_argument("--no-watch", action="store_true", help="don't watch the start-up log")
    args = parser.parse_args()

    node_id = args.id.strip().lower()
    if not ID_PATTERN.match(node_id) or node_id.isdigit():
        fail("the ID must be lowercase letters, digits and dashes (up to 40), and not only digits, e.g. shelf-3")
    port = args.port or find_port()
    print(f"Board on {port}, camera ID {node_id}")

    if not args.skip_firmware:
        platformio(["run", "-e", args.env, "-t", "upload", "--upload-port", port])
    folder = settings_with_id(node_id)
    try:
        # PLATFORMIO_DATA_DIR makes uploadfs use the temporary copy instead of data/.
        platformio(["run", "-e", args.env, "-t", "uploadfs", "--upload-port", port], {"PLATFORMIO_DATA_DIR": folder})
    finally:
        shutil.rmtree(folder, ignore_errors=True)  # it holds the secrets from .env

    if not args.no_watch:
        watch(port)


if __name__ == "__main__":
    main()

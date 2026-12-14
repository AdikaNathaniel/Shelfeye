# ShelfEye backend on Render

This directory contains the complete FastAPI service for Render. [`app.py`](app.py) is the entry point. [`requirements.txt`](requirements.txt) covers the Python runtime dependencies, and [`models/`](models/) contains the model files the service loads. The API includes authentication, inventory, node check-ins, live streaming, and camera firewall policy.

## Render configuration reference

These values assume the deployment checkout starts one level above `shelfeye/` and the Render service uses the Python runtime. Render runs the build and start commands from the configured root directory. [Render monorepo root directories](https://render.com/docs/monorepo-support) · [Render's FastAPI guide](https://render.com/docs/deploy-fastapi)

| Setting | Value |
| --- | --- |
| Root Directory | `shelfeye/server` |
| Build Command | `pip install -r requirements.txt` |
| Start Command | `uvicorn app:app --host 0.0.0.0 --port $PORT --workers 1 --ws-max-size 2097152` |

If a checkout starts inside `shelfeye/`, the equivalent root directory is `server`. The live stream uses in-process frame buffers, so this configuration uses a single worker. See [live stream implementation](live.py).

Use [`.env.example`](.env.example) for the settings and set production values in Render's environment settings. `MONGODB_URI` connects the backend to MongoDB, and `SHELFEYE_DEVICE_TOKEN` is the shared device enrollment credential. `SHELFEYE_FIREWALL_ADMIN_IDS` enables firewall administration for the approved account IDs when using that feature. Keep live credentials in the hosting environment or a local `.env` file for development.

Set `SHELFEYE_ACCESS_ADMIN_IDS` to the comma-separated IDs of existing accounts allowed to manage cameras, Wi-Fi, and viewing permissions. The signed-in `GET /api/auth/me` response includes the account ID. Configure at least one access administrator to manage viewing grants. Other accounts need a grant for each node they can view. Leave `SHELFEYE_SECURE_COOKIES` unset for HTTPS.

## Local startup

In PowerShell, start in this directory with a configured local `.env` or environment variables. To test over plain HTTP, set `SHELFEYE_SECURE_COOKIES=0` in the local environment.

```powershell
python -m pip install -r requirements.txt
python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

The local API schema is at `http://127.0.0.1:8000/openapi.json`. A successful schema request checks that the service loaded. Use a signed-in inventory or node request to verify the database connection.

The [dashboard](../dashboard/) runs separately and forwards API requests to `SHELFEYE_API_URL`. The [iWFCam bridge and Pi relay](../device/iwfcam-rtsp-main/README.md) and the [Windows firewall service](../device/firewall-service/README.md) run on their respective local devices. See the [API reference](../documentation/API.md) for device and dashboard endpoints.

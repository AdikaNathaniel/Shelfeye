# Count took more than 3 minutes to update (2 December 2026)

The count has updated and reached the dashboard. Reload the Inventory page and you should see:

| Product | Count now | Change |
|---|---|---|
| Epilim Chrono 300 | 1 | 0 → 1 (+1) |
| Epilim Chrono 500 | 1 | 2 → 1 (−1) |

The log shows "Reading sent to the dashboard", and the shelf photo was uploaded too.

## Why it took more than 3 minutes

1. **The live view was open.** Counting pauses while the live view is open. The board only resumed counting once it closed, at 09:47.
2. **OpenAI took about 1.5 minutes.** It sent the photo at 09:47:24 and got the answer at 09:49:04. Most of that is uploading a 196 KB photo over the phone hotspot; the shelf photo upload alone took 16 seconds.
3. **It only counts when something changes.** The board takes a photo every 3 minutes but only sends it to OpenAI if the shelf has changed, or every 30 minutes as a regular recount.

So after you move a box, expect the dashboard to update within about 3–6 minutes, as long as the live view is closed.

## Faster updates

- **Lower `CAPTURE_INTERVAL_SECONDS`** in `data/.env`, for example from 180 to 60. It only costs OpenAI calls when something actually changed.
- **Use a faster Wi-Fi connection than the phone hotspot**, which shortens the upload.

## Board log (times in UTC)

```
Live view ended, counting resumed
2026-12-02T09:47:24+00:00 Counting: first photo since start-up
Sending the photo to OpenAI (196 KB)
2026-12-02T09:49:04+00:00 OpenAI read 2 product(s):
2026-12-02T09:49:04+00:00   Epilim Chrono 500 x1  (label: "Epilim CHRONO 500 Controlled Release Tablets sodium valproate tablets 100 tablets")
2026-12-02T09:49:04+00:00   Epilim Chrono 300 x1  (label: "Epilim CHRONO 300 Controlled Release Tablets sodium valproate tablets")
2026-12-02T09:49:05+00:00 Epilim Chrono 300: 0 -> 1 (+1)
2026-12-02T09:49:05+00:00 Epilim Chrono 500: 2 -> 1 (-1)
Shelf photo sent (196 KB in 16259 ms)
Reading sent to the dashboard
```

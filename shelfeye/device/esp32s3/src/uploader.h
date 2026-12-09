// Talks to the ShelfEye server (the Pi's uploader.py): heartbeat and readings.
#pragma once
#include <Arduino.h>

#include "config.h"

namespace uploader {

// Tells the server this camera is alive; applies the dashboard's settings it sends back.
bool sendHeartbeat(const Config& cfg);
// The HTTP status of the last heartbeat (401: the server doesn't accept this board's key).
int lastHeartbeatStatus();

// Adds this board to the dashboard as its own camera (or gets a new key for it, if it
// was added before), and keeps the camera ID and key it gets in the board's memory.
// On success, `cfg` uses them. Needs the shared device token.
bool enroll(Config& cfg);

// Tells the server how switching to a network from the Settings page went.
bool reportWifi(const Config& cfg, const String& id, bool ok, const String& ssid, const String& error);

// Sends queued readings, oldest first. Anything unsent stays queued for next time.
void flushOutbox(const Config& cfg);

// Sends the counted photo for the dashboard's Shelf view. One try, not queued:
// photos are too big for the flash outbox, and the counts never depend on them.
bool sendPhoto(const Config& cfg, const String& readingId, const String& capturedAt, const uint8_t* jpeg,
               size_t len);

}  // namespace uploader

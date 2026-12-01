// Talks to the ShelfEye server (the Pi's uploader.py): heartbeat and readings.
#pragma once
#include <Arduino.h>

#include "config.h"

namespace uploader {

// Tells the server this camera is alive; applies the dashboard's settings it sends back.
bool sendHeartbeat(const Config& cfg);

// Sends queued readings, oldest first. Anything unsent stays queued for next time.
void flushOutbox(const Config& cfg);

// Sends the counted photo for the dashboard's Shelf view. One try, not queued:
// photos are too big for the flash outbox, and the counts never depend on them.
bool sendPhoto(const Config& cfg, const String& readingId, const String& capturedAt, const uint8_t* jpeg,
               size_t len);

}  // namespace uploader

// Local storage of counts, unsent readings and settings (the Pi's store.py).
//
//   /shelfeye/counts.json          {"Product": count, ...}
//   /shelfeye/outbox/<id>.json     readings waiting to be sent to the server
//   /shelfeye/last.fp              fingerprint of the last counted photo (for deep sleep)
//   Preferences "shelfeye"         settings from the dashboard (photo retention), and the
//                                  camera ID and key this board got when it added itself
//                                  (kept there, so uploading new settings files doesn't lose them)
#pragma once
#include <Arduino.h>
#include <map>
#include <vector>

#include "vision.h"

struct Change {
  String name;
  int previous;
  int current;
};

namespace store {

void begin();

std::map<String, int> currentCounts();
// Saves new counts and returns what changed. Products missing from `items` count as 0.
std::vector<Change> applyReading(const std::vector<Item>& items, const String& capturedAt);

void queue(const String& readingId, const String& payloadJson);
std::vector<String> pendingIds();   // oldest first
bool readPending(const String& id, String& payload);
void removePending(const String& id);

uint32_t keepImagesDays(uint32_t fallback);  // the dashboard's value if it ever sent one
void setKeepImagesDays(uint32_t days);

// The camera ID and key this board got from the server when it added itself.
bool loadCamera(String& nodeId, String& key);
void saveCamera(const String& nodeId, const String& key);
void clearCamera();

// The picture rotation chosen on the local view page (degrees clockwise). It wins
// over ROTATE in the settings file, until that setting itself is changed.
int savedRotation(int fromSettings);
void saveRotation(int degrees);

bool saveFingerprint(const uint8_t* fp);
bool loadFingerprint(uint8_t* fp);

}  // namespace store

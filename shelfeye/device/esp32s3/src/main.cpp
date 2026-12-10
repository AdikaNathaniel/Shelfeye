// ShelfEye firmware for the ESP32-S3: capture -> detect change -> count with OpenAI
// -> store in flash -> push to the server. A port of device/shelfeye_device/main.py.
//
// Every CAPTURE_INTERVAL_SECONDS it takes a photo and compares a small greyscale
// fingerprint with the last counted photo. When the shelf changed (or a recount
// is due), it takes a second photo SETTLE_SECONDS later and counts it only if the
// shelf has settled, so a hand reaching in isn't counted.
//
// A pick event (POST /api/nodes/<id>/pick on the server, or "Count now" on the
// dashboard) starts a count straight away, whatever the photo shows. With
// COUNT_MODE=pick those, plus one count at start-up, are the only counts.
#include <Arduino.h>
#include <ArduinoJson.h>
#include <WiFi.h>
#include <esp_sleep.h>
#include <esp_task_wdt.h>

#include "camera.h"
#include "config.h"
#include "imaging.h"
#include "live_view.h"
#include "iwfcam_relay.h"
#include "net.h"
#include "storage.h"
#include "store.h"
#include "uploader.h"
#include "vision.h"
#include "wifi_change.h"

static const uint32_t SETTLE_SECONDS = 10;      // gap between the photo showing a change and the one confirming it
static const uint32_t HEARTBEAT_SECONDS = 300;
static const uint32_t NETWORK_RETRY_SECONDS = 15;
static const uint32_t RETRY_SECONDS = 30;       // after a skipped count, try again this soon
// The settle check only has to catch a hand or box in motion, which changes far
// more than this; smaller differences are sensor noise (the GC2145 is noisy).
static const float SETTLE_THRESHOLD = 0.05f;
static bool retrySoon = false;
// OpenAI refused the last photo (e.g. an expired key or no credit): retrying in 30 s
// can't help, and each try keeps the camera busy for a minute or two, which blocks
// live view. Wait for the normal interval instead.
static bool openaiRefused = false;
// Something that never stops moving (a curtain in a breeze, a fan, a loose camera)
// would otherwise block counting forever: after this many "still moving" tries
// in a row (about 2 minutes), count anyway. A hand reaching in is gone long before.
static const int MAX_SETTLE_TRIES = 3;
static int settleTries = 0;
static const uint32_t WATCHDOG_SECONDS = 180;   // restart if the loop hangs longer than this
static const char* IMAGES_DIR = "/shelfeye/images";

static Config cfg;
// Whether this board sends with its own camera key (from when it added itself to the
// dashboard, or from SHELFEYE_CAMERA_KEY), rather than the shared device token.
static bool hasOwnKey = false;
static uint32_t photoWaitStarted = 0;
static uint32_t photoWaitMs = 0;
static bool waitingForPhotoRetry = false;

// Kept in RTC memory, so it survives deep sleep (but not a power cut).
RTC_DATA_ATTR static time_t lastAnalysisAt = 0;
RTC_DATA_ATTR static time_t nextHeartbeatAt = 0;
RTC_DATA_ATTR static bool haveLastAnalyzed = false;

static uint8_t* lastAnalyzed = nullptr;  // fingerprint of the last photo we sent to OpenAI
// lastAnalyzed holds a real fingerprint, possibly saved before a restart. It's what
// the change grid compares against, so a box taken around a restart still gets a
// red mark on the Shelf view page. (haveLastAnalyzed, which triggers the start-up
// count, stays false after a restart.)
static bool haveBaseline = false;
static uint8_t* current = nullptr;
static uint8_t* settled = nullptr;

static bool photoDue() {
  return millis() - photoWaitStarted >= photoWaitMs ||
         (!waitingForPhotoRetry && live_view::countRequested());
}

static void log(const char* fmt, ...) {
  char buf[256];
  va_list args;
  va_start(args, fmt);
  vsnprintf(buf, sizeof(buf), fmt, args);
  va_end(args);
  Serial.printf("%s %s\n", net::clockIsSet() ? net::nowIso().c_str() : "--", buf);
}

static void fail(const String& why) {
  // Nothing useful can run without config or a camera; say why, retry in a minute.
  for (int i = 0; i < 6; i++) {
    Serial.printf("ShelfEye can't start: %s\n", why.c_str());
    delay(10000);
  }
  ESP.restart();
}

static void watchdogInit() {
#if ESP_IDF_VERSION_MAJOR >= 5
  esp_task_wdt_config_t wdt = {.timeout_ms = WATCHDOG_SECONDS * 1000, .idle_core_mask = 0, .trigger_panic = true};
  esp_task_wdt_reconfigure(&wdt);
#else
  esp_task_wdt_init(WATCHDOG_SECONDS, true);
#endif
  esp_task_wdt_add(nullptr);  // watch the loop task
}

static String uuid4() {
  uint8_t b[16];
  esp_fill_random(b, sizeof(b));
  b[6] = (b[6] & 0x0F) | 0x40;
  b[8] = (b[8] & 0x3F) | 0x80;
  char s[37];
  snprintf(s, sizeof(s), "%02x%02x%02x%02x-%02x%02x-%02x%02x-%02x%02x-%02x%02x%02x%02x%02x%02x", b[0], b[1], b[2],
           b[3], b[4], b[5], b[6], b[7], b[8], b[9], b[10], b[11], b[12], b[13], b[14], b[15]);
  return s;
}

// Takes a photo and fingerprints it. With `jpeg`, also hands back the JPEG
// (in PSRAM, caller frees); the camera is already free again for the slow upload.
static bool takePhoto(uint8_t* fp, uint8_t** jpeg = nullptr, size_t* len = nullptr) {
  camera::Photo photo;
  if (!camera::captureStill(photo)) {
    if (!camera::previewing()) log("Couldn't take a photo, will try again next time");
    return false;
  }
  bool ok = imaging::fingerprint(photo, fp);
  if (!ok) log("Couldn't check the photo for changes, will try again next time");
  if (ok && jpeg) {
    *jpeg = photo.jpeg;  // the caller frees it
    *len = photo.len;
    photo.jpeg = nullptr;
  }
  camera::freePhoto(photo);
  return ok;
}

// Counts the products in one photo, saves the result and queues it for the server.
// `changedGrid` marks which parts of the picture changed since the last count
// (imaging::changeGrid), or is empty when there's nothing to compare with.
static bool analyze(const uint8_t* jpeg, size_t len, const String& changedGrid) {
  String capturedAt = net::nowIso();
  String image;
  if (storage::hasSdCard()) {
    image = String("images/") + net::today() + "/" + net::timeOfDay() + ".jpg";
    storage::writeBytes(String("/shelfeye/") + image, jpeg, len);
  }

  std::vector<Item> items;
  String error;
  live_view::holdOff(true);
  bool analyzed = analyzeImage(cfg, jpeg, len, items, error);
  live_view::holdOff(false);
  openaiRefused = !analyzed && error.startsWith("OpenAI returned 4");
  if (!analyzed) {
    log("Analysis failed, will retry %s: %s", openaiRefused ? "at the next regular photo" : "on the next photo",
        error.c_str());
    if (!image.isEmpty()) storage::filesystem().remove(String("/shelfeye/") + image);  // only counted photos are kept
    return false;
  }

  log("OpenAI read %u product(s):", (unsigned)items.size());
  for (const Item& item : items) {
    log("  %s x%d  (label: \"%s\")", item.name.c_str(), item.count, item.labelText.c_str());
  }
  std::vector<Change> changes = store::applyReading(items, capturedAt);
  JsonDocument doc;
  doc["reading_id"] = uuid4();
  doc["node_id"] = cfg.nodeId;
  doc["captured_at"] = capturedAt;
  doc["image"] = image;
  JsonArray outItems = doc["items"].to<JsonArray>();
  for (auto& kv : store::currentCounts()) {
    JsonObject o = outItems.add<JsonObject>();
    o["name"] = kv.first;
    o["count"] = kv.second;
    String label;
    for (const Item& item : items) if (item.name == kv.first) label = item.labelText;
    o["label_text"] = label;
  }
  // Where the picture changed since the last count: the server turns this into
  // red "taken" marks on the Shelf view page when a count drops.
  doc["changed_grid"] = changedGrid;
  doc["grid_w"] = changedGrid.isEmpty() ? 0 : imaging::GRID_W;
  doc["grid_h"] = changedGrid.isEmpty() ? 0 : imaging::GRID_H;
  JsonArray outChanges = doc["changes"].to<JsonArray>();
  for (const Change& c : changes) {
    JsonObject o = outChanges.add<JsonObject>();
    o["name"] = c.name;
    o["previous"] = c.previous;
    o["current"] = c.current;
    o["delta"] = c.current - c.previous;
    log("%s: %d -> %d (%+d)", c.name.c_str(), c.previous, c.current, c.current - c.previous);
  }
  if (changes.empty()) log("No change in counts");
  String payload;
  serializeJson(doc, payload);
  const String readingId = doc["reading_id"].as<String>();
  store::queue(readingId, payload);

  // The photo for the dashboard's Shelf view, straight away while it's in memory.
  if (WiFi.status() == WL_CONNECTED) {
    esp_task_wdt_reset();  // the OpenAI call before this can take a while; give the upload a full watchdog period
    live_view::holdOff(true);
    uploader::sendPhoto(cfg, readingId, capturedAt, jpeg, len);
    live_view::holdOff(false);
  }
  return true;
}

static void deleteOldImages() {
  if (!storage::hasSdCard() || !net::clockIsSet()) return;
  String cutoff = net::dateDaysAgo(store::keepImagesDays(cfg.keepImagesDays));
  File dir = storage::filesystem().open(IMAGES_DIR);
  if (!dir || !dir.isDirectory()) return;
  std::vector<String> old;
  for (File f = dir.openNextFile(); f; f = dir.openNextFile()) {
    String name = String(f.name()).substring(String(f.name()).lastIndexOf('/') + 1);
    if (f.isDirectory() && name < cutoff) old.push_back(name);  // folders are named YYYY-MM-DD
    f.close();
  }
  dir.close();
  for (const String& name : old) storage::removeTree(String(IMAGES_DIR) + "/" + name);
}

// `picked`: a pick event asked for this count, so count even if the photo looks the same.
static void countIfNeeded(bool picked) {
  if (cfg.countOnPickOnly && !picked && haveLastAnalyzed) return;  // waiting for a pick event
  if (!takePhoto(current)) {
    retrySoon = true;  // live view has the camera, or the photo failed
    return;
  }

  String reason;
  float diff = 0;
  time_t now = time(nullptr);
  if (picked) {
    reason = "pick event";
  } else if (!haveLastAnalyzed) {
    reason = "first photo since start-up";
  } else if ((diff = imaging::changedFraction(current, lastAnalyzed)) > cfg.changeThreshold) {
    reason = String("shelf changed (") + String(diff * 100, 1) + "% of the image)";
  } else if (now - lastAnalysisAt > (time_t)cfg.recheckMinutes * 60) {
    reason = String(cfg.recheckMinutes) + "-minute recount";
  }
  if (reason.isEmpty()) {
    if (live_view::countRequested()) return;  // a pick event came in meanwhile: the loop counts it next
    log("Shelf checked: no change (%.1f%% of the image differs), next photo in %u s", diff * 100,
        cfg.captureIntervalSeconds);
    return;
  }

  delay(SETTLE_SECONDS * 1000);
  esp_task_wdt_reset();
  uint8_t* jpeg = nullptr;
  size_t len = 0;
  if (!takePhoto(settled, &jpeg, &len)) return;
  float moving = imaging::changedFraction(settled, current);
  const bool stillMoving = moving > max(cfg.changeThreshold, SETTLE_THRESHOLD);
  if (stillMoving && settleTries < MAX_SETTLE_TRIES) {
    settleTries++;
    log("Counting: %s, but the shelf is still moving (%.1f%% changed in %u s), will try again in %u s (%d/%d)",
        reason.c_str(), moving * 100, SETTLE_SECONDS, RETRY_SECONDS, settleTries, MAX_SETTLE_TRIES);
    retrySoon = true;
  } else {
    if (stillMoving) {
      log("Something in view keeps moving (%.1f%% changed in %u s, %d tries in a row; a curtain, fan or loose "
          "camera?), counting anyway", moving * 100, SETTLE_SECONDS, settleTries + 1);
    }
    settleTries = 0;
    log("Counting: %s", reason.c_str());
    const String grid = haveBaseline ? imaging::changeGrid(lastAnalyzed, settled) : String();
    if (!haveBaseline) log("No earlier photo to compare with, so this count can't place red marks");
    if (!analyze(jpeg, len, grid)) retrySoon = !openaiRefused;
    else {
      memcpy(lastAnalyzed, settled, imaging::FP_SIZE);
      haveLastAnalyzed = true;
      haveBaseline = true;
      lastAnalysisAt = time(nullptr);
      // Kept in flash, so it survives restarts and reflashing (19 KB, once per count).
      store::saveFingerprint(lastAnalyzed);
    }
  }
  free(jpeg);
}

void setup() {
  Serial.setTxBufferSize(4096);  // room for bursts of log lines, so none get cut off
  Serial.begin(115200);
  // Over native USB, give the computer a moment to reconnect so the first lines aren't lost.
  for (int i = 0; i < 30 && !Serial; i++) delay(100);
  delay(500);
  Serial.println("\nShelfEye (ESP32-S3) starting");

  if (!psramFound()) fail("no PSRAM found; check board_build.arduino.memory_type in platformio.ini");
  lastAnalyzed = static_cast<uint8_t*>(ps_malloc(imaging::FP_SIZE));
  current = static_cast<uint8_t*>(ps_malloc(imaging::FP_SIZE));
  settled = static_cast<uint8_t*>(ps_malloc(imaging::FP_SIZE));

  if (!storage::begin()) fail("couldn't open the flash storage; run: python -m platformio run -t uploadfs");
  Serial.printf("Storage: %s\n", storage::name());
  String error;
  if (!loadConfig(cfg, error)) fail(error);
  net::loadCustomCa();
  store::begin();
  iwfcam_relay::pollSerial();

  // After deep sleep, carry on comparing with the last counted photo. After a
  // power-on or reset, count the first photo, as the Pi does.
  if (esp_sleep_get_wakeup_cause() != ESP_SLEEP_WAKEUP_TIMER) {
    haveLastAnalyzed = false;  // RTC memory survives a software reset, so clear it
    nextHeartbeatAt = 0;
  }
  if (haveLastAnalyzed && !store::loadFingerprint(lastAnalyzed)) haveLastAnalyzed = false;
  // Even after a restart, the last counted photo's fingerprint in flash is the
  // baseline for red marks (the start-up count itself still happens, as before).
  haveBaseline = haveLastAnalyzed || store::loadFingerprint(lastAnalyzed);

  if (!camera::begin(cfg.frameSize, cfg.jpegQuality)) fail("camera didn't start");
  camera::setRotation(store::savedRotation(cfg.rotate));  // as last set on the local view page, else ROTATE
  {
    String ssid, password;  // a network set from the dashboard's Settings page, tried first
    if (store::loadWifi(cfg.wifiSsid, ssid, password)) {
      net::setSavedWifi(ssid, password);
      Serial.printf("Wi-Fi: using %s, set from the dashboard (%s from the settings file is the fallback)\n",
                    ssid.c_str(), cfg.wifiSsid.c_str());
    }
  }
  {
    // The name on the Wi-Fi network: "Node-3" once the dashboard has numbered this
    // board, else its camera ID (as last known; a new board learns its ID a moment later).
    String id, key;
    const int number = store::savedNumber();
    const String name = number > 0 ? "Node-" + String(number)
                        : (!cfg.keyInSettings && store::loadCamera(id, key)) ? id : cfg.nodeId;
    net::setDeviceName(name);
    Serial.printf("Name on the Wi-Fi network: %s\n", name.c_str());
  }
  net::connectWifi(cfg);
  if (!net::syncClock()) log("Clock not set yet (needed for HTTPS); will keep trying");

  // This board's own camera on the dashboard: kept from when it added itself, or added
  // now. (Before live view starts, which uses the camera ID and key.)
  hasOwnKey = cfg.keyInSettings;
  if (!hasOwnKey) {
    String id, key;
    if (store::loadCamera(id, key)) {
      cfg.nodeId = id;
      cfg.deviceToken = key;
      hasOwnKey = true;
    } else if (WiFi.status() == WL_CONNECTED && net::clockIsSet()) {
      hasOwnKey = uploader::enroll(cfg);
    }
  }

  watchdogInit();
  live_view::start(cfg);  // remote and/or local live view, as configured
  iwfcam_relay::start(cfg);
  if (cfg.countOnPickOnly) {
    log("ShelfEye %s ready: counting on pick events only (COUNT_MODE=pick)%s", cfg.nodeId.c_str(),
        cfg.liveView ? "" : "; pick events arrive with the 5-minute check-in, as live view is off");
  } else {
    log("ShelfEye %s ready: photo every %u s, and on pick events, %s", cfg.nodeId.c_str(), cfg.captureIntervalSeconds,
        cfg.deepSleep ? "deep sleep between photos" : "staying awake");
  }
}

void loop() {
  esp_task_wdt_reset();
  iwfcam_relay::pollSerial();
  wifi_change::applyIfOffered(cfg);  // a new network from the Settings page (takes up to ~1 minute)
  if (net::takeRenameRequest()) {  // the dashboard gave this board its number: show it on the Wi-Fi network
    log("Reconnecting to Wi-Fi so the network shows this board's new name");
    WiFi.disconnect();
    net::connectWifi(cfg);
  }
  esp_task_wdt_reset();
  const bool online = net::connectWifi(cfg) && (net::clockIsSet() || net::syncClock());

  if (online && time(nullptr) >= nextHeartbeatAt) {
    if (!hasOwnKey && uploader::enroll(cfg)) {
      log("Restarting to use camera %s", cfg.nodeId.c_str());  // so live view starts with the new ID and key
      Serial.flush();
      ESP.restart();
    }
    const bool checkedIn = uploader::sendHeartbeat(cfg);
    nextHeartbeatAt = time(nullptr) + (checkedIn ? HEARTBEAT_SECONDS : NETWORK_RETRY_SECONDS);
    if (hasOwnKey && !cfg.keyInSettings && uploader::lastHeartbeatStatus() == 401) {
      // A new key was made, or the camera was removed, on the dashboard: add it again.
      log("The server no longer accepts this board's key; adding it to the dashboard again");
      store::clearCamera();
      Serial.flush();
      ESP.restart();
    }
  }
  esp_task_wdt_reset();

  const bool takeCount = net::clockIsSet() && photoDue();
  if (takeCount) {  // readings need a real timestamp
    iwfcam_relay::pauseForCount();
    const bool picked = live_view::takeCountRequest();
    countIfNeeded(picked);
    if (picked && retrySoon) live_view::requestCount("again, the last try didn't count");  // keep it until it counts
  }
  esp_task_wdt_reset();

  if (online) uploader::flushOutbox(cfg);
  if (takeCount) iwfcam_relay::resumeAfterCount();
  deleteOldImages();
  esp_task_wdt_reset();

  if (cfg.deepSleep) {
    log("Sleeping %u s", cfg.captureIntervalSeconds);
    Serial.flush();
    WiFi.disconnect(true);
    esp_sleep_enable_timer_wakeup((uint64_t)cfg.captureIntervalSeconds * 1000000ULL);
    esp_deep_sleep_start();  // wakes up in setup()
  }
  if (takeCount) {
    waitingForPhotoRetry = retrySoon;
    const uint32_t wait = retrySoon ? min(RETRY_SECONDS, cfg.captureIntervalSeconds) : cfg.captureIntervalSeconds;
    photoWaitStarted = millis();
    photoWaitMs = wait * 1000UL;
    retrySoon = false;
  }
  // Service the network independently of the photo timer.
  const uint32_t waitStarted = millis();
  while (true) {
    iwfcam_relay::pollSerial();
    if (net::clockIsSet() && photoDue()) break;
    if (!online && millis() - waitStarted >= NETWORK_RETRY_SECONDS * 1000UL) break;
    if (wifi_change::isOffered()) break;
    if (net::renamePending()) break;  // a new name on the Wi-Fi network: reconnect now, not after the wait
    if (online && (WiFi.status() != WL_CONNECTED || time(nullptr) >= nextHeartbeatAt)) break;
    delay(250);
    esp_task_wdt_reset();
  }
}

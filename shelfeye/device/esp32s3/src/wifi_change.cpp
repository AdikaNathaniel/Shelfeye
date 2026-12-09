#include "wifi_change.h"

#include <WiFi.h>

#include <mutex>

#include "net.h"
#include "store.h"
#include "uploader.h"

namespace wifi_change {

static const uint32_t TRY_MS = 30000;  // how long to try the new network

static std::mutex lock;
static bool offered = false;
static String offerId, offerSsid, offerPassword;

void offer(const String& id, const String& ssid, const String& password) {
  if (id.isEmpty() || ssid.isEmpty()) return;
  std::lock_guard<std::mutex> guard(lock);
  if (offered && offerId == id) return;
  offered = true;
  offerId = id;
  offerSsid = ssid;
  offerPassword = password;
  Serial.printf("New Wi-Fi network from the dashboard: %s\n", ssid.c_str());
}

bool isOffered() {
  std::lock_guard<std::mutex> guard(lock);
  return offered;
}

void applyIfOffered(const Config& cfg) {
  String id, ssid, password;
  {
    std::lock_guard<std::mutex> guard(lock);
    if (!offered) return;
    offered = false;
    id = offerId;
    ssid = offerSsid;
    password = offerPassword;
    offerPassword = "";
  }

  const String before = WiFi.SSID();
  Serial.printf("Switching Wi-Fi from %s to %s (trying for %u s)\n", before.c_str(), ssid.c_str(),
                (unsigned)(TRY_MS / 1000));
  String why;
  bool ok = net::joinWifi(ssid, password, TRY_MS, why);
  if (ok && !uploader::sendHeartbeat(cfg)) {
    ok = false;
    why = "joined " + ssid + ", but couldn't reach the ShelfEye server from it (no internet on that network?)";
    Serial.println(why);
  }

  if (ok) {
    store::saveWifi(ssid, password);
    net::setSavedWifi(ssid, password);
    Serial.printf("Now using Wi-Fi %s; kept for next time (%s in the settings file stays as the fallback)\n",
                  ssid.c_str(), cfg.wifiSsid.c_str());
  } else {
    Serial.printf("Going back to the previous Wi-Fi network: %s\n", why.c_str());
    WiFi.disconnect();
    net::connectWifi(cfg);  // the saved network (if any), then the settings file's
  }

  // Tell the dashboard, from whichever network we're on now. A few tries, since
  // the connection has only just come up.
  for (int attempt = 0; attempt < 3; attempt++) {
    if (uploader::reportWifi(cfg, id, ok, WiFi.SSID(), why)) break;
    delay(3000);
  }
}

}  // namespace wifi_change

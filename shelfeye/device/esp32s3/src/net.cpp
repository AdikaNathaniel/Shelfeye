#include "net.h"

#include <WiFi.h>
#include <time.h>

#include "certs.h"
#include "storage.h"

namespace net {

static String customCa;  // kept alive for as long as the clients use it

void loadCustomCa() {
  String pem;
  if (storage::readFile("/ca.pem", pem) && pem.indexOf("BEGIN CERTIFICATE") >= 0) {
    customCa = pem;
    Serial.println("Using /ca.pem for HTTPS certificates");
  }
}

static String savedSsid, savedPassword;  // set from the dashboard; tried first
static String deviceName;                 // shown on the Wi-Fi network, e.g. "Node-3"
static volatile bool renameWanted = false;

void setDeviceName(const String& name) {
  if (name.isEmpty() || name == deviceName) return;
  const bool wasSet = !deviceName.isEmpty();
  deviceName = name;
  if (wasSet || WiFi.status() == WL_CONNECTED) renameWanted = true;  // reconnect so the network sees it
}

bool renamePending() { return renameWanted; }

bool takeRenameRequest() {
  const bool wanted = renameWanted;
  renameWanted = false;
  return wanted;
}

void setSavedWifi(const String& ssid, const String& password) {
  savedSsid = ssid;
  savedPassword = password;
}

bool joinWifi(const String& ssid, const String& password, uint32_t timeoutMs, String& why) {
  WiFi.disconnect();
  delay(200);
  if (!deviceName.isEmpty()) {
    // The name is only sent when the Wi-Fi interface starts, so restart it with the name set.
    WiFi.mode(WIFI_MODE_NULL);
    WiFi.setHostname(deviceName.c_str());
  }
  WiFi.mode(WIFI_STA);
  WiFi.setSleep(true);  // modem sleep between packets saves battery
  WiFi.setAutoReconnect(true);
  WiFi.begin(ssid.c_str(), password.isEmpty() ? nullptr : password.c_str());
  uint32_t started = millis();
  wl_status_t status = WiFi.status();
  while ((status = WiFi.status()) != WL_CONNECTED && millis() - started < timeoutMs) delay(250);
  if (status == WL_CONNECTED) {
    Serial.printf("Wi-Fi connected to %s, IP %s\n", ssid.c_str(), WiFi.localIP().toString().c_str());
    return true;
  }
  why = status == WL_NO_SSID_AVAIL ? String("network not found (out of range, or the name is wrong)")
        : status == WL_CONNECT_FAILED ? String("the network refused to connect (wrong password?)")
        : "no connection within " + String(timeoutMs / 1000) + " s (wrong password, or a weak signal?)";
  Serial.printf("Wi-Fi: couldn't connect to %s: %s\n", ssid.c_str(), why.c_str());
  return false;
}

bool connectWifi(const Config& cfg, uint32_t timeoutMs) {
  if (WiFi.status() == WL_CONNECTED) return true;
  String why;
  if (!savedSsid.isEmpty()) {  // the network set from the dashboard comes first
    if (joinWifi(savedSsid, savedPassword, timeoutMs, why)) return true;
    if (savedSsid == cfg.wifiSsid) return false;
    Serial.printf("Wi-Fi: trying the settings file's network, %s, instead\n", cfg.wifiSsid.c_str());
  }
  return joinWifi(cfg.wifiSsid, cfg.wifiPassword, timeoutMs, why);
}

bool ensureWifi(const Config& cfg) {
  if (WiFi.status() == WL_CONNECTED) return true;
  WiFi.disconnect();
  return connectWifi(cfg);
}

bool clockIsSet() { return time(nullptr) > 1700000000; }  // after Nov 2023

bool syncClock(uint32_t timeoutMs) {
  configTime(0, 0, "pool.ntp.org", "time.google.com", "time.cloudflare.com");
  uint32_t started = millis();
  while (!clockIsSet() && millis() - started < timeoutMs) delay(200);
  return clockIsSet();
}

static String format(const char* pattern, time_t t) {
  struct tm tm;
  gmtime_r(&t, &tm);
  char buf[40];
  strftime(buf, sizeof(buf), pattern, &tm);
  return buf;
}

String nowIso() { return format("%Y-%m-%dT%H:%M:%S+00:00", time(nullptr)); }
String today() { return format("%Y-%m-%d", time(nullptr)); }
String timeOfDay() { return format("%H%M%S", time(nullptr)); }
String dateDaysAgo(uint32_t days) { return format("%Y-%m-%d", time(nullptr) - (time_t)days * 86400); }

bool Connection::begin(HTTPClient& http, const String& url, uint32_t timeoutMs, bool keepOpen) {
  http.setReuse(keepOpen);
  http.setConnectTimeout(15000);
  http.setTimeout(min<uint32_t>(timeoutMs, 65000));  // HTTPClient takes a 16-bit value
  if (url.startsWith("https://")) {
    secure_.setCACert(customCa.isEmpty() ? ROOT_CA_BUNDLE : customCa.c_str());
    secure_.setTimeout(timeoutMs / 1000);
    return http.begin(secure_, url);
  }
  return http.begin(plain_, url);
}

void setupTls(WiFiClientSecure& client, uint32_t timeoutMs) {
  client.setCACert(customCa.isEmpty() ? ROOT_CA_BUNDLE : customCa.c_str());
  client.setTimeout(timeoutMs / 1000);  // seconds; only covers connecting
  // The read timeout (readBytes, readStringUntil) is separate and defaults to 1 s.
  static_cast<Stream&>(client).setTimeout(timeoutMs);
}

void Connection::close() {
  secure_.stop();
  plain_.stop();
}

}  // namespace net

#include "iwfcam_relay.h"

#if defined(CAMERA_MODEL_DFROBOT_DFR1154)

#include <ArduinoJson.h>
#include <Preferences.h>
#include <WiFi.h>
#include <atomic>
#include <esp_task_wdt.h>
#include <lwip/sockets.h>

#include "net.h"
#include "ws_client.h"

namespace iwfcam_relay {
namespace {

constexpr unsigned MAX_PACKETS = 128;
constexpr unsigned MAX_FRAGMENT = 1500;
constexpr size_t MAX_FRAME = 96 * 1024;
constexpr uint32_t NETWORK_RETRY_MS = 5000;
constexpr uint32_t FRAME_INTERVAL_MS = 125;  // Cap this second feed at 8 fps during the trial.
constexpr uint32_t FRESH_MS = 8000;
constexpr uint32_t HEARTBEAT_MS = 60000;

struct Settings {
  IPAddress address;
  String nodeId;
  String boardId;
  String key;
  String cameraCredential;
};

Settings settings;
String serverUrl;
SemaphoreHandle_t frameLock;
SemaphoreHandle_t networkLock;
std::atomic<bool> receiverRunning{false};
std::atomic<bool> primaryCounting{false};
std::atomic<uint32_t> lastFrameAt{0};
uint8_t* latestFrame;
size_t latestSize;
uint32_t frameSequence;

// The iWFCam bridge's UDP framing uses a frame number and fragment number.
// Retain fragments for one frame and assemble only complete JPEGs.
struct Assembly {
  uint8_t* fragments;
  uint16_t sizes[MAX_PACKETS]{};
  uint16_t frameId = 0;
  bool started = false;
  unsigned end = 0;

  void reset(uint16_t id) {
    memset(sizes, 0, sizeof(sizes));
    frameId = id;
    started = true;
    end = 0;
  }

  void add(uint16_t id, uint16_t index, const uint8_t* data, size_t length) {
    if (index >= MAX_PACKETS || length > MAX_FRAGMENT || length == 0) return;
    if (!started) reset(id);
    if (id != frameId) {
      if (static_cast<int16_t>(id - frameId) <= 0) return;  // late fragment of an older frame
      reset(id);
    }
    // The tested camera adds a short trailer after the JPEG end marker.
    const size_t searchStart = length > 16 ? length - 16 : 0;
    for (size_t tail = length; tail >= searchStart + 2; --tail) {
      if (data[tail - 2] == 0xff && data[tail - 1] == 0xd9) {
        end = index + 1;
        length = tail;
        break;
      }
    }
    memcpy(fragments + index * MAX_FRAGMENT, data, length);
    sizes[index] = length;
    if (end == 0 || sizes[0] < 2 || fragments[0] != 0xff || fragments[1] != 0xd8) return;
    size_t total = 0;
    for (unsigned i = 0; i < end; ++i) {
      if (sizes[i] == 0) return;
      total += sizes[i];
    }
    if (total > MAX_FRAME) {
      end = 0;
      return;
    }
    xSemaphoreTake(frameLock, portMAX_DELAY);
    size_t offset = 0;
    for (unsigned i = 0; i < end; ++i) {
      memcpy(latestFrame + offset, fragments + i * MAX_FRAGMENT, sizes[i]);
      offset += sizes[i];
    }
    latestSize = total;
    ++frameSequence;
    lastFrameAt = millis();
    xSemaphoreGive(frameLock);
    end = 0;
  }
};

uint16_t le16(const uint8_t* data) {
  return data[0] | (static_cast<uint16_t>(data[1]) << 8);
}

bool receiveFragment(Assembly& assembly, const uint8_t* packet, size_t length) {
  if (length < 24 || memcmp(packet, "2TEG", 4) != 0 || le16(packet + 4) != 3) return false;
  const uint32_t size = le16(packet + 20) | (static_cast<uint32_t>(le16(packet + 22)) << 16);
  if (size == 0 || size > MAX_FRAGMENT || size > length - 24) return false;
  size_t offset = 8 + le16(packet + 6);
  if (offset < 24 + size || offset > length) offset = length;
  assembly.add(le16(packet + 16), le16(packet + 18), packet + offset - size, size);
  return true;
}

void receiveVideo(Assembly& assembly, uint8_t* packet, size_t capacity) {
  // Camera session format from the iWFCam bridge. The local USB configuration
  // supplies the credential for this camera.
  const uint8_t discover[] = {'1', 'T', 'E', 'G', 11, 0, 12, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0};
  const uint8_t play[] = {'2', 'T', 'E', 'G', 1, 0, 28, 0, 1, 0, 0, 0, 0, 0, 0, 0, 1, 0,
                          0, 0, 8, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0};
  const int fd = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
  if (fd < 0) return;
  const timeval timeout = {0, 250000};
  setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof(timeout));
  sockaddr_in camera{};
  camera.sin_family = AF_INET;
  camera.sin_addr.s_addr = static_cast<uint32_t>(settings.address);
  camera.sin_port = htons(10104);
  sockaddr_in sender{};
  bool negotiated = false;
  auto receive = [&]() {
    socklen_t senderLength = sizeof(sender);
    return recvfrom(fd, packet, capacity, 0, reinterpret_cast<sockaddr*>(&sender), &senderLength);
  };
  auto send = [&](const uint8_t* data, size_t len) {
    return sendto(fd, data, len, 0, reinterpret_cast<sockaddr*>(&camera), sizeof(camera)) == static_cast<int>(len);
  };
  if (send(discover, sizeof(discover))) {
    const uint32_t started = millis();
    while (millis() - started < 2000 && WiFi.status() == WL_CONNECTED) {
      const int length = receive();
      if (length < 36 || sender.sin_addr.s_addr != camera.sin_addr.s_addr || memcmp(packet, "1TEG", 4) != 0) continue;
      camera.sin_port = sender.sin_port == htons(10104) ? htons((packet[34] << 8) | packet[35]) : sender.sin_port;
      sockaddr_in local{};
      socklen_t localLength = sizeof(local);
      if (!camera.sin_port || getsockname(fd, reinterpret_cast<sockaddr*>(&local), &localLength) != 0 ||
          !local.sin_port) break;
      uint8_t registration[48] = {'1', 'T', 'E', 'G', 13, 0, 40, 0};
      memcpy(registration + 26, &local.sin_port, 2);
      const uint32_t localIp = static_cast<uint32_t>(WiFi.localIP());
      memcpy(registration + 28, &localIp, 4);
      registration[32] = 9;
      memcpy(registration + 33, settings.cameraCredential.c_str(), 12);
      if (!send(registration, sizeof(registration)) || !send(play, sizeof(play))) break;
      negotiated = true;
      assembly.started = false;
      uint32_t lastPlay = millis(), lastData = lastPlay;
      unsigned packets = 0, fragments = 0;
      bool loggedFrame = false;
      while (receiverRunning.load() && WiFi.status() == WL_CONNECTED && millis() - lastData < FRESH_MS) {
        const int bytes = receive();
        if (bytes > 0 && sender.sin_addr.s_addr == camera.sin_addr.s_addr) {
          ++packets;
          const uint32_t previous = lastFrameAt.load();
          if (receiveFragment(assembly, packet, bytes)) ++fragments;
          if (lastFrameAt.load() != previous) {
            lastData = millis();
            if (!loggedFrame) {
              Serial.println("iWFCam relay: receiving complete JPEG frames");
              loggedFrame = true;
            }
          }
        }
        if (millis() - lastPlay >= 5000) {
          if (!send(play, sizeof(play))) break;
          lastPlay = millis();
        }
      }
      if (!loggedFrame) Serial.printf("iWFCam relay: %u packets, %u video fragments, no complete frame\n", packets, fragments);
      break;
    }
  }
  close(fd);
  if (!negotiated) {
    static uint32_t lastLog = 0;
    if (lastLog == 0 || millis() - lastLog >= 15000) {
      lastLog = millis();
      Serial.println("iWFCam relay: no camera session response");
    }
  }
}

void receiverTask(void*) {
  Assembly assembly;
  assembly.fragments = static_cast<uint8_t*>(ps_malloc(MAX_PACKETS * MAX_FRAGMENT));
  auto* packet = static_cast<uint8_t*>(ps_malloc(4096));
  if (assembly.fragments && packet) {
    while (receiverRunning.load()) {
      if (WiFi.status() == WL_CONNECTED) receiveVideo(assembly, packet, 4096);
      delay(1000);
    }
  } else {
    Serial.println("iWFCam relay: insufficient memory for video");
  }
  free(assembly.fragments);
  free(packet);
  vTaskDelete(nullptr);
}

bool fresh() {
  const uint32_t frameAt = lastFrameAt.load();
  return frameAt != 0 && millis() - frameAt < FRESH_MS;
}

void stream(net::Connection& connection, const String& base, const String& auth, uint8_t* output) {
  WsClient ws;
  const bool useWebSocket = ws.connect(base + "/ws", auth, 12000);
  if (!useWebSocket) {
    Serial.printf("iWFCam relay: WebSocket unavailable (%s), trying HTTP frames\n", ws.lastError().c_str());
  }
  Serial.printf("iWFCam relay: dashboard viewer connected (%s)\n", useWebSocket ? "WebSocket" : "HTTP");
  uint32_t seen = 0, statsSince = millis(), sent = 0, lastSend = 0;
  while ((!useWebSocket || ws.connected()) && fresh() && !primaryCounting.load()) {
    String message;
    if (useWebSocket && ws.pollText(message)) {
      JsonDocument status;
      if (!deserializeJson(status, message) && status["watching"] == false) break;
    }
    if (millis() - lastSend < FRAME_INTERVAL_MS) {
      delay(5);
      continue;
    }
    size_t size = 0;
    xSemaphoreTake(frameLock, portMAX_DELAY);
    if (seen != frameSequence) {
      seen = frameSequence;
      size = latestSize;
      memcpy(output, latestFrame, size);
    }
    xSemaphoreGive(frameLock);
    if (size == 0) {
      delay(5);
      continue;
    }
    lastSend = millis();
    if (useWebSocket) {
      if (!ws.sendBinary(output, size)) break;
    } else {
      HTTPClient upload;
      if (!connection.begin(upload, base + "/frame", 12000, true)) break;
      upload.addHeader("Authorization", auth);
      upload.addHeader("Content-Type", "image/jpeg");
      const int status = upload.POST(output, size);
      JsonDocument reply;
      const bool watching = status == 200 && !deserializeJson(reply, upload.getString()) && (reply["watching"] | false);
      upload.end();
      if (status != 200) Serial.printf("iWFCam relay: frame upload failed (%d)\n", status);
      if (!watching) break;
    }
    ++sent;
    const uint32_t elapsed = millis() - statsSince;
    if (elapsed >= 10000) {
      Serial.printf("iWFCam relay: %.1f fps sent\n", sent * 1000.0f / elapsed);
      statsSince = millis();
      sent = 0;
    }
  }
  ws.close();
  connection.close();
}

bool serviceViewer(net::Connection& connection, const String& node, const String& base, const String& auth,
                   uint8_t* output, uint32_t& lastHeartbeat) {
  if (millis() - lastHeartbeat >= HEARTBEAT_MS) {
    HTTPClient heartbeat;
    if (!connection.begin(heartbeat, node + "/heartbeat", 15000, true)) return false;
    heartbeat.addHeader("Authorization", auth);
    heartbeat.addHeader("X-Board-Id", settings.boardId);
    heartbeat.addHeader("Content-Type", "application/json");
    const int status = heartbeat.POST("{\"live_view\":true}");
    if (status > 0) heartbeat.getString();
    heartbeat.end();
    if (status != 200) {
      Serial.printf("iWFCam relay: check-in failed (%d)\n", status);
      return false;
    }
    Serial.printf("iWFCam relay: %s checked in\n", settings.nodeId.c_str());
    lastHeartbeat = millis();
  }
  if (primaryCounting.load()) return true;
  HTTPClient wait;
  if (!connection.begin(wait, base + "/wait", 35000, true)) return false;
  wait.addHeader("Authorization", auth);
  const int status = wait.GET();
  JsonDocument response;
  const bool watching = status == 200 && !deserializeJson(response, wait.getString()) && (response["watching"] | false);
  wait.end();
  if (status != 200) {
    Serial.printf("iWFCam relay: viewer check failed (%d)\n", status);
    return false;
  }
  if (watching && fresh() && !primaryCounting.load()) {
    connection.close();
    stream(connection, base, auth, output);
  }
  return true;
}

void relayTask(void* argument) {
  auto* output = static_cast<uint8_t*>(argument);
  const String node = serverUrl + "/api/nodes/" + settings.nodeId;
  const String base = node + "/live";
  const String auth = "Bearer " + settings.key;
  net::Connection connection("iwfcam");
  uint32_t lastHeartbeat = millis() - HEARTBEAT_MS;
  auto canRelay = []() {
    return fresh() && net::clockIsSet() && WiFi.status() == WL_CONNECTED && !primaryCounting.load();
  };
  uint32_t lastStatus = millis();
  while (true) {
    if (!canRelay()) {
      if (millis() - lastStatus >= HEARTBEAT_MS) {
        Serial.printf("iWFCam relay: waiting for %s\n", primaryCounting.load() ? "Node-1 count" : "fresh camera video or Wi-Fi");
        lastStatus = millis();
      }
      delay(500);
      continue;
    }
    if (xSemaphoreTake(networkLock, pdMS_TO_TICKS(100)) != pdTRUE) continue;
    bool ok = true;
    while (ok && canRelay()) {
      ok = serviceViewer(connection, node, base, auth, output, lastHeartbeat);
      delay(5);
    }
    connection.close();
    xSemaphoreGive(networkLock);
    delay(ok ? 5 : NETWORK_RETRY_MS);
  }
}

bool readSettings(const String& content, Settings& result) {
  JsonDocument doc;
  if (deserializeJson(doc, content)) return false;
  const char* ip = doc["ip"] | "";
  result.nodeId = doc["id"] | "";
  result.boardId = doc["mac"] | "";
  result.key = doc["key"] | "";
  result.cameraCredential = doc["credential"] | "";
  return result.address.fromString(ip) && result.nodeId.startsWith("shelf-") && result.nodeId.length() <= 40 &&
         result.nodeId.indexOf('/') < 0 && result.nodeId.indexOf('\n') < 0 && result.boardId.length() == 17 &&
         result.key.startsWith("sek_") && result.key.length() <= 80 &&
         result.key.indexOf('\r') < 0 && result.key.indexOf('\n') < 0 && result.cameraCredential.length() == 12;
}

}  // namespace

void start(const Config& config) {
  if (config.deepSleep || !config.serverUrl.startsWith("https://")) return;
  Preferences preferences;
  if (!preferences.begin("iwfcam", true) || !readSettings(preferences.getString("relay"), settings) ||
      settings.nodeId == config.nodeId) return;
  preferences.end();
  serverUrl = config.serverUrl;
  latestFrame = static_cast<uint8_t*>(ps_malloc(MAX_FRAME));
  auto* output = static_cast<uint8_t*>(ps_malloc(MAX_FRAME));
  frameLock = xSemaphoreCreateMutex();
  networkLock = xSemaphoreCreateMutex();
  if (!latestFrame || !output || !frameLock || !networkLock) {
    free(latestFrame);
    free(output);
    if (frameLock) vSemaphoreDelete(frameLock);
    if (networkLock) vSemaphoreDelete(networkLock);
    networkLock = nullptr;
    Serial.println("iWFCam relay: unable to allocate video buffers");
    return;
  }
  receiverRunning = true;
  if (xTaskCreatePinnedToCore(receiverTask, "iwfcam-rx", 5120, nullptr, 1, nullptr, 1) != pdPASS) {
    receiverRunning = false;
    free(latestFrame);
    free(output);
    vSemaphoreDelete(frameLock);
    vSemaphoreDelete(networkLock);
    networkLock = nullptr;
    Serial.println("iWFCam relay: unable to start video receiver");
    return;
  }
  if (xTaskCreatePinnedToCore(relayTask, "iwfcam-send", 12288, output, 1, nullptr, 0) != pdPASS) {
    receiverRunning = false;
    free(output);
    vSemaphoreDelete(networkLock);
    networkLock = nullptr;
    Serial.println("iWFCam relay: unable to start dashboard sender");
    return;
  }
  Serial.printf("iWFCam relay: enabled for %s\n", settings.nodeId.c_str());
}

void pauseForCount() {
  if (!networkLock) return;
  primaryCounting = true;
  // Let the relay release its TLS connection before Node-1 sends its count.
  while (xSemaphoreTake(networkLock, pdMS_TO_TICKS(100)) != pdTRUE) esp_task_wdt_reset();
  xSemaphoreGive(networkLock);
  Serial.println("iWFCam relay: paused uploads for Node-1 count");
}

void resumeAfterCount() {
  primaryCounting = false;
  if (networkLock) Serial.println("iWFCam relay: resumed uploads after Node-1 count");
}

void pollSerial() {
  static String line;
  static bool oversized = false;
  while (Serial.available()) {
    const char ch = Serial.read();
    if (ch == '\r') continue;
    if (ch != '\n') {
      if (line.length() < 512) line += ch;
      else oversized = true;
      continue;
    }
    if (!oversized && (line == "IWFCAM_OFF" || line.startsWith("IWFCAM_CONFIG "))) {
      const bool disable = line == "IWFCAM_OFF";
      Settings test;
      const String json = disable ? "" : line.substring(14);
      Preferences preferences;
      if ((!disable && !readSettings(json, test)) || !preferences.begin("iwfcam")) {
        Serial.println("iWFCam relay: configuration rejected");
      } else {
        const bool written = disable ? (!preferences.isKey("relay") || preferences.remove("relay"))
                                     : preferences.putString("relay", json) == json.length();
        preferences.end();
        if (written) {
          Serial.println(disable ? "iWFCam relay: disabled, restarting" : "iWFCam relay: configured, restarting");
          Serial.flush();
          ESP.restart();
        }
        Serial.println("iWFCam relay: could not save configuration");
      }
    }
    line = "";
    oversized = false;
  }
}

}  // namespace iwfcam_relay

#else

namespace iwfcam_relay {
void start(const Config&) {}
void pollSerial() {}
void pauseForCount() {}
void resumeAfterCount() {}
}  // namespace iwfcam_relay

#endif

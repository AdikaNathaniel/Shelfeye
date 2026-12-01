#include "web.h"

#include <ESPmDNS.h>
#include <WiFi.h>
#include <esp_http_server.h>
#include <freertos/FreeRTOS.h>
#include <freertos/queue.h>
#include <freertos/semphr.h>
#include <img_converters.h>

#include "cam.h"
#include "counters.h"
#include "speech.h"
#include "web_page.h"

#if __has_include("wifi_secrets.h")
#include "wifi_secrets.h"
#else
#error "Copy src/wifi_secrets.example.h to src/wifi_secrets.h and put your Wi-Fi name and password in it"
#endif

namespace web {

static const char* HOSTNAME = "shelfeye-test";
static const int STREAM_JPEG_QUALITY = 60;  // 0-100; lower is faster and smaller
static const int STREAM_PAUSE_MS = 30;      // between frames, so counting gets the camera quickly

static httpd_handle_t pageServer = nullptr;
static httpd_handle_t streamServer = nullptr;
static QueueHandle_t commands = nullptr;
static SemaphoreHandle_t statusLock = nullptr;
static String statusJson = "{}";
static bool wasConnected = false;

struct Command {
  char line[48];
};

bool connected() { return WiFi.status() == WL_CONNECTED; }

bool nextCommand(String& line) {
  Command c;
  if (!commands || xQueueReceive(commands, &c, 0) != pdTRUE) return false;
  line = c.line;
  return true;
}

void setStatus(const String& json) {
  if (!statusLock) return;
  xSemaphoreTake(statusLock, portMAX_DELAY);
  statusJson = json;
  xSemaphoreGive(statusLock);
}

// ---- page server (port 80) ----

static esp_err_t pageHandler(httpd_req_t* req) {
  httpd_resp_set_type(req, "text/html");
  return httpd_resp_send(req, PAGE_HTML, HTTPD_RESP_USE_STRLEN);
}

static esp_err_t statusHandler(httpd_req_t* req) {
  xSemaphoreTake(statusLock, portMAX_DELAY);
  String json = statusJson;
  xSemaphoreGive(statusLock);
  httpd_resp_set_type(req, "application/json");
  httpd_resp_set_hdr(req, "Cache-Control", "no-store");
  return httpd_resp_send(req, json.c_str(), json.length());
}

// Query values arrive URL-encoded ("t%2040"): decode in place.
static void urlDecode(char* s) {
  char* out = s;
  for (const char* p = s; *p; p++) {
    if (*p == '+') {
      *out++ = ' ';
    } else if (p[0] == '%' && isxdigit((unsigned char)p[1]) && isxdigit((unsigned char)p[2])) {
      const char hex[3] = {p[1], p[2], 0};
      *out++ = (char)strtol(hex, nullptr, 16);
      p += 2;
    } else {
      *out++ = *p;
    }
  }
  *out = 0;
}

// /cmd?line=c  -> queues the command; the page sees the result in /status.
static esp_err_t commandHandler(httpd_req_t* req) {
  char query[96] = "";
  Command c = {};
  if (httpd_req_get_url_query_str(req, query, sizeof(query)) != ESP_OK ||
      httpd_query_key_value(query, "line", c.line, sizeof(c.line)) != ESP_OK) {
    httpd_resp_send_err(req, HTTPD_400_BAD_REQUEST, "missing ?line=");
    return ESP_FAIL;
  }
  urlDecode(c.line);
  const bool queued = xQueueSend(commands, &c, 0) == pdTRUE;
  httpd_resp_set_type(req, "application/json");
  return httpd_resp_sendstr(req, queued ? "{\"queued\":true}" : "{\"queued\":false,\"why\":\"busy\"}");
}

// /mask -> the last objects-mode mask, 160x120 bytes (non-zero = differed from background).
static esp_err_t maskHandler(httpd_req_t* req) {
  const uint8_t* mask = objects::lastMask();
  if (!mask) {
    httpd_resp_send_404(req);
    return ESP_FAIL;
  }
  httpd_resp_set_type(req, "application/octet-stream");
  httpd_resp_set_hdr(req, "Cache-Control", "no-store");
  return httpd_resp_send(req, (const char*)mask, objects::MASK_W * objects::MASK_H);
}

// ---- stream server (port 81) ----
// A separate server, because a stream never ends and would block the page's requests.

static esp_err_t streamHandler(httpd_req_t* req) {
  httpd_resp_set_type(req, "multipart/x-mixed-replace;boundary=frame");
  httpd_resp_set_hdr(req, "Access-Control-Allow-Origin", "*");
  httpd_resp_set_hdr(req, "Cache-Control", "no-store");
  char header[96];
  while (true) {
    camera_fb_t* fb = cam::grab(false);
    if (!fb) {
      vTaskDelay(pdMS_TO_TICKS(100));
      continue;
    }
    uint8_t* jpeg = nullptr;
    size_t len = 0;
    const bool ok = frame2jpg(fb, STREAM_JPEG_QUALITY, &jpeg, &len);
    cam::release(fb);  // hand the camera back before the slow Wi-Fi send
    if (!ok) return ESP_FAIL;

    const int n = snprintf(header, sizeof(header),
                           "\r\n--frame\r\nContent-Type: image/jpeg\r\nContent-Length: %u\r\n\r\n", (unsigned)len);
    esp_err_t err = httpd_resp_send_chunk(req, header, n);
    if (err == ESP_OK) err = httpd_resp_send_chunk(req, (const char*)jpeg, len);
    free(jpeg);
    if (err != ESP_OK) return err;  // the viewer closed the page
    vTaskDelay(pdMS_TO_TICKS(STREAM_PAUSE_MS));
  }
}

static httpd_handle_t startServer(uint16_t port, uint16_t ctrlPort, const httpd_uri_t* uris, int count) {
  httpd_config_t config = HTTPD_DEFAULT_CONFIG();
  config.server_port = port;
  config.ctrl_port = ctrlPort;
  config.stack_size = 8192;
  config.lru_purge_enable = true;  // a closed browser tab frees its connection
  httpd_handle_t server = nullptr;
  if (httpd_start(&server, &config) != ESP_OK) {
    Serial.printf("Couldn't start the web server on port %u\n", port);
    return nullptr;
  }
  for (int i = 0; i < count; i++) httpd_register_uri_handler(server, &uris[i]);
  return server;
}

static SemaphoreHandle_t startLock = nullptr;  // the Wi-Fi event and loop() may both try

static void startServers() {
  xSemaphoreTake(startLock, portMAX_DELAY);
  if (pageServer && streamServer) {
    xSemaphoreGive(startLock);
    return;
  }
  static const httpd_uri_t pageUris[] = {
      {"/", HTTP_GET, pageHandler, nullptr},
      {"/status", HTTP_GET, statusHandler, nullptr},
      {"/cmd", HTTP_GET, commandHandler, nullptr},
      {"/mask", HTTP_GET, maskHandler, nullptr},
  };
  static const httpd_uri_t streamUris[] = {
      {"/stream", HTTP_GET, streamHandler, nullptr},
  };
  if (!pageServer) pageServer = startServer(80, 32768, pageUris, 4);
  if (!streamServer) streamServer = startServer(81, 32769, streamUris, 1);
  Serial.printf("Web server: page %s, live stream %s\n", pageServer ? "running" : "FAILED",
                streamServer ? "running" : "FAILED");
  xSemaphoreGive(startLock);
}

String state() {
  String s = "Wi-Fi ";
  if (connected()) {
    s += "connected to \"" WIFI_SSID "\", address " + WiFi.localIP().toString();
    s += ", signal " + String(WiFi.RSSI()) + " dBm";
  } else {
    s += "NOT connected (status " + String((int)WiFi.status()) + ")";
  }
  s += String("\nWeb page (port 80): ") + (pageServer ? "running" : "not running");
  s += String("\nLive stream (port 81): ") + (streamServer ? "running" : "not running");
  return s;
}

void begin() {
  commands = xQueueCreate(8, sizeof(Command));
  statusLock = xSemaphoreCreateMutex();
  startLock = xSemaphoreCreateMutex();
  // Start the servers the moment Wi-Fi hands us an address, from Wi-Fi's own
  // task: the page then works even if the main loop is busy or stuck.
  WiFi.onEvent([](arduino_event_id_t, arduino_event_info_t) { startServers(); }, ARDUINO_EVENT_WIFI_STA_GOT_IP);
  WiFi.mode(WIFI_STA);
  WiFi.setHostname(HOSTNAME);
  WiFi.setSleep(false);  // power saving makes the live view stutter
  WiFi.setAutoReconnect(true);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  Serial.printf("Wi-Fi: joining \"%s\"...\n", WIFI_SSID);
}

static String spokenAddress(IPAddress ip) {
  String s;
  for (int i = 0; i < 4; i++) {
    if (i) s += " dot ";
    s += speech::numberWords(ip[i]);
  }
  return s;
}

void loop() {
  const bool now = connected();
  if (now && !wasConnected) {
    startServers();  // normally already started by the Wi-Fi event; retries if that failed
    MDNS.begin(HOSTNAME);
    MDNS.addService("http", "tcp", 80);
    const IPAddress ip = WiFi.localIP();
    Serial.printf("Wi-Fi connected. Live view: http://%s/  (or http://%s.local/)\n", ip.toString().c_str(), HOSTNAME);
    speech::say("Wi-Fi connected. My address is " + spokenAddress(ip));
  } else if (!now && wasConnected) {
    Serial.println("Wi-Fi lost, reconnecting...");
  }
  wasConnected = now;
}

}  // namespace web

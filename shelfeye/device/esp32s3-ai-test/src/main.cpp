// ShelfEye AI test: count things with the ESP32-S3's own AI and say the number.
// No OpenAI, no API key: counting runs on the board. Wi-Fi is only used for the
// live view page on your local network.
//
// Controls
//   BOOT button, short press : count now
//   BOOT button, hold 1 s    : "objects" mode -> photograph the empty background
//                              "colour" mode  -> learn the colour in the middle
//   Serial monitor           : type  h  for all commands
//   Live view page           : the address is printed and spoken once Wi-Fi connects
#include <Arduino.h>
#include <WiFi.h>

#include "board_pins.h"
#include "cam.h"
#include "counters.h"
#include "speech.h"
#include "web.h"

enum Mode { MODE_OBJECTS, MODE_FACES, MODE_COLOUR, MODE_COUNT };
static const char* MODE_NAMES[] = {"objects", "faces", "colour"};
static Mode mode = MODE_OBJECTS;
static uint32_t autoEverySeconds = 0;  // 0 = only count when asked
static uint32_t lastAutoAt = 0;
static bool irOn = false;
static bool busy = false;
static bool cameraOk = false;

// The last count, for the live view page.
struct LastCount {
  uint32_t id = 0;
  Mode mode = MODE_OBJECTS;
  int count = 0;
  String sentence;
  String problem;
  uint32_t ms = 0;
  std::vector<Box> boxes;  // in 320x240 picture coordinates
  bool mask = false;       // objects mode: /mask holds what it saw
};
static LastCount last;

static void led(bool on) {
  if (STATUS_LED_PIN >= 0) digitalWrite(STATUS_LED_PIN, on ? HIGH : LOW);
}

static String jsonString(const String& s) {
  String out = "\"";
  for (char c : s) {
    if (c == '"' || c == '\\') out += '\\';
    out += c;
  }
  return out + "\"";
}

// Everything the page shows, as JSON.
static void publishStatus() {
  String j = "{";
  j += "\"mode\":" + jsonString(MODE_NAMES[mode]);
  j += ",\"sensor\":" + jsonString(cam::sensorName());
  j += String(",\"speaker\":") + (speech::hasSpeaker() ? "true" : "false");
  j += String(",\"busy\":") + (busy ? "true" : "false");
  j += String(",\"background\":") + (objects::haveBackground() ? "true" : "false");
  j += String(",\"colourLearned\":") + (colour::learned() ? "true" : "false");
  j += ",\"threshold\":" + String(objects::threshold);
  j += ",\"minArea\":" + String(objects::minArea);
  j += String(",\"split\":") + (objects::split ? "true" : "false");
  j += ",\"unitArea\":" + String(objects::unitArea);
  j += ",\"volume\":" + String(speech::volume());
  j += String(",\"ir\":") + (irOn ? "true" : "false");
  j += String(",\"hasIr\":") + (IR_LED_PIN >= 0 ? "true" : "false");
  j += ",\"uptime\":" + String(millis() / 1000);  // updated every 2 s while the loop runs
  j += ",\"last\":{\"id\":" + String(last.id);
  j += ",\"mode\":" + jsonString(MODE_NAMES[last.mode]);
  j += ",\"count\":" + String(last.count);
  j += ",\"sentence\":" + jsonString(last.sentence);
  j += ",\"problem\":" + jsonString(last.problem);
  j += ",\"ms\":" + String(last.ms);
  j += String(",\"mask\":") + (last.mask ? "true" : "false");
  j += ",\"boxes\":[";
  for (size_t i = 0; i < last.boxes.size(); i++) {
    const Box& b = last.boxes[i];
    if (i) j += ",";
    j += "[" + String(b.x0) + "," + String(b.y0) + "," + String(b.x1) + "," + String(b.y1) + "," + String(b.units) + "]";
  }
  j += "]}}";
  web::setStatus(j);
}

static void help() {
  Serial.println();
  Serial.println("Commands (type then Enter):");
  Serial.println("  c            count now (same as a short press of BOOT)");
  Serial.println("  m            next mode: objects -> faces -> colour");
  Serial.println("  mode <name>  objects, faces or colour");
  Serial.println("  b            objects: photograph the EMPTY surface/shelf first");
  Serial.println("  u            objects: learn the size of ONE object (put exactly one in view)");
  Serial.println("  r            colour: learn the colour in the middle of the picture");
  Serial.println("  p            objects: print what the last count saw (# = different from background)");
  Serial.println("  t <0-255>    objects: difference needed to count a pixel (now " + String(objects::threshold) + ")");
  Serial.println("  a <px>       objects: ignore shapes smaller than this (now " + String(objects::minArea) + ")");
  Serial.println("  split on|off objects: count big shapes as several objects (now " +
                 String(objects::split ? "on" : "off") + ")");
  Serial.println("  v <0-100>    speaker volume (now " + String(speech::volume()) + ")");
  Serial.println("  ir on|off    infrared lights (for the dark)");
  Serial.println("  auto <s>     count every <s> seconds, 0 to stop");
  Serial.println("  status       Wi-Fi, live view address, camera and speaker state (also: ip)");
  Serial.println("  h            this help");
  Serial.printf("Mode: %s\n\n", MODE_NAMES[mode]);
}

// Says the problem and shows it on the page.
static void report(const String& problem) {
  last.id++;
  last.mode = mode;
  last.problem = problem;
  last.sentence = "";
  last.boxes.clear();
  last.mask = false;
  publishStatus();
  speech::say(problem);
}

static void runCount() {
  busy = true;
  publishStatus();
  led(true);
  camera_fb_t* fb = cam::grab();
  if (!fb) {
    led(false);
    busy = false;
    report("Camera error");
    return;
  }
  const uint32_t t0 = millis();
  int n = -1;
  String noun;
  String problem;
  std::vector<Box> boxes;
  bool haveMask = false;

  switch (mode) {
    case MODE_FACES:
      n = faces::count(fb, boxes);
      noun = n == 1 ? "person" : "people";
      break;
    case MODE_OBJECTS: {
      objects::Result r;
      if (!objects::haveBackground()) {
        problem = "Please take a background photo first";
      } else if (objects::count(fb, r)) {
        haveMask = true;
        int i = 0;
        for (const auto& b : r.list) {
          Serial.printf("  shape %d: area %d px, box (%d,%d)-(%d,%d)%s\n", ++i, b.area, b.x0, b.y0, b.x1, b.y1,
                        b.units > 1 ? (" -> counted as " + String(b.units)).c_str() : "");
          // The working image is half size: scale back to the 320x240 picture.
          boxes.push_back({b.x0 * 2, b.y0 * 2, b.x1 * 2 + 1, b.y1 * 2 + 1, b.units});
        }
        Serial.printf("  %d shapes, %d objects estimated\n", r.blobs, r.estimated);
        n = r.estimated;
        noun = n == 1 ? "object" : "objects";
      }
      break;
    }
    case MODE_COLOUR:
      if (!colour::learned()) {
        problem = "Please teach me a colour first";
      } else {
        n = colour::count(fb, boxes);
        noun = n == 1 ? "item" : "items";
      }
      break;
    default:
      break;
  }
  const uint32_t took = millis() - t0;
  cam::release(fb);
  led(false);
  busy = false;

  if (!problem.isEmpty()) return report(problem);
  if (n < 0) return report("Counting failed");

  Serial.printf("COUNT (%s): %d   [took %lu ms on the ESP32]\n", MODE_NAMES[mode], n, (unsigned long)took);
  last.id++;
  last.mode = mode;
  last.count = n;
  last.sentence = "I counted " + speech::numberWords(n) + " " + noun;
  last.problem = "";
  last.ms = took;
  last.boxes = boxes;
  last.mask = haveMask;
  publishStatus();  // the page shows the result while it's being spoken
  speech::say(last.sentence);
}

// The hold-the-button action for the current mode.
static void teach() {
  camera_fb_t* fb = nullptr;
  if (mode == MODE_OBJECTS) {
    cam::lockExposure(false);  // let it adjust to the scene, then freeze it
    delay(1500);
    cam::release(cam::grab());
    cam::release(cam::grab());
    cam::lockExposure(true);
    delay(300);
    fb = cam::grab();
    if (!fb) return report("Camera error");
    objects::setBackground(fb);
    cam::release(fb);
    Serial.println("Background saved (exposure is now locked; take it again if the lighting changes)");
    publishStatus();
    speech::say("Background saved");
  } else if (mode == MODE_COLOUR) {
    cam::lockExposure(false);
    delay(500);
    fb = cam::grab();
    if (!fb) return report("Camera error");
    bool ok = colour::learn(fb);
    cam::release(fb);
    publishStatus();
    speech::say(ok ? "Colour learned" : "I could not learn that colour");
  } else {
    speech::say("Nothing to teach in faces mode");
  }
}

static void setMode(Mode m) {
  mode = m;
  // Exposure stays frozen only while it matters: objects mode with a background photo.
  cam::lockExposure(mode == MODE_OBJECTS && objects::haveBackground());
  Serial.printf("Mode: %s\n", MODE_NAMES[mode]);
  publishStatus();
  speech::say(String(MODE_NAMES[mode]) + " mode");
}

static void setIr(bool on) {
  if (IR_LED_PIN < 0) {
    Serial.println("This board has no infrared lights");
    return;
  }
  irOn = on;
  digitalWrite(IR_LED_PIN, irOn ? HIGH : LOW);
  Serial.printf("Infrared lights %s\n", irOn ? "on" : "off");
}

static void handleCommand(String line) {
  line.trim();
  if (line.isEmpty()) return;
  const int space = line.indexOf(' ');
  const String cmd = space < 0 ? line : line.substring(0, space);
  String word = space < 0 ? String() : line.substring(space + 1);
  word.trim();
  const int arg = word.isEmpty() ? -1 : word.toInt();

  if (cmd == "c") {
    runCount();
  } else if (cmd == "m") {
    setMode((Mode)((mode + 1) % MODE_COUNT));
  } else if (cmd == "mode") {
    for (int i = 0; i < MODE_COUNT; i++) {
      if (word == MODE_NAMES[i]) setMode((Mode)i);
    }
  } else if (cmd == "b") {
    if (mode != MODE_OBJECTS) setMode(MODE_OBJECTS);
    teach();
  } else if (cmd == "r") {
    if (mode != MODE_COLOUR) setMode(MODE_COLOUR);
    teach();
  } else if (cmd == "u") {
    camera_fb_t* fb = cam::grab();
    bool ok = fb && objects::learnUnit(fb);
    cam::release(fb);
    publishStatus();
    if (ok) {
      Serial.printf("One object is about %d px\n", objects::unitArea);
      speech::say("Object size learned");
    } else {
      speech::say("Put exactly one object in view, after taking a background photo");
    }
  } else if (cmd == "p") {
    objects::printMask();
  } else if (cmd == "t" && arg >= 0) {
    objects::threshold = constrain(arg, 1, 255);
    Serial.printf("Threshold: %d\n", objects::threshold);
  } else if (cmd == "a" && arg >= 0) {
    objects::minArea = max(1, arg);
    Serial.printf("Minimum area: %d px\n", objects::minArea);
  } else if (cmd == "split") {
    objects::split = word.isEmpty() ? !objects::split : word == "on";
    Serial.printf("Split big shapes: %s\n", objects::split ? "on" : "off");
  } else if (cmd == "s") {  // older shortcut
    objects::split = !objects::split;
    Serial.printf("Split big shapes: %s\n", objects::split ? "on" : "off");
  } else if (cmd == "v" && arg >= 0) {
    speech::setVolume(arg);
    publishStatus();
    speech::say("Volume " + speech::numberWords(speech::volume()));
  } else if (cmd == "ir") {
    setIr(word.isEmpty() ? !irOn : word == "on");
  } else if (cmd == "i") {  // older shortcut
    setIr(!irOn);
  } else if (cmd == "auto" && arg >= 0) {
    autoEverySeconds = arg;
    lastAutoAt = millis();
    Serial.printf(arg ? "Counting every %d s\n" : "Auto counting off\n", arg);
  } else if (cmd == "ip" || cmd == "status") {
    Serial.println(web::state());
    if (web::connected()) Serial.printf("Live view: http://%s/\n", WiFi.localIP().toString().c_str());
    Serial.printf("Camera: %s\n", cameraOk ? cam::sensorName() : "NOT working");
    Serial.printf("Speaker: %s\n", speech::state().c_str());
    Serial.printf("Mode: %s, up %lu s, free memory %u bytes (+ %u PSRAM)\n", MODE_NAMES[mode],
                  (unsigned long)(millis() / 1000), ESP.getFreeHeap(), ESP.getFreePsram());
  } else {
    help();
  }
  publishStatus();
}

void setup() {
  Serial.begin(115200);
  // Wait up to 4 s for a serial monitor, so these start-up messages aren't lost.
  const uint32_t waitFrom = millis();
  while (!Serial && millis() - waitFrom < 4000) delay(10);
  Serial.println("\nShelfEye AI test (on-device counting, no API key)");
  Serial.println("Type  status  then Enter at any time to see what's running.");

  if (STATUS_LED_PIN >= 0) pinMode(STATUS_LED_PIN, OUTPUT);
  if (IR_LED_PIN >= 0) {
    pinMode(IR_LED_PIN, OUTPUT);
    digitalWrite(IR_LED_PIN, LOW);
  }
  pinMode(BUTTON_PIN, INPUT_PULLUP);
  delay(5);
  if (digitalRead(BUTTON_PIN) == LOW) {
    Serial.println("BOOT button reads as pressed at start-up: ignoring it until it's released");
  }

  Serial.println("Starting Wi-Fi...");
  web::begin();  // joins in the background; the page starts as soon as it's connected

  Serial.println("Starting speaker...");
  speech::begin();
  Serial.printf("Speaker: %s\n", speech::hasSpeaker() ? "yes" : "none (results are printed only)");
  Serial.printf("PSRAM free: %u bytes\n", ESP.getFreePsram());

  if (!objects::begin()) Serial.println("Not enough PSRAM for objects mode");
  Serial.println("Starting camera...");
  cameraOk = cam::begin();
  if (cameraOk) Serial.printf("Camera: %s, 320x240 RGB565\n", cam::sensorName());

  publishStatus();
  help();
  speech::say(cameraOk ? "Ready" : "Camera not found");
}

// BOOT button: a short press counts, holding it for a second teaches. Never waits:
// the loop keeps serving the page and serial whatever the button does. A button
// that reads as pressed from start-up (stuck, or the pin is used for something
// else on this board) is ignored until it has been seen released.
static bool buttonUsable = false;

static void checkButton() {
  static uint32_t downAt = 0;
  static bool held = false;
  const bool pressed = digitalRead(BUTTON_PIN) == LOW;
  if (!buttonUsable) {
    if (!pressed) {
      buttonUsable = true;
      Serial.println("BOOT button: ready");
    }
    return;
  }
  if (pressed) {
    if (!downAt) {
      downAt = millis();
      held = false;
    } else if (!held && millis() - downAt >= 1000) {
      held = true;  // act once per hold
      teach();
    }
  } else {
    if (downAt && !held && millis() - downAt >= 30) runCount();  // 30 ms: ignore contact bounce
    downAt = 0;
  }
}

void loop() {
  static String line;
  while (Serial.available()) {
    const char ch = Serial.read();
    if (ch == '\n' || ch == '\r') {
      handleCommand(line);
      line = "";
    } else {
      line += ch;
    }
  }

  String fromPage;
  if (web::nextCommand(fromPage)) {
    Serial.printf("> %s (from the live view page)\n", fromPage.c_str());
    handleCommand(fromPage);
  }

  web::loop();

  checkButton();

  if (autoEverySeconds && millis() - lastAutoAt >= autoEverySeconds * 1000UL) {
    lastAutoAt = millis();
    runCount();
  }

  // A heartbeat for the page, so it can tell a busy board from a stuck one.
  static uint32_t lastBeat = 0;
  if (millis() - lastBeat >= 2000) {
    lastBeat = millis();
    publishStatus();
  }
  delay(10);
}

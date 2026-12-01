// Live preview over Wi-Fi: a page showing what the camera sees, with the last
// count's boxes drawn on top, and buttons for the same commands as the serial monitor.
//
//   http://<board address>/       the page (address is printed, spoken, and
//                                 also http://shelfeye-test.local on most devices)
//   http://<board address>:81/stream   the live picture (MJPEG)
//
// Only the local network is used: nothing is sent to the internet.
#pragma once
#include <Arduino.h>

namespace web {

// Starts joining Wi-Fi (doesn't wait). The servers start once it's connected.
void begin();
// Call often from loop(): notices when Wi-Fi connects and announces the address.
void loop();
bool connected();
// Wi-Fi and server state, for the status command.
String state();

// The page's buttons send commands here; loop() takes them one at a time, so
// counting and speaking always happen on the main task.
bool nextCommand(String& line);

// The JSON the page polls (/status). The main task sets it whenever something changes.
void setStatus(const String& json);

}  // namespace web

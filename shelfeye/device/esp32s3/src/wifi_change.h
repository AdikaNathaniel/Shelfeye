// Switching to a new Wi-Fi network sent from the dashboard's Settings page.
//
// The server hands the network over on the board's open /live/wait request (or
// with a check-in). The main loop then tries it for 30 s and checks that the
// ShelfEye server can be reached from it. Only then is it kept (in the board's
// memory, so it survives restarts and new settings files). If not, the board goes
// back to the network it was on. Either way it tells the server what happened,
// so the Settings page can show "Connected" or why it failed.
//
// The network in the settings file (.env) always stays as the fallback: if the
// saved one ever disappears, the board joins that one instead.
#pragma once
#include <Arduino.h>

#include "config.h"

namespace wifi_change {

// From any task: a new network to switch to.
void offer(const String& id, const String& ssid, const String& password);

// Whether a network is waiting to be tried (so the main loop stops waiting).
bool isOffered();

// From the main loop: switches if a network was offered.
void applyIfOffered(const Config& cfg);

}  // namespace wifi_change

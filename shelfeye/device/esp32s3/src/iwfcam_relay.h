#pragma once

#include "config.h"

namespace iwfcam_relay {

void start(const Config& config);
void pollSerial();
void pauseForCount();
void resumeAfterCount();

}  // namespace iwfcam_relay

// The camera, in raw RGB565 at 320x240: the format the on-device models read.
#pragma once
#include <esp_camera.h>

namespace cam {

bool begin();
const char* sensorName();

// A frame. With `fresh`, an older frame waiting in the buffer is dropped first
// (counting wants the scene as it is now; the live view doesn't need to wait).
// Hand it back with release() as soon as you're done: the camera has one buffer,
// and the live view and counting take turns with it.
camera_fb_t* grab(bool fresh = true);
void release(camera_fb_t* fb);

// Freezes exposure, gain and white balance, so the empty-background photo and
// later photos are taken with the same settings. false lets them adjust again.
void lockExposure(bool lock);

}  // namespace cam
